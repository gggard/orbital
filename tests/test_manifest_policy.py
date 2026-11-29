"""Security policy of the Kubernetes objects the control plane generates
(src/orbital/k8s/resources.py, builder.py, scanner.py), across configurations.

- App and scan pods meet the Pod Security Standards "restricted" profile,
  plus the hardening the README promises for untrusted app code: read-only
  root filesystem, no service-account token, CPU/memory limits, size-limited
  scratch volumes, secrets mounted read-only (never as env vars).
- Build pods: the fetch init container (it clones untrusted repositories)
  meets "restricted" too; the BuildKit container may deviate only in the
  documented ways its mode requires (BUILDKIT_EXCEPTIONS). Any other
  deviation - a new weakening - fails.

The Helm chart's own manifests are covered by tests/test_chart.py.
"""

from __future__ import annotations

import pytest
from pod_security import BASELINE, RESTRICTED, containers, pod_spec_of, violations

from orbital.config import Settings
from orbital.k8s import builder, resources, scanner
from orbital.models import App, AppType, Build, ScanResult

APP_ID = "abc123def456"


def _app(app_type: AppType, *, secrets: bool) -> App:
    fields = {
        "id": APP_ID,
        "slug": "demo",
        "repo_url": "https://github.com/x/y",
        "branch": "main",
        "app_type": app_type,
        "owner_groups": [],
        "allowed_groups": [],
        "secrets_toml": "encrypted" if secrets else None,
    }
    if app_type == AppType.streamlit:
        fields |= {"main_file": "app.py", "python_version": "3.12"}
    else:
        fields |= {"build_command": "npm run build", "output_dir": "dist"}
    return App(**fields)


APP_CONFIGS = [
    pytest.param(app_type, secrets, routing, id=f"{app_type.value}-secrets={secrets}-{routing}")
    for app_type in AppType
    for secrets in (False, True)
    for routing in ("subdomain", "path")
    if not (app_type == AppType.static and secrets)  # static apps have no secrets
]


def _deployment(app_type, secrets, routing) -> dict:
    settings = Settings(routing_mode=routing)
    return resources.deployment(_app(app_type, secrets=secrets), "img:tag", settings, "t0")


# -- app pods -------------------------------------------------------------------------


@pytest.mark.parametrize(("app_type", "secrets", "routing"), APP_CONFIGS)
def test_app_pods_meet_restricted(app_type, secrets, routing):
    assert violations(_deployment(app_type, secrets, routing), RESTRICTED) == []


@pytest.mark.parametrize(("app_type", "secrets", "routing"), APP_CONFIGS)
def test_app_pods_keep_the_documented_hardening(app_type, secrets, routing):
    pod = pod_spec_of(_deployment(app_type, secrets, routing))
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


@pytest.mark.parametrize(("app_type", "secrets", "routing"), APP_CONFIGS)
def test_app_restarts_are_graceful(app_type, secrets, routing):
    """No 502s while a pod is replaced (reboot, secrets change, redeploy):
    the old pod keeps serving until ingress-nginx stopped routing to it, and
    is only removed once its replacement is ready."""
    dep = _deployment(app_type, secrets, routing)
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


def _build_job(mode, app_type, tls) -> dict:
    settings = Settings(buildkit_rootless=mode == "rootless", registry_tls_enabled=tls)
    build = Build(id="bld000000001", app_id=APP_ID, commit_sha="a" * 40)
    return builder.build_job(_app(app_type, secrets=False), build, settings)


@pytest.mark.parametrize(("mode", "app_type", "tls"), BUILD_CONFIGS)
def test_build_pods_deviate_only_as_documented(mode, app_type, tls):
    """Exactly the documented exceptions: a new deviation is a weakening; a
    missing one means the exception list (and the docs) should shrink."""
    found = violations(_build_job(mode, app_type, tls), RESTRICTED)
    assert sorted(set(found)) == sorted(BUILDKIT_EXCEPTIONS[mode])


@pytest.mark.parametrize(("mode", "app_type", "tls"), BUILD_CONFIGS)
def test_build_fetch_container_meets_restricted(mode, app_type, tls):
    """The fetch init container clones untrusted repositories: it gets none
    of BuildKit's exceptions, and it has resource limits."""
    job = _build_job(mode, app_type, tls)
    assert [v for v in violations(job, RESTRICTED) if "[fetch]" in v] == []
    fetch = next(c for c in pod_spec_of(job)["initContainers"] if c["name"] == "fetch")
    assert {"cpu", "memory"} <= set(fetch["resources"]["limits"])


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
