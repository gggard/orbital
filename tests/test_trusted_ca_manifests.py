"""Trusted CA certificates (issue #386, orbital.tls) in what the
reconciler applies: build, scan and app pods, the ConfigMaps carrying the
bundle, and the git calls. In-process and fast: part of mutation testing
(pyproject.toml); test_tls.py has the real TLS and script tests."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from orbital import tls
from orbital.api import credentials
from orbital.config import Settings
from orbital.k8s import builder, resources, scanner
from orbital.models import App, AppType, Build, ScanResult

# a test CA (its certificate only)
CA_FILE = Path(__file__).parent / "fixtures" / "trusted-ca.crt"


def _settings(**kw) -> Settings:
    return Settings(secrets_encryption_key=Settings().secrets_encryption_key, **kw)


@pytest.fixture
def ca_settings() -> Settings:
    return _settings(trusted_ca_file=str(CA_FILE))


def _app(app_type=AppType.streamlit) -> App:
    fields = {"main_file": "app.py", "python_version": "3.12"}
    if app_type == AppType.static:
        fields = {"output_dir": "dist"}
    return App(
        id="abc123def456", slug="demo", repo_url="https://git.example/x", branch="main",
        app_type=app_type, owner_groups=[], allowed_groups=[], **fields,
    )  # fmt: skip


def _containers(job: dict) -> dict[str, dict]:
    spec = job["spec"]["template"]["spec"]
    return {c["name"]: c for c in spec["initContainers"] + spec["containers"]}


def _env(container: dict) -> dict[str, str]:
    return {e["name"]: e["value"] for e in container["env"]}


# -- the git calls ---------------------------------------------------------------


def test_the_poller_passes_the_ca_to_git(monkeypatch, ca_settings):
    from orbital.k8s import reconciler

    seen = []
    monkeypatch.setattr(
        reconciler, "resolve_branch_head", lambda *a, **kw: seen.append(kw) or "sha"
    )
    r = reconciler.Reconciler.__new__(reconciler.Reconciler)
    r.settings = ca_settings
    app = App(repo_url="https://git.example/x", branch="main")
    r._resolve_head(app, None)
    assert seen == [{"trusted_ca": ca_settings.trusted_ca}]


def test_the_poller_passes_no_ca_without_one(monkeypatch):
    from orbital.k8s import reconciler

    seen = []
    monkeypatch.setattr(
        reconciler, "resolve_branch_head", lambda *a, **kw: seen.append(kw) or "sha"
    )
    r = reconciler.Reconciler.__new__(reconciler.Reconciler)
    r.settings = _settings()
    r._resolve_head(App(repo_url="https://git.example/x", branch="main"), None)
    assert seen == [{}]


@pytest.mark.parametrize("trusted", [False, True])
def test_the_credential_check_passes_the_ca_to_git(monkeypatch, trusted):
    settings = _settings(trusted_ca_file=str(CA_FILE)) if trusted else _settings()
    seen = []
    monkeypatch.setattr(credentials.gitcred, "auth_for", lambda cred, s: MagicMock(secrets=[]))
    monkeypatch.setattr(
        credentials.gitutil, "resolve_branch_head", lambda *a, **kw: seen.append(kw) or "sha"
    )
    credentials.check_access(MagicMock(), "https://git.example/x", "main", settings)
    (options,) = seen
    assert options.pop("trusted_ca", None) == (settings.trusted_ca if trusted else None)
    assert set(options) == {"timeout", "auth"}


# -- build pods ----------------------------------------------------------------


def test_builds_without_a_trusted_ca_are_unchanged():
    settings = _settings()
    assert builder.TRUSTED_CA_KEY not in builder.build_support_configmap(settings)["data"]
    job = builder.build_job(_app(), Build(id="b1", app_id="a"), settings)
    for container in _containers(job).values():
        assert not {"GIT_SSL_CAINFO", "TRUSTED_CA", "SSL_CERT_FILE", "TRUSTED_CA_FILE"} & set(
            _env(container)
        )


def test_builds_get_the_bundle(ca_settings):
    data = builder.build_support_configmap(ca_settings)["data"]
    assert data[builder.TRUSTED_CA_KEY] == tls.bundle(ca_settings.trusted_ca)
    job = builder.build_job(_app(), Build(id="b1", app_id="a"), ca_settings)
    containers = _containers(job)
    # every build container mounts the support ConfigMap at /scripts
    for container in containers.values():
        assert {"name": "scripts", "mountPath": "/scripts"} in container["volumeMounts"]
    assert _env(containers["fetch"])["GIT_SSL_CAINFO"] == builder.TRUSTED_CA_PATH
    assert _env(containers["detect"])["TRUSTED_CA"] == "true"
    buildkit = _env(containers["buildkit"])
    assert buildkit["SSL_CERT_FILE"] == buildkit["TRUSTED_CA_FILE"] == builder.TRUSTED_CA_PATH
    assert f"/scripts/{builder.TRUSTED_CA_KEY}" == builder.TRUSTED_CA_PATH


# -- scan pods -----------------------------------------------------------------


def _scan_job(settings: Settings) -> tuple[dict, dict]:
    app = App(id="abc123def456", slug="demo")
    job = scanner.scan_job(app, ScanResult(id="s1", build_id="b1", image="img"), settings)
    spec = job["spec"]["template"]["spec"]
    return spec, spec["containers"][0]


def test_scans_without_a_trusted_ca_are_unchanged():
    spec, trivy = _scan_job(_settings())
    assert "--insecure" in trivy["command"]
    assert spec["volumes"] == [{"name": "cache", "emptyDir": {}}]
    assert "SSL_CERT_FILE" not in {e["name"] for e in trivy["env"]}
    assert scanner.scan_trust(_settings()) == ""


def test_scans_trust_the_bundle(ca_settings):
    spec, trivy = _scan_job(ca_settings)
    assert {"name": "SSL_CERT_FILE", "value": tls.MOUNT_PATH} in trivy["env"]
    assert {"name": "trusted-ca", "configMap": {"name": tls.CONFIGMAP}} in spec["volumes"]
    assert {"name": "trusted-ca", "mountPath": tls.MOUNT_DIR, "readOnly": True} in trivy[
        "volumeMounts"
    ]
    # the registry itself is still plain HTTP
    assert "--insecure" in trivy["command"]
    assert scanner.scan_trust(ca_settings) == ca_settings.trusted_ca


def test_with_registry_tls_scans_verify_the_registry():
    registry_ca = CA_FILE.read_text()
    settings = _settings(registry_tls_enabled=True, registry_ca_cert=registry_ca)
    spec, trivy = _scan_job(settings)
    assert "--insecure" not in trivy["command"]
    assert {"name": "SSL_CERT_FILE", "value": tls.MOUNT_PATH} in trivy["env"]
    assert scanner.scan_trust(settings) == registry_ca.strip() + "\n"


# -- app pods ------------------------------------------------------------------


def _deployment(settings: Settings, app_type=AppType.streamlit) -> tuple[dict, dict]:
    app = _app(app_type)
    spec = resources.deployment(app, "img", settings, "now")["spec"]["template"]["spec"]
    return spec, spec["containers"][0]


def test_apps_get_the_bundle_only_when_the_admin_says_so(ca_settings):
    for settings in (_settings(trusted_ca_apps=True), ca_settings):
        spec, app = _deployment(settings)
        assert all(v["name"] != resources.TRUSTED_CA_VOLUME for v in spec["volumes"])
        assert "SSL_CERT_FILE" not in {e["name"] for e in app["env"]}


@pytest.mark.parametrize("app_type", [AppType.streamlit, AppType.python])
def test_apps_trust_the_bundle(app_type):
    settings = _settings(trusted_ca_file=str(CA_FILE), trusted_ca_apps=True)
    spec, app = _deployment(settings, app_type)
    assert {"name": "trusted-ca", "configMap": {"name": tls.CONFIGMAP}} in spec["volumes"]
    assert {"name": "trusted-ca", "mountPath": tls.MOUNT_DIR, "readOnly": True} in app[
        "volumeMounts"
    ]
    env = {e["name"]: e["value"] for e in app["env"]}
    assert env["SSL_CERT_FILE"] == env["REQUESTS_CA_BUNDLE"] == tls.MOUNT_PATH
    # added to the app's own environment
    assert env["HOME"] == "/home/appuser"


def test_static_apps_make_no_outbound_calls_and_get_nothing():
    settings = _settings(trusted_ca_file=str(CA_FILE), trusted_ca_apps=True)
    spec, _ = _deployment(settings, AppType.static)
    assert all(v["name"] != resources.TRUSTED_CA_VOLUME for v in spec["volumes"])


# -- the ConfigMaps the reconciler writes ---------------------------------------


def _ensure_setup(monkeypatch, settings: Settings) -> dict[str, dict]:
    from orbital.k8s import client as k8s_client
    from orbital.k8s import reconciler

    core = MagicMock()
    monkeypatch.setattr(k8s_client, "core", lambda: core)
    monkeypatch.setattr(k8s_client, "ensure_namespace", lambda name: None)
    r = reconciler.Reconciler.__new__(reconciler.Reconciler)
    r.settings = settings
    r.ensure_setup()
    maps = [c.args for c in core.create_namespaced_config_map.call_args_list]
    return {ns: body for ns, body in maps if body["metadata"]["name"] == tls.CONFIGMAP}


def test_no_trust_configmaps_without_a_trusted_ca(monkeypatch):
    assert _ensure_setup(monkeypatch, _settings(trusted_ca_apps=True)) == {}


def test_the_scans_namespace_gets_the_bundle(monkeypatch, ca_settings):
    maps = _ensure_setup(monkeypatch, ca_settings)
    assert list(maps) == [ca_settings.scans_namespace]
    bundle = maps[ca_settings.scans_namespace]["data"][tls.CONFIGMAP_KEY]
    assert bundle == tls.bundle(ca_settings.trusted_ca)


def test_the_apps_namespace_too_when_apps_trust_it(monkeypatch):
    settings = _settings(trusted_ca_file=str(CA_FILE), trusted_ca_apps=True)
    maps = _ensure_setup(monkeypatch, settings)
    assert set(maps) == {settings.scans_namespace, settings.apps_namespace}
    assert maps[settings.apps_namespace]["data"][tls.CONFIGMAP_KEY] == tls.bundle(
        settings.trusted_ca
    )


def test_registry_tls_alone_gives_scans_the_registry_ca(monkeypatch):
    registry_ca = CA_FILE.read_text()
    settings = _settings(registry_tls_enabled=True, registry_ca_cert=registry_ca)
    maps = _ensure_setup(monkeypatch, settings)
    assert list(maps) == [settings.scans_namespace]


def test_no_scans_no_scans_configmap(monkeypatch, ca_settings):
    settings = ca_settings.model_copy(update={"scan_enabled": False})
    assert _ensure_setup(monkeypatch, settings) == {}


def test_an_existing_bundle_is_replaced(monkeypatch, ca_settings):
    """Another start of the control plane, or a new CA: the ConfigMap is
    there already (409) and gets replaced, by name, in its namespace."""
    from kubernetes.client.exceptions import ApiException

    from orbital.k8s import client as k8s_client
    from orbital.k8s import reconciler

    core = MagicMock()
    core.create_namespaced_config_map.side_effect = ApiException(status=409)
    monkeypatch.setattr(k8s_client, "core", lambda: core)
    monkeypatch.setattr(k8s_client, "ensure_namespace", lambda name: None)
    r = reconciler.Reconciler.__new__(reconciler.Reconciler)
    r.settings = ca_settings.model_copy(update={"trusted_ca_apps": True})
    r.ensure_setup()
    replaced = [
        c.args for c in core.replace_namespaced_config_map.call_args_list
        if c.args[0] == tls.CONFIGMAP
    ]  # fmt: skip
    bundle = resources.trusted_ca_configmap("ns", ca_settings.trusted_ca)["data"]
    assert [(name, ns) for name, ns, _ in replaced] == [
        (tls.CONFIGMAP, ca_settings.scans_namespace),
        (tls.CONFIGMAP, ca_settings.apps_namespace),
    ]
    assert all(body["data"] == bundle for _, _, body in replaced)
    assert all(body["metadata"]["namespace"] == ns for _, ns, body in replaced)


def test_the_bundle_configmap(ca_settings):
    assert resources.trusted_ca_configmap("streamlit-scans", ca_settings.trusted_ca) == {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {
            "name": "orbital-trusted-ca",
            "namespace": "streamlit-scans",
            "labels": {"app.orbital.io/managed-by": "control-plane"},
        },
        "data": {"ca.crt": tls.bundle(ca_settings.trusted_ca)},
    }
