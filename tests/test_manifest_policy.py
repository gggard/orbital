"""Security policy of the Kubernetes objects the control plane generates
(src/orbital/k8s/resources.py, builder.py, scanner.py), across configurations.

- App and scan pods meet the Pod Security Standards "restricted" profile,
  plus the hardening the README promises for untrusted app code: read-only
  root filesystem, no service-account token, CPU/memory limits, size-limited
  scratch volumes, secrets mounted read-only (never as env vars) - with
  persistent storage too (issue #360).
- Build pods: the fetch and detect init containers (they clone and inspect
  untrusted repositories) meet "restricted" too, with or without a private
  repository's git credential; the BuildKit container may deviate only in the
  documented ways its mode requires (BUILDKIT_EXCEPTIONS). Any other
  deviation - a new weakening - fails.

The Helm chart's own manifests are covered by tests/test_chart.py.
"""

from __future__ import annotations

import pytest
from pod_security import BASELINE, RESTRICTED, containers, pod_spec_of, violations

from orbital.config import Settings
from orbital.gitcred import GitAuth
from orbital.k8s import builder, resources, scanner
from orbital.models import App, AppType, Build, GitCredentialKind, ScanResult

APP_ID = "abc123def456"


def _app(app_type: AppType, *, secrets: bool, storage: bool = False) -> App:
    fields = {
        "id": APP_ID,
        "slug": "demo",
        "repo_url": "https://github.com/x/y",
        "branch": "main",
        "app_type": app_type,
        "owner_groups": [],
        "allowed_groups": [],
        "secrets_toml": "encrypted" if secrets else None,
        "storage_size": "1Gi" if storage else None,
    }
    if app_type == AppType.streamlit:
        fields |= {"main_file": "app.py", "python_version": "3.12"}
    elif app_type == AppType.python:
        fields |= {
            "python_version": "3.12",
            "start_command": "uvicorn main:app --host 0.0.0.0 --port $PORT",
            "health_path": "/healthz",
        }
    else:
        fields |= {"build_command": "npm run build", "output_dir": "dist"}
    return App(**fields)


APP_CONFIGS = [
    pytest.param(
        app_type, secrets, routing, storage,
        id=f"{app_type.value}-secrets={secrets}-{routing}{'-storage' if storage else ''}",
    )
    for app_type in AppType
    for secrets in (False, True)
    for routing in ("subdomain", "path")
    for storage in (False, True)
    # static apps have no secrets, nor storage
    if not (app_type == AppType.static and (secrets or storage))
]  # fmt: skip
APP_PARAMS = ("app_type", "secrets", "routing", "storage")


def _deployment(app_type, secrets, routing, storage) -> dict:
    settings = Settings(routing_mode=routing)
    app = _app(app_type, secrets=secrets, storage=storage)
    return resources.deployment(app, "img:tag", settings, "t0")


# -- app pods -------------------------------------------------------------------------


@pytest.mark.parametrize(APP_PARAMS, APP_CONFIGS)
def test_app_pods_meet_restricted(app_type, secrets, routing, storage):
    assert violations(_deployment(app_type, secrets, routing, storage), RESTRICTED) == []


@pytest.mark.parametrize(APP_PARAMS, APP_CONFIGS)
def test_app_pods_keep_the_documented_hardening(app_type, secrets, routing, storage):
    pod = pod_spec_of(_deployment(app_type, secrets, routing, storage))
    assert pod is not None
    assert pod["automountServiceAccountToken"] is False
    for where, c in containers(pod):
        sc = c.get("securityContext") or {}
        assert sc.get("readOnlyRootFilesystem") is True, where
        limits = (c.get("resources") or {}).get("limits") or {}
        assert {"cpu", "memory"} <= set(limits), where
        # secrets reach the app as a read-only file (st.secrets), never env
        for env in c.get("env") or []:
            assert "secretKeyRef" not in (env.get("valueFrom") or {}), (where, env["name"])
        for mount in c.get("volumeMounts") or []:
            if mount["name"] == "secrets":
                assert mount.get("readOnly") is True, where
    for volume in pod.get("volumes") or []:
        if "emptyDir" in volume:
            assert volume["emptyDir"].get("sizeLimit"), volume["name"]


@pytest.mark.parametrize(APP_PARAMS, APP_CONFIGS)
def test_app_restarts_are_graceful(app_type, secrets, routing, storage):
    """No 502s while a pod is replaced (reboot, secrets change, redeploy):
    the old pod keeps serving until ingress-nginx stopped routing to it, and
    is only removed once its replacement is ready. Except with persistent
    storage (issue #360): its ReadWriteOnce volume can't be mounted by two
    pods on different nodes, so the old pod stops first (documented
    downtime)."""
    dep = _deployment(app_type, secrets, routing, storage)
    if storage:
        assert dep["spec"]["strategy"] == {"type": "Recreate"}
    else:
        assert dep["spec"]["strategy"]["rollingUpdate"] == {"maxUnavailable": 0, "maxSurge": 1}
    pod = pod_spec_of(dep)
    container = pod["containers"][0]
    command = container["lifecycle"]["preStop"]["exec"]["command"]
    assert command[0] == "sleep" and int(command[1]) >= 3
    # the grace period covers the preStop sleep and still leaves time to shut down
    assert pod["terminationGracePeriodSeconds"] >= int(command[1]) + 20
    assert container["readinessProbe"], "the new pod must prove it serves before taking traffic"


# -- scan pods ------------------------------------------------------------------------


def test_scan_pods_meet_restricted():
    scan = ScanResult(id="scan00000001", app_id=APP_ID, build_id="bld000000001", image="img")
    job = scanner.scan_job(_app(AppType.streamlit, secrets=False), scan, Settings())
    assert violations(job, RESTRICTED) == []
    assert pod_spec_of(job)["automountServiceAccountToken"] is False


# -- build pods -----------------------------------------------------------------------

# The only Pod Security deviations a build pod may have, all in the BuildKit
# container and all required by BuildKit itself in that mode
# (https://github.com/moby/buildkit/blob/master/docs/rootless.md):
BUILDKIT_EXCEPTIONS = {
    "rootless": [
        # rootless BuildKit creates user namespaces: unconfined AppArmor/seccomp
        "annotation container.apparmor.security.beta.kubernetes.io/buildkit: "
        "AppArmor profile 'unconfined' is not allowed",
        "containers[buildkit]: seccompProfile must not be Unconfined",
        "containers[buildkit]: seccompProfile must be RuntimeDefault or Localhost",
        # newuidmap/newgidmap are setuid binaries
        "containers[buildkit]: allowPrivilegeEscalation must be false",
        # it maps sub-uids/gids, which needs the default capability set
        "containers[buildkit]: capabilities must drop ALL",
    ],
    # privileged BuildKit (builds.rootless=false) is a deliberate opt-in for
    # hosts without user namespaces, documented in docs/ADMIN.md
    "privileged": [
        "containers[buildkit]: privileged must not be true",
        "containers[buildkit]: allowPrivilegeEscalation must be false",
        "containers[buildkit]: runAsNonRoot must be true (pod or container)",
        "containers[buildkit]: seccompProfile must be RuntimeDefault or Localhost",
        "containers[buildkit]: capabilities must drop ALL",
    ],
}

BUILD_CONFIGS = [
    pytest.param(mode, app_type, tls, id=f"{mode}-{app_type.value}-tls={tls}")
    for mode in ("rootless", "privileged")
    for app_type in AppType
    for tls in (False, True)
]
# a private repository's build mounts its git credential (issue #356)
GIT_AUTH = GitAuth(GitCredentialKind.https_token, "github.com", "t" * 40)


def _build_job(mode, app_type, tls, auth: GitAuth | None = None) -> dict:
    settings = Settings(buildkit_rootless=mode == "rootless", registry_tls_enabled=tls)
    build = Build(id="bld000000001", app_id=APP_ID, commit_sha="a" * 40)
    return builder.build_job(_app(app_type, secrets=False), build, settings, auth=auth)


@pytest.mark.parametrize("auth", [None, GIT_AUTH], ids=["public", "private-repo"])
@pytest.mark.parametrize(("mode", "app_type", "tls"), BUILD_CONFIGS)
def test_build_pods_deviate_only_as_documented(mode, app_type, tls, auth):
    """Exactly the documented exceptions: a new deviation is a weakening; a
    missing one means the exception list (and the docs) should shrink."""
    found = violations(_build_job(mode, app_type, tls, auth), RESTRICTED)
    assert sorted(set(found)) == sorted(BUILDKIT_EXCEPTIONS[mode])


@pytest.mark.parametrize("auth", [None, GIT_AUTH], ids=["public", "private-repo"])
@pytest.mark.parametrize(("mode", "app_type", "tls"), BUILD_CONFIGS)
def test_build_init_containers_meet_restricted(mode, app_type, tls, auth):
    """The init containers clone (fetch) and inspect (detect) untrusted
    repositories: they get none of BuildKit's exceptions, and they have
    resource limits."""
    job = _build_job(mode, app_type, tls, auth)
    found = violations(job, RESTRICTED)
    assert [v for v in found if "[fetch]" in v or "[detect]" in v] == []
    init = pod_spec_of(job)["initContainers"]
    assert [c["name"] for c in init] == ["fetch", "detect"]
    for container in init:
        assert {"cpu", "memory"} <= set(container["resources"]["limits"]), container["name"]


@pytest.mark.parametrize("mode", ["rootless", "privileged"])
def test_build_pods_mount_no_service_account_token(mode):
    job = _build_job(mode, AppType.streamlit, False)
    assert pod_spec_of(job)["automountServiceAccountToken"] is False
    assert all((c.get("resources") or {}).get("limits") for _, c in containers(pod_spec_of(job)))


def test_rootless_builds_stay_within_baseline_except_confinement():
    """Rootless mode never needs privileged, host namespaces or hostPath:
    against "baseline" only the confinement relaxations remain."""
    found = violations(_build_job("rootless", AppType.streamlit, False), BASELINE)
    assert all("Unconfined" in v or "unconfined" in v for v in found), found
