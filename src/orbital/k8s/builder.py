"""Build Job and supporting ConfigMap manifests."""

from .. import registry_auth
from ..config import Settings
from ..models import App, AppType, Build
from . import scripts

SUPPORT_CONFIGMAP = "orbital-build-support"

# Fixed in-container path the registry CA cert is mounted at (via the
# existing "scripts" ConfigMap volume, subPath registry-ca.crt) when
# registry_tls_enabled - see build_job() and docs/ADMIN.md#registry-tls.
REGISTRY_CA_CERT_PATH = "/etc/buildkit/certs/ca.crt"
# the build pod's shared emptyDir: fetch clones into it, BuildKit builds from it
WORKSPACE_DIR = "/workspace"
SRC_DIR = f"{WORKSPACE_DIR}/src"


def build_support_configmap(settings: Settings) -> dict:
    data = {
        "fetch.sh": scripts.FETCH_SH,
        "detect.sh": scripts.DETECT_SH,
        "build.sh": scripts.BUILD_SH,
        "buildkitd.toml": scripts.buildkitd_toml(
            settings.registry_push_url,
            ca_cert_path=REGISTRY_CA_CERT_PATH if settings.registry_tls_enabled else None,
        ),
    }
    if settings.registry_tls_enabled and settings.registry_ca_cert:
        data["registry-ca.crt"] = settings.registry_ca_cert
    return {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {
            "name": SUPPORT_CONFIGMAP,
            "namespace": settings.builds_namespace,
            "labels": {"app.orbital.io/managed-by": "control-plane"},
        },
        "data": data,
    }


_FETCH_SECURITY = {
    "runAsNonRoot": True,
    "runAsUser": 1000,
    "runAsGroup": 1000,
    "allowPrivilegeEscalation": False,
    "capabilities": {"drop": ["ALL"]},
    "seccompProfile": {"type": "RuntimeDefault"},
}


def _registry_auth_env(app: App, settings: Settings) -> list[dict]:
    """The build's own registry credential (orbital.registry_auth): push and
    pull its app's repository, pull the base images; it expires with the
    build. BUILD_SH writes it into a Docker config for buildctl."""
    if not settings.registry_auth_key:
        return []
    user, password = registry_auth.build_credential(
        settings.registry_auth_key, app.id, settings.build_timeout_seconds + 600
    )
    return [{"name": "REGISTRY_AUTH", "value": registry_auth.basic_auth(user, password)}]


def configured_base_image(app: App, settings: Settings) -> str:
    """The app's base image as configured (by tag, normally); builds use it
    pinned by digest (digests.base_image)."""
    if app.app_type == AppType.static:
        return settings.static_base_image_ref()
    assert app.python_version is not None
    return settings.base_image_for(app.python_version)


def build_job(app: App, build: Build, settings: Settings, base_image: str | None = None) -> dict:
    push_image = settings.app_image(app.id, build.id, pull=False)
    base_image = base_image or configured_base_image(app, settings)
    labels = {
        "app.orbital.io/managed-by": "control-plane",
        "app.orbital.io/app-id": app.id,
        "app.orbital.io/build-id": build.id,
    }
    if settings.buildkit_rootless:
        pod_annotations = {"container.apparmor.security.beta.kubernetes.io/buildkit": "unconfined"}
        # rootless BuildKit's documented requirements (seccomp and AppArmor
        # unconfined, setuid newuidmap -> privilege escalation): the only
        # deviations from Pod Security "restricted" in the build pod, pinned
        # by tests/test_manifest_policy.py
        buildkit_security = {
            "seccompProfile": {"type": "Unconfined"},
            "runAsNonRoot": True,
            "runAsUser": 1000,
            "runAsGroup": 1000,
        }
        buildkitd_flags = "--oci-worker-no-process-sandbox"
        config_path = "/home/user/.config/buildkit/buildkitd.toml"
        state_path = "/home/user/.local/share/buildkit"
    else:
        pod_annotations = {}
        buildkit_security = {"privileged": True}
        buildkitd_flags = ""
        config_path = "/etc/buildkit/buildkitd.toml"
        state_path = "/var/lib/buildkit"
    buildkit_volume_mounts = [
        {"name": "workspace", "mountPath": WORKSPACE_DIR},
        {"name": "scripts", "mountPath": "/scripts"},
        {
            "name": "scripts",
            "mountPath": config_path,
            "subPath": "buildkitd.toml",
        },
        {"name": "buildkit-state", "mountPath": state_path},
    ]
    if settings.registry_tls_enabled:
        buildkit_volume_mounts.append(
            {
                "name": "scripts",
                "mountPath": REGISTRY_CA_CERT_PATH,
                "subPath": "registry-ca.crt",
            }
        )
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": f"build-{build.id}",
            "namespace": settings.builds_namespace,
            "labels": labels,
        },
        "spec": {
            "backoffLimit": 0,
            "ttlSecondsAfterFinished": settings.build_ttl_seconds,
            "activeDeadlineSeconds": settings.build_timeout_seconds,
            "template": {
                "metadata": {
                    "labels": labels,
                    "annotations": pod_annotations,
                },
                "spec": {
                    "restartPolicy": "Never",
                    "automountServiceAccountToken": False,
                    "initContainers": [
                        {
                            "name": "fetch",
                            "image": settings.git_image,
                            "command": [
                                "sh",
                                "-c",
                                "sh /scripts/fetch.sh && sh /scripts/detect.sh",
                            ],
                            "env": [
                                {"name": "REPO_URL", "value": app.repo_url},
                                {"name": "BRANCH", "value": app.branch},
                                {"name": "COMMIT_SHA", "value": build.commit_sha or ""},
                                {"name": "APP_TYPE", "value": app.app_type.value},
                                {"name": "MAIN_FILE", "value": app.main_file or ""},
                                {"name": "BUILD_COMMAND", "value": app.build_command or ""},
                                {"name": "OUTPUT_DIR", "value": app.output_dir or "."},
                                {"name": "BASE_IMAGE", "value": base_image},
                                {"name": "SRC_DIR", "value": SRC_DIR},
                                # a pod-private emptyDir, not the shared /tmp
                                {"name": "HOME", "value": WORKSPACE_DIR},
                            ],
                            # clones and inspects untrusted repository content:
                            # Pod Security "restricted", whatever the build mode
                            "securityContext": _FETCH_SECURITY,
                            "resources": {
                                "requests": {"cpu": "100m", "memory": "128Mi"},
                                "limits": {"cpu": "1", "memory": "1Gi"},
                            },
                            "volumeMounts": [
                                {"name": "workspace", "mountPath": WORKSPACE_DIR},
                                {"name": "scripts", "mountPath": "/scripts"},
                            ],
                        }
                    ],
                    "containers": [
                        {
                            "name": "buildkit",
                            "image": settings.resolved_buildkit_image(),
                            "command": ["sh", "/scripts/build.sh"],
                            "env": [
                                {"name": "IMAGE", "value": push_image},
                                {"name": "SRC_DIR", "value": SRC_DIR},
                                {"name": "BUILDKITD_FLAGS", "value": buildkitd_flags},
                                *_registry_auth_env(app, settings),
                                {
                                    "name": "REGISTRY_INSECURE",
                                    "value": "false" if settings.registry_tls_enabled else "true",
                                },
                            ],
                            "securityContext": buildkit_security,
                            "volumeMounts": buildkit_volume_mounts,
                            "resources": {
                                "requests": {"cpu": "500m", "memory": "512Mi"},
                                "limits": {"cpu": "2", "memory": "2Gi"},
                            },
                        }
                    ],
                    "volumes": [
                        {"name": "workspace", "emptyDir": {}},
                        {"name": "scripts", "configMap": {"name": SUPPORT_CONFIGMAP}},
                        {"name": "buildkit-state", "emptyDir": {}},
                    ],
                },
            },
        },
    }
