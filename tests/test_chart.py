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

import json
import os
import re
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from cryptography.fernet import Fernet
from pod_security import BASELINE, RESTRICTED, pod_spec_of, violations
from test_manifest_policy import BUILDKIT_EXCEPTIONS

from orbital.config import Settings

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
    "trusted-ca": [
        "--set-file", f"trustedCA.certificates={ROOT / 'tests' / 'fixtures' / 'trusted-ca.crt'}",
        "--set", "trustedCA.apps=true",
    ],
    "trusted-ca-existing-configmap": [
        "--set", "trustedCA.existingConfigMap=corp-ca", "--set", "trustedCA.key=bundle.pem",
        # base-image hooks read it with a lookup, which `helm template` can't do
        "--set", "baseImages.build=false", "--set", "baseImages.buildStatic=false",
    ],
    "app-storage": [
        "--set", "apps.storage.enabled=true",
        "--set", "apps.storage.storageClass=fast-ssd",
        "--set", "apps.storage.maxSize=50Gi",
        "--set", "monitoring.prometheusUrl=http://prometheus.monitoring.svc:9090",
    ],
    "monitoring": [
        "--set", "registry.internal.enabled=true",
        "--set", "monitoring.serviceMonitor.enabled=true",
        "--set", "monitoring.serviceMonitor.labels.release=kps",
        "--set", "monitoring.prometheusRule.enabled=true",
        "--set", "monitoring.grafanaDashboard.enabled=true",
        "--set", "monitoring.grafanaDashboard.namespace=monitoring",
        "--set", "monitoring.scrapeFrom.namespaceSelector.matchLabels.team=monitoring",
    ],
}  # fmt: skip
# the Prometheus Operator's kinds (ServiceMonitor, PrometheusRule) aren't in
# the Kubernetes schemas: validated against the published CRD catalog
CRD_SCHEMAS = (
    "https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/"
    "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
)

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
         "-kubernetes-version", KUBERNETES_VERSION,
         "-schema-location", "default", "-schema-location", CRD_SCHEMAS, "-"],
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


def test_builds_rbac_covers_the_build_credential_secrets():
    """A private repository's build gets a credential Secret (issue #356):
    the control plane creates it, makes the Job own it, lists and deletes
    it - and never needs to read one back."""
    role = next(d for d in manifests() if _name(d) == "Role/orbital-builds")
    secret_rules = [r for r in role["rules"] if "secrets" in r["resources"]]
    verbs = ["list", "create", "patch", "delete"]
    assert secret_rules == [{"apiGroups": [""], "resources": ["secrets"], "verbs": verbs}]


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


def test_system_packages_reach_the_control_plane(monkeypatch):
    """builds.systemPackages (issue #362): rendered only when set, and in the
    form the control plane's settings read."""
    env = _control_plane_env(manifests())
    assert not {"ORBITAL_SYSTEM_PACKAGES_ALLOWED", "ORBITAL_APT_PROXY", "ORBITAL_APT_MIRROR"} & set(
        env
    )
    env = _control_plane_env(manifests(
        "--set", "builds.systemPackages.allowed={graphviz,poppler-utils,g++}",
        "--set", "builds.systemPackages.aptProxy=http://apt-cacher.infra:3142",
        "--set", "builds.systemPackages.aptMirror=https://mirror.example.com/deb",
    ))  # fmt: skip
    assert env["ORBITAL_SYSTEM_PACKAGES_ALLOWED"] == '["graphviz","poppler-utils","g++"]'
    for name in ("ORBITAL_SYSTEM_PACKAGES_ALLOWED", "ORBITAL_APT_PROXY", "ORBITAL_APT_MIRROR"):
        monkeypatch.setenv(name, env[name])
    settings = Settings()
    assert settings.system_packages_allowed == ["graphviz", "poppler-utils", "g++"]
    assert settings.apt_proxy == "http://apt-cacher.infra:3142"
    assert settings.apt_mirror == "https://mirror.example.com/deb"


def test_build_pods_may_reach_extra_egress_peers():
    """networkPolicy.builds.egress: e.g. an in-cluster apt proxy, which the
    builds' internet rule (privateCidrs excepted) doesn't reach - for build
    pods only, not scans."""

    def egress(docs: list[dict], namespace: str) -> list[dict]:
        policy = next(
            d for d in docs
            if d["kind"] == "NetworkPolicy" and d["metadata"]["namespace"] == namespace
        )  # fmt: skip
        return policy["spec"]["egress"]

    peer = {"namespaceSelector": {"matchLabels": {"team": "infra"}},
            "podSelector": {"matchLabels": {"app": "apt-cacher-ng"}}}  # fmt: skip
    default = manifests()
    docs = manifests(
        "--set", "networkPolicy.builds.egress[0].namespaceSelector.matchLabels.team=infra",
        "--set", "networkPolicy.builds.egress[0].podSelector.matchLabels.app=apt-cacher-ng",
    )  # fmt: skip
    added = [rule for rule in egress(docs, "streamlit-builds")
             if rule not in egress(default, "streamlit-builds")]  # fmt: skip
    assert added == [{"to": [peer]}]
    assert egress(docs, "streamlit-scans") == egress(default, "streamlit-scans")


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["builds.systemPackages.allowed={graphviz,Graphviz}"],
         'builds.systemPackages.allowed: "Graphviz" is not a Debian package name'),
        (["builds.systemPackages.allowed={-y}"],
         'builds.systemPackages.allowed: "-y" is not a Debian package name'),
        (["builds.systemPackages.aptProxy=http://user:pw@proxy:3128"],
         "builds.systemPackages.aptProxy must be an http:// or https:// URL"),
        (["builds.systemPackages.aptMirror=ftp://mirror"],
         "builds.systemPackages.aptMirror must be an http:// or https:// URL"),
    ],
)  # fmt: skip
def test_system_package_values_are_checked_when_rendering(args, message):
    """Before an install or upgrade, not when the control plane refuses to start."""
    result = render(*[a for arg in args for a in ("--set", arg)])
    assert result.returncode != 0
    assert message in result.stderr


def test_app_storage_settings_rbac_and_quota():
    """Persistent storage (issue #360): off unless enabled, its settings
    reach the control plane, which may manage app volumes even while it's
    off (deleting an app, or the orphan sweep, still takes its volume),
    within the apps namespace's quota."""
    docs = manifests()
    env = _control_plane_env(docs)
    assert env["ORBITAL_APP_STORAGE_ENABLED"] == "false"
    assert env["ORBITAL_APP_STORAGE_CLASS"] == ""
    assert env["ORBITAL_APP_STORAGE_MAX_SIZE"] == "10Gi"
    assert "ORBITAL_PROMETHEUS_URL" not in env
    role = next(d for d in docs if _name(d) == "Role/orbital-apps")
    assert [r for r in role["rules"] if "persistentvolumeclaims" in r["resources"]] == [{
        "apiGroups": [""], "resources": ["persistentvolumeclaims"],
        "verbs": ["get", "list", "create", "patch", "delete"],
    }]  # fmt: skip
    quota = next(d for d in docs if _name(d) == "ResourceQuota/orbital-apps-quota")
    assert quota["spec"]["hard"]["persistentvolumeclaims"] == "50"
    assert quota["spec"]["hard"]["requests.storage"] == "200Gi"

    env = _control_plane_env(manifests(*VALUE_SETS["app-storage"]))
    assert env["ORBITAL_APP_STORAGE_ENABLED"] == "true"
    assert env["ORBITAL_APP_STORAGE_CLASS"] == "fast-ssd"
    assert env["ORBITAL_APP_STORAGE_MAX_SIZE"] == "50Gi"
    assert env["ORBITAL_PROMETHEUS_URL"] == "http://prometheus.monitoring.svc:9090"


# -- monitoring (docs/ADMIN.md, "Monitoring") -----------------------------------------


def _metric_names(expr: str) -> set[str]:
    """Metric names a PromQL expression reads (identifiers before `{` or `[`,
    minus functions and keywords)."""
    words = set(re.findall(r"\b([a-zA-Z_:][a-zA-Z0-9_:]*)\s*(?=[{\[])", expr))
    return {w for w in words if w.startswith(("orbital_", "process_", "up"))}


def _produced_metrics() -> set[str]:
    """Every series name the control plane and the registry gateway export."""
    from prometheus_client.parser import text_string_to_metric_families

    from orbital import registry_auth, telemetry

    names = set()
    for registry in (telemetry.REGISTRY, registry_auth.METRICS):
        for family in registry.collect():
            names.add(family.name)
            names.update(sample.name for sample in family.samples)
            if family.type == "histogram":
                names.update(f"{family.name}_{s}" for s in ("bucket", "count", "sum"))
            if family.type == "counter":
                names.add(f"{family.name}_total")
    # read from the database at scrape time, and the NetworkPolicy check's
    from orbital.api.prometheus import render as netpol_render
    from orbital.k8s.netpol import CheckResult
    from orbital.models import NetworkPolicyStatus

    text = netpol_render(CheckResult(NetworkPolicyStatus.enforced, None, None))
    names.update(f.name for f in text_string_to_metric_families(text))
    names.update({"orbital_tenant_isolation_enforced", "orbital_info", "orbital_apps",
                  "orbital_app_state", "orbital_builds_in_progress",
                  "orbital_app_vulnerabilities", "up"})  # fmt: skip
    return names


def test_monitoring_is_off_by_default():
    kinds = {d["kind"] for d in manifests()}
    assert not kinds & {"ServiceMonitor", "PrometheusRule"}
    assert not any(d["metadata"]["name"].endswith("grafana-dashboard") for d in manifests())


def test_service_monitors_select_the_control_plane_and_the_gateway():
    docs = manifests(*VALUE_SETS["monitoring"])
    services = [d for d in docs if d["kind"] == "Service"]
    monitors = [d for d in docs if d["kind"] == "ServiceMonitor"]
    assert {m["metadata"]["name"] for m in monitors} == {
        "orbital-control-plane", "orbital-registry"}  # fmt: skip
    for monitor in monitors:
        assert monitor["metadata"]["labels"]["release"] == "kps"
        wanted = monitor["spec"]["selector"]["matchLabels"]
        matched = [s for s in services
                   if wanted.items() <= s["metadata"]["labels"].items()]  # fmt: skip
        assert len(matched) == 1, monitor["metadata"]["name"]
        port = monitor["spec"]["endpoints"][0]["port"]
        assert port in {p.get("name") for p in matched[0]["spec"]["ports"]}
    # the gateway serves its metrics on that port
    registry = next(d for d in docs if d["kind"] == "Deployment"
                    and d["metadata"]["name"] == "orbital-registry")  # fmt: skip
    authz = next(c for c in pod_spec_of(registry)["containers"] if c["name"] == "authz")
    assert "--metrics-port" in authz["command"]


def test_prometheus_may_scrape_the_control_plane():
    docs = manifests(*VALUE_SETS["monitoring"])
    policy = next(d for d in docs if d["kind"] == "NetworkPolicy"
                  and d["metadata"]["name"].endswith("control-plane-default-deny"))  # fmt: skip
    rules = policy["spec"]["ingress"]
    assert {"from": [{"namespaceSelector": {"matchLabels": {"team": "monitoring"}}}],
            "ports": [{"protocol": "TCP", "port": 8000}]} in rules  # fmt: skip


def test_alerts_and_dashboard_read_metrics_that_exist():
    """Every metric an alert or a dashboard panel queries is one Orbital
    exports: a renamed metric must not leave a silent alert or empty panel."""
    docs = manifests(*VALUE_SETS["monitoring"])
    rule = next(d for d in docs if d["kind"] == "PrometheusRule")
    alerts = rule["spec"]["groups"][0]["rules"]
    assert {a["alert"] for a in alerts} >= {
        "OrbitalReconcilerStalled", "OrbitalTenantIsolationNotEnforced",
        "OrbitalAppDeployFailed", "OrbitalBuildDeniedByRegistry"}  # fmt: skip
    dashboard_cm = next(d for d in docs if d["kind"] == "ConfigMap"
                        and d["metadata"]["name"] == "orbital-grafana-dashboard")  # fmt: skip
    assert dashboard_cm["metadata"]["namespace"] == "monitoring"
    assert dashboard_cm["metadata"]["labels"]["grafana_dashboard"] == "1"
    dashboard = json.loads(dashboard_cm["data"]["orbital.json"])
    assert dashboard["uid"] == "orbital"
    exprs = [a["expr"] for a in alerts] + [
        t["expr"] for p in dashboard["panels"] for t in p.get("targets", [])
    ]
    produced = _produced_metrics()
    for expr in exprs:
        missing = _metric_names(expr) - produced
        assert not missing, f"{expr!r} reads {missing}"
    # the alerts select this release's Services, as the ServiceMonitors name them
    assert all('namespace="orbital-platform"' in a["expr"] for a in alerts)


def test_alert_rules_are_valid_promql(tmp_path):
    """promtool's own check, when it's installed (PROMTOOL_BIN or PATH)."""
    promtool = os.environ.get("PROMTOOL_BIN") or shutil.which("promtool")
    if not promtool:
        pytest.skip("promtool not installed")
    docs = manifests(*VALUE_SETS["monitoring"])
    rule = next(d for d in docs if d["kind"] == "PrometheusRule")
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(rule["spec"]))
    result = subprocess.run([promtool, "check", "rules", str(path)],
                            capture_output=True, text=True)  # fmt: skip
    assert result.returncode == 0, result.stdout + result.stderr


# -- trusted CA certificates (issue #386) ---------------------------------------

TRUSTED_CA = ROOT / "tests" / "fixtures" / "trusted-ca.crt"


def _control_plane_pod(docs: list[dict]) -> dict:
    return next(d for d in docs if _name(d) == "Deployment/orbital-control-plane")["spec"][
        "template"
    ]


def _scans_configmap_rules(docs: list[dict]) -> list[dict]:
    role = next(d for d in docs if _name(d) == "Role/orbital-scans")
    return [r for r in role["rules"] if "configmaps" in r["resources"]]


def test_no_trusted_ca_by_default():
    docs = manifests()
    assert "ConfigMap/orbital-trusted-ca" not in {_name(d) for d in docs}
    pod = _control_plane_pod(docs)
    assert "ORBITAL_TRUSTED_CA_FILE" not in _control_plane_env(docs)
    assert "annotations" not in pod["metadata"]
    assert all(v["name"] != "trusted-ca" for v in pod["spec"].get("volumes", []))
    assert _scans_configmap_rules(docs) == []
    # nothing mounts or passes a bundle (the Python base image's Dockerfile
    # always has the secret mount: without the secret it mounts nothing)
    for doc in docs:
        assert "trusted-ca" not in json.dumps(doc), _name(doc)
        assert "--secret" not in json.dumps(doc), _name(doc)


def test_trusted_ca_certificates_reach_the_control_plane(monkeypatch, tmp_path):
    pem = TRUSTED_CA.read_text()
    docs = manifests("--set-file", f"trustedCA.certificates={TRUSTED_CA}")
    cm = next(d for d in docs if _name(d) == "ConfigMap/orbital-trusted-ca")
    assert cm["metadata"]["namespace"] == "orbital-platform"
    assert cm["data"] == {"ca.crt": pem}
    pod = _control_plane_pod(docs)
    assert {"name": "trusted-ca", "configMap": {"name": "orbital-trusted-ca"}} in pod["spec"][
        "volumes"
    ]
    mounts = pod["spec"]["containers"][0]["volumeMounts"]
    assert {
        "name": "trusted-ca",
        "mountPath": "/etc/orbital/trusted-ca",
        "readOnly": True,
    } in mounts
    # a change restarts the control plane
    checksum = pod["metadata"]["annotations"]["checksum/trusted-ca"]
    other = _control_plane_pod(manifests("--set", "trustedCA.certificates=x"))
    assert other["metadata"]["annotations"]["checksum/trusted-ca"] != checksum
    env = _control_plane_env(docs)
    assert env["ORBITAL_TRUSTED_CA_FILE"] == "/etc/orbital/trusted-ca/ca.crt"
    assert env["ORBITAL_TRUSTED_CA_APPS"] == "false"
    # the settings read what the chart mounts
    (tmp_path / "ca.crt").write_text(cm["data"]["ca.crt"])
    monkeypatch.setenv("ORBITAL_TRUSTED_CA_FILE", str(tmp_path / "ca.crt"))
    assert Settings().trusted_ca == pem
    # and may write the scan pods' bundle
    assert _scans_configmap_rules(docs) == [
        {"apiGroups": [""], "resources": ["configmaps"], "verbs": ["create"]},
        {
            "apiGroups": [""], "resources": ["configmaps"],
            "resourceNames": ["orbital-trusted-ca"], "verbs": ["update"],
        },
    ]  # fmt: skip


def test_apps_trust_them_when_the_admin_says_so():
    env = _control_plane_env(
        manifests(
            "--set-file", f"trustedCA.certificates={TRUSTED_CA}", "--set", "trustedCA.apps=true"
        )
    )
    assert env["ORBITAL_TRUSTED_CA_APPS"] == "true"


def test_trusted_ca_from_an_existing_configmap():
    docs = manifests(*VALUE_SETS["trusted-ca-existing-configmap"])
    assert "ConfigMap/orbital-trusted-ca" not in {_name(d) for d in docs}
    pod = _control_plane_pod(docs)
    assert {"name": "trusted-ca", "configMap": {"name": "corp-ca"}} in pod["spec"]["volumes"]
    assert _control_plane_env(docs)["ORBITAL_TRUSTED_CA_FILE"] == (
        "/etc/orbital/trusted-ca/bundle.pem"
    )
    # the chart can't see a change to it: restarting is the admin's (docs/ADMIN.md)
    assert "annotations" not in pod["metadata"]


def test_registry_tls_lets_the_control_plane_write_the_scans_bundle():
    docs = manifests(*VALUE_SETS["internal-registry-tls"])
    assert len(_scans_configmap_rules(docs)) == 2


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (
            ["--set", "trustedCA.certificates=x", "--set", "trustedCA.existingConfigMap=corp-ca"],
            "trustedCA: set certificates or existingConfigMap, not both",
        ),
        (
            ["--set", "trustedCA.existingConfigMap=corp-ca"],
            "trustedCA.existingConfigMap: ConfigMap orbital-platform/corp-ca with key ca.crt "
            "not found",
        ),
    ],
    ids=["both", "existing-configmap-with-base-image-builds"],
)
def test_trusted_ca_values_are_checked_when_rendering(args, message):
    result = render(*args)
    assert result.returncode != 0
    assert message in result.stderr


def test_base_image_builds_trust_them():
    """The post-install base-image builds: buildkitd's pulls (both), and pip
    through a BuildKit secret (Python), never stored in the image."""
    pem = TRUSTED_CA.read_text()
    docs = manifests("--set-file", f"trustedCA.certificates={TRUSTED_CA}")
    for name in ("orbital-base-image-build", "orbital-static-base-image-build"):
        cm = next(d for d in docs if _name(d) == f"ConfigMap/{name}")
        assert cm["data"]["trusted-ca.crt"] == pem
    jobs = [d for d in docs if d["kind"] == "Job" and "-base-" in d["metadata"]["name"]]
    assert len(jobs) == 2
    for job in jobs:
        container = pod_spec_of(job)["containers"][0]
        script = container["command"][2]
        assert "export SSL_CERT_FILE=/tmp/ca-bundle.crt" in script
        assert {
            "name": "buildkitd-config",
            "mountPath": "/etc/orbital/trusted-ca.crt",
            "subPath": "trusted-ca.crt",
        } in container["volumeMounts"]
        python = "static" not in job["metadata"]["name"]
        assert ("--secret id=orbital-ca,src=/tmp/ca-bundle.crt" in script) == python
    dockerfile = (CHART / "files" / "base-image.Dockerfile").read_text()
    assert "--mount=type=secret,id=orbital-ca" in dockerfile
    assert "COPY" not in dockerfile


# -- the upstream images (issue #395) ---------------------------------------------------


def _base_image_args(docs: list[dict]) -> dict[str, str]:
    """Each base-image Job's `--opt build-arg:BASE_IMAGE=` value, by its kind."""
    args = {}
    for job in docs:
        if job["kind"] != "Job" or "-base-" not in job["metadata"]["name"]:
            continue
        kind = job["spec"]["template"]["metadata"]["labels"]["app.orbital.io/base-image"]
        script = pod_spec_of(job)["containers"][0]["command"][2]
        values = re.findall(r"--opt build-arg:BASE_IMAGE=(\S+) ", script)
        assert len(values) == 1, script
        args[kind] = values[0]
    return args


def test_base_images_are_built_on_the_configured_upstream_images():
    assert _base_image_args(manifests()) == {
        "python-3.12": "python:3.12-slim-bookworm",
        "static": "nginx:1.30-alpine",
    }
    digest = "sha256:" + "b" * 64
    docs = manifests(
        "--set", "baseImages.pythonVersions={3.11,3.13}",
        "--set", "baseImages.pythonFrom=registry.example.com/hardened/python:{version}-dev",
        "--set", f"baseImages.staticFrom=registry.example.com/hardened/nginx:1.30@{digest}",
    )  # fmt: skip
    assert _base_image_args(docs) == {
        "python-3.11": "registry.example.com/hardened/python:3.11-dev",
        "python-3.13": "registry.example.com/hardened/python:3.13-dev",
        "static": f"registry.example.com/hardened/nginx:1.30@{digest}",
    }


def test_the_node_image_reaches_the_control_plane(monkeypatch):
    assert _control_plane_env(manifests())["ORBITAL_NODE_IMAGE"] == "node:24-alpine"
    env = _control_plane_env(
        manifests("--set", "builds.nodeImage=registry.example.com/mirror/node:24-alpine")
    )
    monkeypatch.setenv("ORBITAL_NODE_IMAGE", env["ORBITAL_NODE_IMAGE"])
    assert Settings().node_image == "registry.example.com/mirror/node:24-alpine"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("baseImages.pythonFrom", "python:{version} AS x"),
        ("baseImages.pythonFrom", "python:{version};id"),
        ("baseImages.staticFrom", "nginx:1.30\nRUN id"),
        ("baseImages.staticFrom", "nginx:$(id)"),
        ("builds.nodeImage", "node'x"),
        ("builds.nodeImage", ""),
    ],
)
def test_upstream_images_are_checked_when_rendering(key, value):
    """They reach a Dockerfile's FROM and a build's command line."""
    result = render("--set-string", f"{key}={value}")
    assert result.returncode != 0
    assert f"{key}: " in result.stderr
    assert "is not an image reference" in result.stderr


def test_the_static_base_image_needs_no_shell():
    """No RUN step, and nginx started directly: it builds on and runs from
    a shell-less nginx image (issue #395)."""
    dockerfile = (CHART / "files" / "static-base-image.Dockerfile").read_text()
    instructions = [line.split(" ", 1)[0] for line in dockerfile.split("\n")
                    if line and not line.startswith("#")]  # fmt: skip
    assert "RUN" not in instructions
    assert 'ENTRYPOINT []' in dockerfile
    assert 'CMD ["nginx", "-g", "daemon off;"]' in dockerfile
    # nginx creates its temporary directories, but not their parents: they
    # go directly in /tmp, the only writable path (an emptyDir)
    conf = (CHART / "files" / "static-base-image.nginx.conf").read_text()
    paths = re.findall(r"^\s*(?:pid|\w+_temp_path)\s+(\S+);", conf, re.MULTILINE)
    assert len(paths) == 6
    assert all(re.fullmatch(r"/tmp/[\w.]+", p) for p in paths), paths


def test_the_local_base_images_are_the_charts():
    """deploy/base-image (make setup-minikube) builds what the chart builds."""
    local = ROOT / "deploy" / "base-image"
    files = CHART / "files"
    assert (local / "Dockerfile").read_text() == (files / "base-image.Dockerfile").read_text()
    assert (local / "static" / "Dockerfile").read_text() == (
        files / "static-base-image.Dockerfile"
    ).read_text()
    assert (local / "static" / "nginx.conf").read_text() == (
        files / "static-base-image.nginx.conf"
    ).read_text()
