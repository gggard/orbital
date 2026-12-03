"""Hibernation: idle apps sleep, wake on the next request (SPEC §4.8/§5.6)."""

import time
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from kubernetes.client import ApiException

from orbital.config import Settings, get_settings
from orbital.k8s import resources
from orbital.models import App, AppState, AppType


def make_app(
    slug="demo",
    public=True,
    state=AppState.running,
    hibernate_enabled=True,
    hibernate_after_seconds=None,
) -> App:
    return App(
        id="abc123def456",
        slug=slug,
        repo_url="https://github.com/x/y",
        app_type=AppType.streamlit,
        public=public,
        state=state,
        owner_groups=[],
        allowed_groups=[],
        hibernate_enabled=hibernate_enabled,
        hibernate_after_seconds=hibernate_after_seconds,
    )


# -- k8s/resources.ingress(): backend + activity-beacon annotations --------


@pytest.fixture
def settings() -> Settings:
    return Settings(
        apps_domain="apps.example.com",
        control_plane_service_host="cp.orbital-platform.svc.cluster.local",
        _env_file=None,
    )


def _backend(ing: dict) -> dict:
    return ing["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"]


def test_sleeping_app_routes_to_wake_service(settings):
    ing = resources.ingress(make_app(state=AppState.sleeping), settings)
    backend = _backend(ing)
    assert backend["name"] == resources.WAKE_SERVICE_NAME
    assert backend["port"]["number"] == settings.control_plane_service_port


def test_running_app_routes_to_own_service(settings):
    app = make_app(state=AppState.running)
    ing = resources.ingress(app, settings)
    assert _backend(ing)["name"] == resources.name_for(app)


MIRROR_REQUEST_BODY = "nginx.ingress.kubernetes.io/mirror-request-body"


def test_public_app_gets_activity_mirror(settings):
    app = make_app(public=True, state=AppState.running)
    ann = resources.ingress(app, settings)["metadata"]["annotations"]
    assert ann[resources.MIRROR_TARGET] == (
        f"{settings.internal_base_url()}/activity/{app.id}?ip=$remote_addr"
    )
    assert ann[MIRROR_REQUEST_BODY] == "off"
    # a mirror, never an auth_request: with one, nginx answers 500 for the
    # app whenever the control plane is down (restarting for an upgrade)
    assert resources.AUTH_URL not in ann
    assert "nginx.ingress.kubernetes.io/auth-signin" not in ann


def test_public_app_activity_mirror_uses_authz_base_url_override():
    # dev setups where the control plane isn't an in-cluster Service (see
    # ORBITAL_AUTHZ_BASE_URL in docs/DEVELOPMENT.md) need this for public apps
    # too - not just the private-app /authz annotation.
    s = Settings(
        apps_domain="apps.example.com",
        control_plane_service_host="cp.orbital-platform.svc.cluster.local",
        authz_base_url="http://192.168.58.1:8000",
        _env_file=None,
    )
    app = make_app(public=True, state=AppState.running)
    ann = resources.ingress(app, s)["metadata"]["annotations"]
    assert ann[resources.MIRROR_TARGET] == (
        f"http://192.168.58.1:8000/activity/{app.id}?ip=$remote_addr"
    )


def test_sleeping_app_has_no_activity_beacon(settings):
    app = make_app(public=True, state=AppState.sleeping)
    ann = resources.ingress(app, settings)["metadata"]["annotations"]
    assert not {resources.AUTH_URL, resources.MIRROR_TARGET, MIRROR_REQUEST_BODY} & set(ann)


def test_per_app_hibernation_disabled_skips_beacon(settings):
    app = make_app(public=True, state=AppState.running, hibernate_enabled=False)
    ann = resources.ingress(app, settings)["metadata"]["annotations"]
    assert not {resources.AUTH_URL, resources.MIRROR_TARGET, MIRROR_REQUEST_BODY} & set(ann)


def test_private_app_has_no_activity_mirror():
    # its authz auth_request records activity (and must gate the request)
    s = Settings(
        apps_domain="apps.example.com",
        auth_enabled=True,
        control_plane_service_host="cp.orbital-platform.svc.cluster.local",
        _env_file=None,
    )
    ann = resources.ingress(make_app(public=False), s)["metadata"]["annotations"]
    assert resources.AUTH_URL in ann
    assert not {resources.MIRROR_TARGET, MIRROR_REQUEST_BODY} & set(ann)


def test_settings_reject_max_timeout_below_default_timeout():
    with pytest.raises(ValueError, match="ORBITAL_HIBERNATION_MAX_TIMEOUT_SECONDS"):
        Settings(
            hibernation_timeout_seconds=7200,
            hibernation_max_timeout_seconds=3600,
            _env_file=None,
        )


def test_platform_hibernation_disabled_skips_wake_backend():
    s = Settings(apps_domain="apps.example.com", control_plane_service_host="", _env_file=None)
    app = make_app(state=AppState.sleeping)
    assert _backend(resources.ingress(app, s))["name"] == resources.name_for(app)


def test_private_app_auth_url_falls_back_to_internal_base_url():
    s = Settings(
        apps_domain="apps.example.com",
        auth_enabled=True,
        control_plane_service_host="cp.orbital-platform.svc.cluster.local",
        _env_file=None,
    )
    app = make_app(public=False, state=AppState.running)
    ing = resources.ingress(app, s)
    assert ing["metadata"]["annotations"]["nginx.ingress.kubernetes.io/auth-url"] == (
        f"{s.internal_base_url()}/authz/{app.id}"
    )


def test_wake_service_shape(settings):
    svc = resources.wake_service(settings)
    assert svc["metadata"]["name"] == resources.WAKE_SERVICE_NAME
    assert svc["spec"]["type"] == "ExternalName"
    assert svc["spec"]["externalName"] == settings.control_plane_service_host


def test_wake_endpoints_not_needed_for_hostname_target(settings):
    # ExternalName + cluster DNS handles a real hostname on its own.
    assert resources.wake_endpoints(settings) is None


def test_wake_service_for_ip_host_skips_external_name():
    # ExternalName targets go through ingress-nginx's own DNS resolver, which
    # NXDOMAINs on a bare IP "hostname" (see docs/DEVELOPMENT.md and
    # wake_service()'s docstring) - a selectorless Service + Endpoints
    # (test_wake_endpoints_for_ip_host below) routes by IP without DNS.
    s = Settings(
        apps_domain="apps.example.com",
        control_plane_service_host="192.168.49.1",
        _env_file=None,
    )
    svc = resources.wake_service(s)
    assert svc["metadata"]["name"] == resources.WAKE_SERVICE_NAME
    assert svc["spec"].get("type") != "ExternalName"
    assert "externalName" not in svc["spec"]
    assert "selector" not in svc["spec"]
    assert svc["spec"]["ports"] == [
        {"port": s.control_plane_service_port, "targetPort": s.control_plane_service_port}
    ]


def test_wake_endpoints_for_ip_host():
    s = Settings(
        apps_domain="apps.example.com",
        control_plane_service_host="192.168.49.1",
        _env_file=None,
    )
    endpoints = resources.wake_endpoints(s)
    assert endpoints["metadata"]["name"] == resources.WAKE_SERVICE_NAME
    assert endpoints["subsets"] == [
        {
            "addresses": [{"ip": "192.168.49.1"}],
            "ports": [{"port": s.control_plane_service_port}],
        }
    ]


# -- reconciler: hibernate / wake state transitions -------------------------


@pytest.fixture
def reconciler(monkeypatch):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", "sqlite://")
    get_settings.cache_clear()
    from orbital.k8s.reconciler import Reconciler

    r = Reconciler()
    yield r
    get_settings.cache_clear()


def _mock_k8s(monkeypatch):
    from orbital.k8s import client as k8s_client

    apps_v1, core, networking = MagicMock(), MagicMock(), MagicMock()
    networking.read_namespaced_ingress.side_effect = ApiException(status=404)
    monkeypatch.setattr(k8s_client, "apps_v1", lambda: apps_v1)
    monkeypatch.setattr(k8s_client, "core", lambda: core)
    monkeypatch.setattr(k8s_client, "networking", lambda: networking)
    return apps_v1, core, networking


def test_ensure_setup_applies_wake_endpoints_for_ip_host(monkeypatch):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", "sqlite://")
    monkeypatch.setenv("ORBITAL_CONTROL_PLANE_SERVICE_HOST", "192.168.49.1")
    get_settings.cache_clear()
    from orbital.k8s.reconciler import Reconciler

    _, core, _ = _mock_k8s(monkeypatch)
    reconciler = Reconciler()
    reconciler.ensure_setup()
    core.create_namespaced_endpoints.assert_called_once()
    call = core.create_namespaced_endpoints.call_args
    assert call.args[0] == reconciler.settings.apps_namespace
    assert call.args[1]["metadata"]["name"] == resources.WAKE_SERVICE_NAME
    assert call.args[1]["subsets"][0]["addresses"] == [{"ip": "192.168.49.1"}]
    get_settings.cache_clear()


def test_ensure_setup_skips_wake_endpoints_for_hostname(monkeypatch):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", "sqlite://")
    monkeypatch.setenv(
        "ORBITAL_CONTROL_PLANE_SERVICE_HOST",
        "orbital-control-plane.orbital-platform.svc.cluster.local",
    )
    get_settings.cache_clear()
    from orbital.k8s.reconciler import Reconciler

    _, core, _ = _mock_k8s(monkeypatch)
    reconciler = Reconciler()
    reconciler.ensure_setup()
    core.create_namespaced_service.assert_called_once()  # wake_service itself is still applied
    core.create_namespaced_endpoints.assert_not_called()
    get_settings.cache_clear()


def _fake_cluster(monkeypatch):
    from fake_k8s import FakeCluster

    from orbital.k8s import client as k8s_client

    cluster = FakeCluster()
    monkeypatch.setattr(k8s_client, "networking", lambda: cluster)
    return cluster


def _stored_ingress(cluster, reconciler, app) -> dict:
    return cluster.objects[("ingress", reconciler.settings.apps_namespace, resources.name_for(app))]


def test_ensure_ingress_moves_an_auth_url_beacon_to_the_mirror(reconciler, monkeypatch):
    """An Ingress written before the mirror calls the beacon as an
    auth_request: the upgraded reconciler rewrites it."""
    cluster = _fake_cluster(monkeypatch)
    app = make_app(public=True, state=AppState.running)
    old = resources.ingress(app, reconciler.settings)
    annotations = old["metadata"]["annotations"]
    del annotations[resources.MIRROR_TARGET], annotations[MIRROR_REQUEST_BODY]
    annotations[resources.AUTH_URL] = f"{reconciler.settings.internal_base_url()}/activity/{app.id}"
    cluster.create_namespaced_ingress(reconciler.settings.apps_namespace, old)

    reconciler._ensure_ingress(app)

    stored = _stored_ingress(cluster, reconciler, app)["metadata"]["annotations"]
    assert stored == resources.ingress(app, reconciler.settings)["metadata"]["annotations"]
    assert resources.AUTH_URL not in stored


def test_ensure_ingress_rewrites_a_changed_mirror_target(reconciler, monkeypatch):
    cluster = _fake_cluster(monkeypatch)
    app = make_app(public=True, state=AppState.running)
    old = resources.ingress(app, reconciler.settings)
    old["metadata"]["annotations"][resources.MIRROR_TARGET] = (
        f"http://192.168.58.1:8000/activity/{app.id}?ip=$remote_addr"
    )
    cluster.create_namespaced_ingress(reconciler.settings.apps_namespace, old)

    reconciler._ensure_ingress(app)

    stored = _stored_ingress(cluster, reconciler, app)["metadata"]["annotations"]
    assert stored[resources.MIRROR_TARGET] == (
        f"{reconciler.settings.internal_base_url()}/activity/{app.id}?ip=$remote_addr"
    )


def test_ensure_ingress_leaves_a_converged_ingress_alone(reconciler, monkeypatch):
    cluster = _fake_cluster(monkeypatch)
    app = make_app(public=True, state=AppState.running)
    cluster.create_namespaced_ingress(
        reconciler.settings.apps_namespace, resources.ingress(app, reconciler.settings)
    )
    before = _stored_ingress(cluster, reconciler, app)

    reconciler._ensure_ingress(app)

    assert _stored_ingress(cluster, reconciler, app) is before  # not replaced


def test_ensure_ingress_follows_a_changed_apps_domain(reconciler, monkeypatch):
    cluster = _fake_cluster(monkeypatch)
    app = make_app(public=True, state=AppState.running)
    moved = reconciler.settings.model_copy(update={"apps_domain": "old.example.com"})
    cluster.create_namespaced_ingress(
        reconciler.settings.apps_namespace, resources.ingress(app, moved)
    )

    reconciler._ensure_ingress(app)

    rule = _stored_ingress(cluster, reconciler, app)["spec"]["rules"][0]
    assert rule["host"] == f"{app.slug}.{reconciler.settings.apps_domain}"


def test_ensure_ingress_follows_a_changed_path_prefix(reconciler, monkeypatch):
    # path routing: the host stays, only the path changes
    cluster = _fake_cluster(monkeypatch)
    reconciler.settings = reconciler.settings.model_copy(update={"routing_mode": "path"})
    app = make_app(public=True, state=AppState.running)
    moved = reconciler.settings.model_copy(update={"apps_path_prefix": "/old"})
    cluster.create_namespaced_ingress(
        reconciler.settings.apps_namespace, resources.ingress(app, moved)
    )

    reconciler._ensure_ingress(app)

    stored = _stored_ingress(cluster, reconciler, app)["spec"]["rules"][0]
    desired = resources.ingress(app, reconciler.settings)["spec"]["rules"][0]
    assert stored == desired
    assert (
        desired["http"]["paths"][0]["path"]
        != resources.ingress(app, moved)["spec"]["rules"][0]["http"]["paths"][0]["path"]
    )


def test_maybe_hibernate_scales_to_zero_after_timeout(reconciler, monkeypatch):
    from orbital import db as db_mod

    apps_v1, _, networking = _mock_k8s(monkeypatch)
    app = make_app(state=AppState.running)
    app.last_active_at = datetime.now(UTC) - timedelta(hours=13)
    with db_mod.session_scope() as session:
        reconciler._maybe_hibernate(session, app)
    assert app.state == AppState.sleeping
    call = apps_v1.patch_namespaced_deployment.call_args
    assert call.args[2]["spec"]["replicas"] == 0
    networking.create_namespaced_ingress.assert_called_once()


def test_maybe_hibernate_skips_when_not_idle(reconciler, monkeypatch):
    from orbital import db as db_mod

    apps_v1, _, _networking = _mock_k8s(monkeypatch)
    app = make_app(state=AppState.running)
    app.last_active_at = datetime.now(UTC)
    with db_mod.session_scope() as session:
        reconciler._maybe_hibernate(session, app)
    assert app.state == AppState.running
    apps_v1.patch_namespaced_deployment.assert_not_called()


def test_maybe_hibernate_respects_disabled_flag(reconciler, monkeypatch):
    from orbital import db as db_mod

    apps_v1, _, _n = _mock_k8s(monkeypatch)
    app = make_app(state=AppState.running, hibernate_enabled=False)
    app.last_active_at = datetime.now(UTC) - timedelta(hours=13)
    with db_mod.session_scope() as session:
        reconciler._maybe_hibernate(session, app)
    assert app.state == AppState.running
    apps_v1.patch_namespaced_deployment.assert_not_called()


def test_maybe_hibernate_respects_per_app_override(reconciler, monkeypatch):
    from orbital import db as db_mod

    apps_v1, _, _n = _mock_k8s(monkeypatch)
    app = make_app(state=AppState.running, hibernate_after_seconds=3600)
    app.last_active_at = datetime.now(UTC) - timedelta(minutes=90)
    with db_mod.session_scope() as session:
        reconciler._maybe_hibernate(session, app)
    assert app.state == AppState.sleeping


def test_maybe_hibernate_clamps_per_app_override_to_platform_maximum(monkeypatch):
    """A per-app timeout beyond the platform maximum (e.g. set before the
    maximum existed, or written directly to the DB) must not let an app
    stay awake past it."""
    monkeypatch.setenv("ORBITAL_DATABASE_URL", "sqlite://")
    monkeypatch.setenv("ORBITAL_HIBERNATION_TIMEOUT_SECONDS", "1800")
    monkeypatch.setenv("ORBITAL_HIBERNATION_MAX_TIMEOUT_SECONDS", "3600")
    get_settings.cache_clear()
    from orbital.k8s.reconciler import Reconciler

    _mock_k8s(monkeypatch)
    reconciler = Reconciler()
    # per-app override (24h) far exceeds the 1h platform maximum
    app = make_app(state=AppState.running, hibernate_after_seconds=24 * 3600)
    app.last_active_at = datetime.now(UTC) - timedelta(hours=2)
    from orbital import db as db_mod

    with db_mod.session_scope() as session:
        reconciler._maybe_hibernate(session, app)
    assert app.state == AppState.sleeping
    get_settings.cache_clear()


def test_maybe_hibernate_survives_naive_last_active_at_after_db_roundtrip(tmp_path, monkeypatch):
    """Regression: sqlite drops the UTC offset on a DateTime(timezone=True)
    round-trip, so an app fetched fresh from the DB (as the reconciler does
    every tick, not the in-memory objects the other tests above use) used to
    have a naive last_active_at. _maybe_hibernate must not crash comparing
    it against an aware `datetime.now(UTC)`. The UTCDateTime column type now
    restores the offset on load, so the value comes back aware.
    """
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    get_settings.cache_clear()
    _mock_k8s(monkeypatch)

    from orbital import db as db_mod
    from orbital.k8s.reconciler import Reconciler

    db_mod.init_engine(f"sqlite:///{tmp_path}/test.db")
    reconciler = Reconciler()

    with db_mod.session_scope() as session:
        app = make_app(state=AppState.running)
        app.last_active_at = datetime.now(UTC) - timedelta(hours=13)
        session.add(app)

    with db_mod.session_scope() as session:
        reloaded = session.get(App, "abc123def456")
        assert reloaded.last_active_at.tzinfo is UTC  # UTCDateTime restored the offset

        reconciler._maybe_hibernate(session, reloaded)  # must not raise
        assert reloaded.state == AppState.sleeping

    get_settings.cache_clear()


def test_maybe_wake_scales_to_one_on_request(reconciler, monkeypatch):
    from orbital import db as db_mod

    apps_v1, _, _n = _mock_k8s(monkeypatch)
    app = make_app(state=AppState.sleeping)
    app.wake_requested_at = datetime.now(UTC)
    with db_mod.session_scope() as session:
        reconciler._maybe_wake(session, app)
    assert app.state == AppState.deploying
    assert app.wake_requested_at is None
    call = apps_v1.patch_namespaced_deployment.call_args
    assert call.args[2]["spec"]["replicas"] == 1


def test_maybe_wake_noop_without_request(reconciler, monkeypatch):
    from orbital import db as db_mod

    apps_v1, _, _n = _mock_k8s(monkeypatch)
    app = make_app(state=AppState.sleeping)
    with db_mod.session_scope() as session:
        reconciler._maybe_wake(session, app)
    assert app.state == AppState.sleeping
    apps_v1.patch_namespaced_deployment.assert_not_called()


# -- API: hibernation fields, wake endpoint, activity beacon ---------------


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_APPS_DOMAIN", "apps.local")  # .env may set something else
    get_settings.cache_clear()
    from orbital import db
    from orbital.main import app

    db.init_engine(f"sqlite:///{tmp_path}/test.db")
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def make_client_app(client, slug="demo", **extra):
    return client.post(
        "/api/v1/apps",
        json={"slug": slug, "repo_url": "https://github.com/x/y", "branch": "main", **extra},
    )


def test_create_app_hibernation_defaults(client):
    body = make_client_app(client).json()
    assert body["hibernate_enabled"] is True
    assert body["hibernate_after_seconds"] is None
    assert "last_active_at" in body


def test_create_app_can_disable_hibernation(client):
    body = make_client_app(client, hibernate_enabled=False).json()
    assert body["hibernate_enabled"] is False


def test_patch_hibernation_settings(client):
    app_id = make_client_app(client).json()["id"]
    r = client.patch(
        f"/api/v1/apps/{app_id}",
        json={"hibernate_enabled": False, "hibernate_after_seconds": 3600},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["hibernate_enabled"] is False
    assert body["hibernate_after_seconds"] == 3600


def test_patch_hibernate_after_seconds_must_be_positive(client):
    app_id = make_client_app(client).json()["id"]
    r = client.patch(f"/api/v1/apps/{app_id}", json={"hibernate_after_seconds": 0})
    assert r.status_code == 422


def test_patch_hibernate_after_seconds_rejects_above_platform_maximum(client):
    app_id = make_client_app(client).json()["id"]
    over_max = get_settings().hibernation_max_timeout_seconds + 1
    r = client.patch(f"/api/v1/apps/{app_id}", json={"hibernate_after_seconds": over_max})
    assert r.status_code == 422
    assert "platform maximum" in r.text


def test_create_app_rejects_hibernate_after_seconds_above_platform_maximum(client):
    over_max = get_settings().hibernation_max_timeout_seconds + 1
    r = make_client_app(client, hibernate_after_seconds=over_max)
    assert r.status_code == 422
    assert "platform maximum" in r.text


def test_me_reports_hibernation_defaults_and_maximum(client):
    body = client.get("/api/v1/me").json()
    s = get_settings()
    assert body["hibernation_timeout_seconds"] == s.hibernation_timeout_seconds
    assert body["hibernation_max_timeout_seconds"] == s.hibernation_max_timeout_seconds


def test_wake_requires_sleeping_state(client):
    app_id = make_client_app(client).json()["id"]
    r = client.post(f"/api/v1/apps/{app_id}/wake")
    assert r.status_code == 409


def test_activity_ping_touches_last_active_at(client):
    app_id = make_client_app(client).json()["id"]
    before = client.get(f"/api/v1/apps/{app_id}").json()["last_active_at"]
    time.sleep(0.01)
    assert client.get(f"/activity/{app_id}").status_code == 200
    after = client.get(f"/api/v1/apps/{app_id}").json()["last_active_at"]
    assert after > before


def test_activity_ping_unknown_app_still_200(client):
    assert client.get("/activity/nope").status_code == 200


def test_mirrored_post_touches_last_active_at(client):
    """A mirrored form or upload: the ingress sends the method and headers,
    not the body (mirror-request-body: off)."""
    app_id = make_client_app(client).json()["id"]
    before = client.get(f"/api/v1/apps/{app_id}").json()["last_active_at"]
    time.sleep(0.01)
    assert client.post(f"/activity/{app_id}?ip=203.0.113.7", data={"a": "1"}).status_code == 200
    assert client.get(f"/api/v1/apps/{app_id}").json()["last_active_at"] > before


# -- wake interstitial middleware (Host-header based) -----------------------


def _sleep_app(client, slug="sleepy"):
    app_id = make_client_app(client, slug=slug).json()["id"]
    from sqlalchemy import select

    from orbital import db as db_mod

    with db_mod.session_scope() as session:
        app = session.scalar(select(App).where(App.id == app_id))
        app.state = AppState.sleeping
    return app_id


def test_sleeping_app_host_shows_interstitial(client):
    app_id = _sleep_app(client)
    r = client.get("/", headers={"Host": "sleepy.apps.local"})
    assert r.status_code == 200
    assert "Waking up" in r.text
    assert client.get(f"/api/v1/apps/{app_id}").json()["state"] == "sleeping"
    # a wake request was recorded
    from sqlalchemy import select

    from orbital import db as db_mod

    with db_mod.session_scope() as session:
        app = session.scalar(select(App).where(App.id == app_id))
        assert app.wake_requested_at is not None


def test_interstitial_marks_itself_pending_for_the_poll_script(client):
    # the JS retry loop (see api/wake.py module docstring) tells "still
    # sleeping" apart from "app is ready" / "transient gateway error" via
    # this header - both of the latter can otherwise be 200s too.
    from orbital.api.wake import WAKE_PENDING_HEADER

    _sleep_app(client)
    r = client.get("/", headers={"Host": "sleepy.apps.local"})
    assert r.headers[WAKE_PENDING_HEADER] == "pending"
    assert 'res.headers.get("X-Orbital-Wake")' in r.text
    # a no-JS fallback still exists, just deferred so it can't race the poll
    # loop into reloading straight into a gateway-error window
    assert "<noscript>" in r.text


def test_unrelated_host_is_not_intercepted(client):
    r = client.get("/healthz", headers={"Host": "streamlit.local"})
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_unknown_slug_subdomain_falls_through(client):
    r = client.get("/", headers={"Host": "nosuchapp.apps.local"})
    # falls through to the normal "/" route (the dev dashboard), not the
    # wake interstitial
    assert "Waking up" not in r.text
