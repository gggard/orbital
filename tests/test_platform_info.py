"""GET /api/v1/platform: what the platform offers apps (agent support, §4.4
of docs/proposals/AGENT-SUPPORT.md). Who may call it is covered by the
access policy (tests/test_authz_matrix.py)."""

import pytest
from fastapi.testclient import TestClient

from orbital import __version__
from orbital.api.platform_info import _version_key
from orbital.config import get_settings


def _client(tmp_path, monkeypatch, **env):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "false")
    for name, value in env.items():
        monkeypatch.setenv(f"ORBITAL_{name}", value)
    get_settings.cache_clear()
    from orbital import db
    from orbital.main import app

    db.init_engine(f"sqlite:///{tmp_path}/test.db")
    return TestClient(app)


@pytest.fixture(autouse=True)
def _fresh_settings():
    yield
    get_settings.cache_clear()


def test_defaults(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        body = client.get("/api/v1/platform").json()
    assert body == {
        "version": __version__,
        "app_types": ["streamlit", "static", "python"],
        "python_versions": ["3.12"],
        "default_python_version": "3.12",
        "app_url_template": "http://{slug}.apps.local",
        "storage": {"enabled": False, "max_size": "10Gi"},
        "app_resources": {
            "cpu_request": "250m",
            "cpu_limit": "1",
            "memory_request": "512Mi",
            "memory_limit": "2Gi",
        },
        "hibernation": {"default_seconds": 43200, "max_seconds": 604800},
        "git_poll": {"default_interval_seconds": 600, "min_interval_seconds": 60},
    }


def test_follows_the_admins_settings(tmp_path, monkeypatch):
    with _client(
        tmp_path,
        monkeypatch,
        PYTHON_VERSIONS='{"3.13": "b:3.13", "3.9": "b:3.9", "3.12": "b:3.12"}',
        DEFAULT_PYTHON_VERSION="3.13",
        ROUTING_MODE="path",
        APPS_DOMAIN="example.com",
        APPS_URL_PORT="8080",
        APP_STORAGE_ENABLED="true",
        APP_STORAGE_MAX_SIZE="5Gi",
        APP_CPU_LIMIT="2",
        APP_MEM_LIMIT="4Gi",
    ) as client:
        body = client.get("/api/v1/platform").json()
    assert body["python_versions"] == ["3.9", "3.12", "3.13"]
    assert body["default_python_version"] == "3.13"
    assert body["app_url_template"] == "http://example.com:8080/app/{slug}/"
    assert body["storage"] == {"enabled": True, "max_size": "5Gi"}
    assert body["app_resources"]["cpu_limit"] == "2"
    assert body["app_resources"]["memory_limit"] == "4Gi"


def test_template_gives_the_apps_url(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        template = client.get("/api/v1/platform").json()["app_url_template"]
        app = client.post(
            "/api/v1/apps", json={"slug": "sales", "repo_url": "https://github.com/x/y"}
        ).json()
    assert template.replace("{slug}", "sales") == app["url"]


def test_says_nothing_internal(tmp_path, monkeypatch):
    with _client(
        tmp_path,
        monkeypatch,
        REGISTRY_PUSH_URL="registry.internal:5000",
        OIDC_ISSUER_URL="http://keycloak.internal/realms/x",
    ) as client:
        text = client.get("/api/v1/platform").text
    assert "internal" not in text
    assert "b:3" not in text and "streamlit-base" not in text  # base images


def test_version_key_orders_numerically():
    assert sorted(["3.13", "3.9", "3.12"], key=_version_key) == ["3.9", "3.12", "3.13"]
    assert _version_key("3.12") == (3, 12)
    assert _version_key("latest") == ()
