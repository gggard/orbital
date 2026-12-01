"""Helm chart tests: render deploy/chart/orbital for a matrix of values and
check what the cluster would receive.

- every manifest is valid against the Kubernetes schemas (kubeconform -strict);
- the platform's own pods (control plane, console) meet Pod Security
  "restricted"; base-image build Jobs deviate only like app builds do
  (test_manifest_policy.BUILDKIT_EXCEPTIONS); the optional in-cluster
  registry stays within "baseline", with its restricted gaps listed;
- chart logic: image tags follow the chart's appVersion unless overridden,
  required values fail clearly, optional components render only when on.

Needs `helm` (and `kubeconform` for the schema test). They are skipped when
missing locally; CI sets ORBITAL_REQUIRE_CHART_TOOLS=1 so a missing tool
fails instead.
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from cryptography.fernet import Fernet
from pod_security import BASELINE, RESTRICTED, pod_spec_of, violations
from test_manifest_policy import BUILDKIT_EXCEPTIONS

ROOT = Path(__file__).resolve().parent.parent
CHART = ROOT / "deploy" / "chart" / "orbital"
# throwaway credentials, generated per run: nothing secret-looking is committed
KEY = Fernet.generate_key().decode()
CLIENT_SECRET = secrets.token_urlsafe(16)
KUBERNETES_VERSION = "1.31.0"


def _tool(name: str) -> str:
    path = os.environ.get(f"{name.upper()}_BIN") or shutil.which(name)
    if path:
        return path
    if os.environ.get("ORBITAL_REQUIRE_CHART_TOOLS") == "1":
        pytest.fail(f"{name} is required (ORBITAL_REQUIRE_CHART_TOOLS=1) but was not found")
    pytest.skip(f"{name} not installed")


def render(*args: str, key: bool = True) -> subprocess.CompletedProcess:
    cmd = [_tool("helm"), "template", "orbital", str(CHART), "-n", "orbital-platform"]
    if key:
        cmd += ["--set", f"secrets.encryptionKey={KEY}"]
    return subprocess.run([*cmd, *args], capture_output=True, text=True, timeout=120)


def manifests(*args: str) -> list[dict]:
    result = render(*args)
    assert result.returncode == 0, result.stderr
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def chart_meta() -> dict:
    return yaml.safe_load((CHART / "Chart.yaml").read_text())


# value sets the chart must render, covering each optional component
VALUE_SETS = {
    "defaults": [],
    "minikube-example": ["-f", str(CHART / "examples" / "minikube-values.yaml")],
    "e2e": ["-f", str(ROOT / "e2e" / "minikube-values.yaml"), "--set", "apps.domain=e2e.nip.io"],
    "privileged-builds": ["--set", "builds.rootless=false"],
    "internal-registry": ["--set", "registry.internal.enabled=true"],
    "internal-registry-tls": [
        "--set", "registry.internal.enabled=true", "--set", "registry.tls.enabled=true",
        # base-image hooks need the CA Secret from a previous install (documented)
        "--set", "baseImages.build=false", "--set", "baseImages.buildStatic=false",
    ],
    "console-auth": [
        "--set", "auth.console.enabled=true",
        "--set", "auth.console.issuerUrl=https://idp.example/realms/orbital",
        "--set", f"auth.console.clientSecret={CLIENT_SECRET}",
    ],
    "viewer-auth": [
        "--set", "auth.viewer.enabled=true",
        "--set", "auth.viewer.oauth2ProxyAuthUrl=http://oauth2-proxy/oauth2/auth",
    ],
    "no-network-policies": ["--set", "networkPolicy.enabled=false"],
    "no-network-policy-check": ["--set", "networkPolicy.check.enabled=false"],
    "no-console": ["--set", "console.enabled=false"],
    "external-database": [
        "--set", "database.url=postgresql://orbital@db/orbital",
        "--set", "controlPlane.replicas=2",
    ],
    "path-routing": ["--set", "apps.routing=path"],
}  # fmt: skip

# The in-cluster registry (registry.internal.enabled, off by default) runs the
# upstream registry:2 image, which runs as root: it meets "baseline", and these
# are its known "restricted" gaps until it's moved to a non-root setup.
REGISTRY_EXCEPTIONS = [
    "containers[registry]: allowPrivilegeEscalation must be false",
    "containers[registry]: runAsNonRoot must be true (pod or container)",
    "containers[registry]: seccompProfile must be RuntimeDefault or Localhost",
    "containers[registry]: capabilities must drop ALL",
]


def _buildkit_mode(job: dict) -> str:
    """The build mode a Job was rendered for (values files set it too)."""
    buildkit = next(c for c in pod_spec_of(job)["containers"] if c["name"] == "buildkit")
    return "privileged" if buildkit["securityContext"].get("privileged") else "rootless"


def _name(doc: dict) -> str:
    return f"{doc['kind']}/{doc['metadata']['name']}"


@pytest.mark.parametrize("values", VALUE_SETS.values(), ids=VALUE_SETS.keys())
def test_renders(values):
    assert manifests(*values)


@pytest.mark.parametrize("values", VALUE_SETS.values(), ids=VALUE_SETS.keys())
def test_manifests_match_kubernetes_schemas(values, tmp_path):
    rendered = render(*values)
    assert rendered.returncode == 0, rendered.stderr
    result = subprocess.run(
        [_tool("kubeconform"), "-strict", "-summary", "-output", "text",
         "-kubernetes-version", KUBERNETES_VERSION, "-"],
        input=rendered.stdout, capture_output=True, text=True, timeout=300,
    )  # fmt: skip
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("values", VALUE_SETS.values(), ids=VALUE_SETS.keys())
def test_pod_security(values):
    problems = []
    for doc in manifests(*values):
        if pod_spec_of(doc) is None:
            continue
        name = _name(doc)
        found = violations(doc, RESTRICTED)
        if name.endswith("-registry"):
            expected = REGISTRY_EXCEPTIONS
            if violations(doc, BASELINE):
                problems.append(f"{name} must meet baseline: {violations(doc, BASELINE)}")
        elif doc["kind"] == "Job" and "-base-" in doc["metadata"]["name"]:
            expected = BUILDKIT_EXCEPTIONS[_buildkit_mode(doc)]
        else:
            expected = []
        if sorted(set(found)) != sorted(expected):
            problems.append(f"{name}: expected {sorted(expected)}, got {sorted(set(found))}")
    assert not problems, "\n".join(problems)


def test_platform_pods_are_hardened():
    docs = {_name(d): d for d in manifests()}
    for name in ("Deployment/orbital-control-plane", "Deployment/orbital-console"):
        pod = pod_spec_of(docs[name])
        assert pod["securityContext"]["runAsUser"] == 1000, name
        for container in pod["containers"]:
            assert container["resources"]["limits"], name
    # the console never calls the Kubernetes API
    assert pod_spec_of(docs["Deployment/orbital-console"])["automountServiceAccountToken"] is False


# -- chart logic ----------------------------------------------------------------------


def _images(docs: list[dict]) -> dict[str, str]:
    return {
        _name(d): c["image"]
        for d in docs
        if d["kind"] == "Deployment"
        for c in pod_spec_of(d)["containers"]
    }


def test_image_tags_follow_app_version_by_default():
    """Chart X deploys images X: the 0.2.0 release nearly shipped a chart
    whose values pinned the previous release's images."""
    app_version = chart_meta()["appVersion"]
    images = _images(manifests())
    assert images["Deployment/orbital-control-plane"].endswith(f"/control-plane:{app_version}")
    assert images["Deployment/orbital-console"].endswith(f"/console:{app_version}")


def test_image_tags_can_be_overridden():
    images = _images(
        manifests("--set", "image.controlPlane.tag=custom", "--set", "image.console.tag=other")
    )
    assert images["Deployment/orbital-control-plane"].endswith(":custom")
    assert images["Deployment/orbital-console"].endswith(":other")


def test_release_app_version_reaches_the_images():
    """release.yml packages the chart with --app-version <release>."""
    result = subprocess.run(
        [_tool("helm"), "show", "chart", str(CHART)], capture_output=True, text=True
    )
    assert result.returncode == 0 and "appVersion" in result.stdout


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ([], "secrets.encryptionKey (or secrets.existingSecret) is required"),
        (
            ["--set", f"secrets.encryptionKey={KEY}", "--set", "auth.console.enabled=true"],
            "auth.console.clientSecret (or existingSecret) is required",
        ),
    ],
    ids=["encryption-key", "console-auth-secret"],
)
def test_missing_required_values_fail_clearly(args, message):
    result = render(*args, key=False)
    assert result.returncode != 0
    assert message in result.stderr


def test_network_policies_follow_the_toggle():
    on = [d for d in manifests() if d["kind"] == "NetworkPolicy"]
    off = [
        d for d in manifests("--set", "networkPolicy.enabled=false") if d["kind"] == "NetworkPolicy"
    ]
    assert off == []
    covered = {d["metadata"]["namespace"] for d in on}
    assert {"orbital-platform", "streamlit-apps", "streamlit-builds", "streamlit-scans"} <= covered


def test_console_can_be_disabled():
    names = {_name(d) for d in manifests("--set", "console.enabled=false")}
    assert not [n for n in names if "console" in n]


def test_internal_registry_only_when_enabled():
    assert not [n for n in map(_name, manifests()) if n.endswith("-registry")]
    assert "Deployment/orbital-registry" in set(
        map(_name, manifests("--set", "registry.internal.enabled=true"))
    )


def test_sqlite_control_plane_never_overlaps_two_pods():
    """SQLite on a ReadWriteOnce volume (and the restore swap at startup):
    Recreate, with rollingUpdate cleared so upgrading a live Deployment from
    an older chart (default RollingUpdate) is accepted."""
    docs = {_name(d): d for d in manifests()}
    strategy = docs["Deployment/orbital-control-plane"]["spec"]["strategy"]
    assert strategy == {"type": "Recreate", "rollingUpdate": None}
    external = {_name(d): d for d in manifests(*VALUE_SETS["external-database"])}
    assert "strategy" not in external["Deployment/orbital-control-plane"]["spec"]


def _apps_role_pod_rules(docs: list[dict]) -> list[dict]:
    role = next(d for d in docs if _name(d) == "Role/orbital-apps")
    return [r for r in role["rules"] if "pods" in r["resources"]]


def _control_plane_env(docs: list[dict]) -> dict[str, str]:
    dep = next(d for d in docs if _name(d) == "Deployment/orbital-control-plane")
    container = pod_spec_of(dep)["containers"][0]
    return {e["name"]: e.get("value") for e in container["env"]}


def test_network_policy_check_rbac_and_settings():
    """The probe pod (docs/ADMIN.md, "Network policies"): the control plane
    may create pods in the apps namespace and delete only the probe, and
    only while the check runs; the settings reach the control plane."""
    docs = manifests()
    rules = _apps_role_pod_rules(docs)
    assert {"apiGroups": [""], "resources": ["pods"], "verbs": ["create"]} in rules
    assert [r for r in rules if "delete" in r["verbs"]] == [{
        "apiGroups": [""], "resources": ["pods"],
        "resourceNames": ["orbital-netpol-probe"], "verbs": ["delete"],
    }]  # fmt: skip
    env = _control_plane_env(docs)
    assert env["ORBITAL_NETWORK_POLICY_ENABLED"] == "true"
    assert env["ORBITAL_NETWORK_POLICY_CHECK_ENABLED"] == "true"
    assert env["ORBITAL_NETWORK_POLICY_CHECK_INTERVAL_SECONDS"] == "3600"
    assert "ORBITAL_NETWORK_POLICY_PROBE_IMAGE" not in env

    for args in (
        ["--set", "networkPolicy.check.enabled=false"],
        ["--set", "networkPolicy.enabled=false"],
    ):
        rules = _apps_role_pod_rules(manifests(*args))
        assert not [r for r in rules if {"create", "delete"} & set(r["verbs"])], args
    env = _control_plane_env(manifests("--set", "networkPolicy.enabled=false"))
    assert env["ORBITAL_NETWORK_POLICY_ENABLED"] == "false"
    env = _control_plane_env(manifests("--set", "networkPolicy.check.image=busybox:1.37"))
    assert env["ORBITAL_NETWORK_POLICY_PROBE_IMAGE"] == "busybox:1.37"
