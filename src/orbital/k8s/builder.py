"""Build Job and supporting ConfigMap manifests."""

from .. import gitcred, registry_auth, tls
from ..config import Settings
from ..models import App, AppType, Build, GitCredentialKind
from ..schemas import start_command_cmd
from . import scripts

SUPPORT_CONFIGMAP = "orbital-build-support"
MANAGED_BY_LABEL = "app.orbital.io/managed-by"

# Fixed in-container path the registry CA cert is mounted at (via the
# existing "scripts" ConfigMap volume, subPath registry-ca.crt) when
# registry_tls_enabled - see build_job() and docs/ADMIN.md#registry-tls.
REGISTRY_CA_CERT_PATH = "/etc/buildkit/certs/ca.crt"
# The trust bundle (issue #386, orbital.tls), a key of the support ConfigMap
# when trusted CA certificates are configured: every build container mounts
# that ConfigMap at /scripts. git (fetch) and BuildKit's own registry pulls
# use it directly; the Dockerfile's RUN steps get it as a BuildKit secret
# (BUILD_SH, DETECT_SH), so it never ends up in the image.
TRUSTED_CA_KEY = "trusted-ca.crt"
TRUSTED_CA_PATH = f"/scripts/{TRUSTED_CA_KEY}"
# the build pod's shared emptyDir: fetch clones into it, BuildKit builds from it
WORKSPACE_DIR = "/workspace"
SRC_DIR = f"{WORKSPACE_DIR}/src"
# where a private repository's build-scoped credential Secret is mounted, in
# the fetch (clone) init container only (issue #356)
GIT_CREDENTIAL_DIR = "/git-credential"


def build_support_configmap(settings: Settings) -> dict:
    data = {
        "fetch.sh": scripts.FETCH_SH,
        "detect.sh": scripts.DETECT_SH,
        "build.sh": scripts.BUILD_SH,
        "git-askpass.sh": gitcred.GIT_ASKPASS_SH,
        "passwd": FETCH_PASSWD,
        "buildkitd.toml": scripts.buildkitd_toml(
            settings.registry_push_url,
            ca_cert_path=REGISTRY_CA_CERT_PATH if settings.registry_tls_enabled else None,
        ),
    }
    if settings.registry_tls_enabled and settings.registry_ca_cert:
        data["registry-ca.crt"] = settings.registry_ca_cert
    if settings.trusted_ca:
        data[TRUSTED_CA_KEY] = tls.bundle(settings.trusted_ca)
    return {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {
            "name": SUPPORT_CONFIGMAP,
            "namespace": settings.builds_namespace,
            "labels": {MANAGED_BY_LABEL: "control-plane"},
        },
        "data": data,
    }


# The fetch container's /etc/passwd (mounted over the image's): ssh refuses to
# run for a uid without an entry ("No user exists for uid 1000"), and the git
# image has none for the uid fetch runs as - so SSH deploy keys need one.
FETCH_UID = 1000
FETCH_PASSWD = (
    "root:x:0:0:root:/root:/sbin/nologin\n"
    f"orbital:x:{FETCH_UID}:{FETCH_UID}:Orbital build:{WORKSPACE_DIR}:/sbin/nologin\n"
)

_FETCH_SECURITY = {
    "runAsNonRoot": True,
    "runAsUser": FETCH_UID,
    "runAsGroup": FETCH_UID,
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


def git_secret_name(build_id: str) -> str:
    return f"build-{build_id}-git"


def git_credential_secret(
    app: App, build: Build, auth: gitcred.GitAuth, settings: Settings
) -> dict:
    """The build-scoped Secret holding a private repository's credential
    (issue #356): mounted only into the fetch init container (not BuildKit,
    never the app's pods), owned by the build Job so it goes with it, and
    deleted by the reconciler as soon as the build ends. Typed as the
    standard basic-auth / ssh-auth Secret it is."""
    if auth.kind is GitCredentialKind.https_token:
        secret_type = "kubernetes.io/basic-auth"
        data = {"username": auth.username, "password": auth.secret}
    else:
        secret_type = "kubernetes.io/ssh-auth"
        data = {"ssh-privatekey": auth.secret, "known_hosts": auth.known_hosts}
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {
            "name": git_secret_name(build.id),
            "namespace": settings.builds_namespace,
            "labels": {
                MANAGED_BY_LABEL: "control-plane",
                "app.orbital.io/app-id": app.id,
                "app.orbital.io/build-id": build.id,
            },
        },
        "type": secret_type,
        "stringData": data,
    }


def start_command_json(app: App, settings: Settings) -> str:
    """A python app's start command as its image's exec-form CMD (a JSON
    array, schemas.start_command_cmd); "" for the other types."""
    if app.app_type != AppType.python or not app.start_command:
        return ""
    return start_command_cmd(app.start_command, settings.app_port)


def configured_base_image(app: App, settings: Settings) -> str:
    """The app's base image as configured (by tag, normally); builds use it
    pinned by digest (digests.base_image)."""
    if app.app_type == AppType.static:
        return settings.static_base_image_ref()
    assert app.python_version is not None
    return settings.base_image_for(app.python_version)


def _init_containers(
    app: App, build: Build, settings: Settings, base_image: str, auth: gitcred.GitAuth | None
) -> list[dict]:
    """fetch (clone, with the git credential, if any) then detect (generate
    the Dockerfile): two containers so that the credential is mounted into
    the clone step alone. Both read untrusted repository content: Pod
    Security "restricted", whatever the build mode."""

    def container(name: str, script: str, env: list[dict], mounts: list[dict]) -> dict:
        return {
            "name": name,
            "image": settings.git_image,
            "command": ["sh", f"/scripts/{script}"],
            "env": env,
            "securityContext": _FETCH_SECURITY,
            "resources": {
                "requests": {"cpu": "100m", "memory": "128Mi"},
                "limits": {"cpu": "1", "memory": "1Gi"},
            },
            "volumeMounts": mounts,
        }

    workspace_env = [
        {"name": "SRC_DIR", "value": SRC_DIR},
        # a pod-private emptyDir, not the shared /tmp
        {"name": "HOME", "value": WORKSPACE_DIR},
    ]
    mounts = [
        {"name": "workspace", "mountPath": WORKSPACE_DIR},
        {"name": "scripts", "mountPath": "/scripts"},
    ]
    fetch_env = [
        {"name": "REPO_URL", "value": app.repo_url},
        {"name": "BRANCH", "value": app.branch},
        {"name": "COMMIT_SHA", "value": build.commit_sha or ""},
        *workspace_env,
    ]
    fetch_mounts: list[dict] = [
        *mounts,
        {"name": "scripts", "mountPath": "/etc/passwd", "subPath": "passwd", "readOnly": True},
    ]
    if app.pinned_commit and app.pinned_commit == build.commit_sha:
        # a given commit (issue #355): fetched by id if the clone doesn't
        # have it, and the build fails if it can't be
        fetch_env.append({"name": "COMMIT_PINNED", "value": "true"})
    if settings.trusted_ca:
        fetch_env.append({"name": "GIT_SSL_CAINFO", "value": TRUSTED_CA_PATH})
    if auth is not None:
        fetch_env += [
            {"name": "ORBITAL_GIT_CREDENTIAL_DIR", "value": GIT_CREDENTIAL_DIR},
            {"name": "ORBITAL_GIT_HOST", "value": auth.host},
        ]
        fetch_mounts.append(
            {"name": "git-credential", "mountPath": GIT_CREDENTIAL_DIR, "readOnly": True}
        )
    detect_env = [
        {"name": "APP_TYPE", "value": app.app_type.value},
        {"name": "MAIN_FILE", "value": app.main_file or ""},
        {"name": "BUILD_COMMAND", "value": app.build_command or ""},
        {"name": "OUTPUT_DIR", "value": app.output_dir or "."},
        # python apps (issue #361): the image's CMD, a JSON array
        {"name": "START_COMMAND_JSON", "value": start_command_json(app, settings)},
        {"name": "BASE_IMAGE", "value": base_image},
        # a static app's npm build stage (issue #395), checked by Settings
        {"name": "NODE_IMAGE", "value": settings.node_image},
        # packages.txt (issue #362): what it may list, and how apt reaches
        # Debian; all checked by Settings (Debian names, plain URLs)
        {"name": "SYSTEM_PACKAGES_ALLOWED", "value": " ".join(settings.system_packages_allowed)},
        {"name": "APT_PROXY", "value": settings.apt_proxy},
        {"name": "APT_MIRROR", "value": settings.apt_mirror},
        *workspace_env,
    ]
    if settings.trusted_ca:
        # the Dockerfile's downloading RUN steps mount the bundle (DETECT_SH)
        detect_env.append({"name": "TRUSTED_CA", "value": "true"})
    return [
        container("fetch", "fetch.sh", fetch_env, fetch_mounts),
        container("detect", "detect.sh", detect_env, mounts),
    ]


def build_job(
    app: App,
    build: Build,
    settings: Settings,
    base_image: str | None = None,
    auth: gitcred.GitAuth | None = None,
) -> dict:
    """The build Job. `auth`: the app's git credential, whose Secret
    (git_credential_secret) the reconciler creates alongside."""
    push_image = settings.app_image(app.id, build.id, pull=False)
    base_image = base_image or configured_base_image(app, settings)
    labels = {
        MANAGED_BY_LABEL: "control-plane",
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
                    "initContainers": _init_containers(app, build, settings, base_image, auth),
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
                                *_trusted_ca_env(settings),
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
                        *_git_credential_volume(build, auth),
                    ],
                },
            },
        },
    }


def _trusted_ca_env(settings: Settings) -> list[dict]:
    """BuildKit's trust (issue #386): SSL_CERT_FILE for buildkitd's own
    registry pulls (base images), TRUSTED_CA_FILE for BUILD_SH to pass the
    bundle to the RUN steps as a secret."""
    if not settings.trusted_ca:
        return []
    return [
        {"name": "SSL_CERT_FILE", "value": TRUSTED_CA_PATH},
        {"name": "TRUSTED_CA_FILE", "value": TRUSTED_CA_PATH},
    ]


def _git_credential_volume(build: Build, auth: gitcred.GitAuth | None) -> list[dict]:
    if auth is None:
        return []
    # 0444: the fetch container runs as uid 1000 and the files belong to
    # root; no other container mounts the volume. fetch.sh copies the SSH key
    # to a 0600 file of its own before ssh reads it.
    return [
        {
            "name": "git-credential",
            "secret": {"secretName": git_secret_name(build.id), "defaultMode": 0o444},
        }
    ]
