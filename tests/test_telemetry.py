"""orbital.telemetry: the control plane's Prometheus metrics (issue #350) -
what /metrics reads from the database, what the reconciler and the API
record, and the registry gateway's verdict counter."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from orbital import registry_auth as ra
from orbital import telemetry
from orbital.config import get_settings
from orbital.models import (
    App,
    AppState,
    AppType,
    Build,
    BuildPhase,
    PendingAction,
    ScanResult,
    ScanStatus,
)


def sample(name: str, **labels) -> float:
    return telemetry.REGISTRY.get_sample_value(name, labels) or 0.0


def _app(slug: str, state: AppState, app_type=AppType.streamlit, **extra) -> App:
    return App(slug=slug, repo_url="https://x/y", branch="main", app_type=app_type, state=state,
               pending_action=PendingAction.none, owner_groups=[], allowed_groups=[],
               **extra)  # fmt: skip


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    get_settings.cache_clear()
    from orbital import db as db_mod

    db_mod.init_engine(f"sqlite:///{tmp_path}/test.db")
    yield db_mod
    get_settings.cache_clear()


@pytest.fixture
def api(db):
    from orbital.main import app

    with TestClient(app) as c:
        yield c


def scrape(api) -> dict[str, list]:
    r = api.get("/metrics")
    assert r.status_code == 200
    return {f.name: f.samples for f in text_string_to_metric_families(r.text)}


# -- the platform's state, read from the database at each scrape ----------------------


def test_metrics_report_apps_by_state_and_their_latest_scan(api, db):
    with db.session_scope(write=True) as s:
        s.add_all([
            _app("sales", AppState.running),
            _app("docs", AppState.sleeping, AppType.static),
            churn := _app("churn", AppState.deploy_failed),
        ])  # fmt: skip
        s.flush()
        old = datetime.now(UTC) - timedelta(days=1)
        s.add_all([
            ScanResult(app_id=churn.id, image="i", status=ScanStatus.succeeded,
                       critical_count=9, created_at=old),
            ScanResult(app_id=churn.id, image="i", status=ScanStatus.succeeded,
                       critical_count=2, high_count=5),
            ScanResult(app_id=churn.id, image="i", status=ScanStatus.failed),
            Build(app_id=churn.id, phase=BuildPhase.running),
        ])  # fmt: skip
    m = scrape(api)

    apps = {(x.labels["state"], x.labels["app_type"]): x.value for x in m["orbital_apps"]}
    assert apps[("running", "streamlit")] == 1
    assert apps[("sleeping", "static")] == 1
    assert apps[("deploy_failed", "streamlit")] == 1
    assert apps[("building", "static")] == 0  # every combination, zeros included
    states = {x.labels["app"]: x.labels["state"] for x in m["orbital_app_state"]}
    assert states == {"sales": "running", "docs": "sleeping", "churn": "deploy_failed"}
    # the latest successful scan, not the older one nor the failed one
    vulns = {
        x.labels["severity"]: x.value
        for x in m["orbital_app_vulnerabilities"]
        if x.labels["app"] == "churn"
    }
    assert vulns == {"critical": 2, "high": 5, "medium": 0, "low": 0, "unknown": 0}
    assert m["orbital_builds_in_progress"][0].value == 1
    assert m["orbital_info"][0].labels["version"]
    # the process's own and the NetworkPolicy check's metrics are still there
    assert "process_resident_memory_bytes" in m
    assert "orbital_network_policy_status" in m


# -- the API's requests --------------------------------------------------------------


def test_requests_are_counted_by_route_template(api):
    before = sample("orbital_http_requests_total", method="GET", route="/healthz", status="200")
    api.get("/healthz")
    assert (
        sample("orbital_http_requests_total", method="GET", route="/healthz", status="200")
        == before + 1
    )
    # the template, not the app id in the path: one series for every app
    route = "/api/v1/apps/{app_id}"
    before = sum(
        sample("orbital_http_requests_total", method="GET", route=route, status=str(code))
        for code in (401, 404)
    )
    api.get("/api/v1/apps/0123456789ab")
    after = sum(
        sample("orbital_http_requests_total", method="GET", route=route, status=str(code))
        for code in (401, 404)
    )
    assert after == before + 1
    assert sample("orbital_http_request_duration_seconds_count", method="GET", route=route) > 0


# -- what the reconciler records -----------------------------------------------------


@pytest.fixture
def reconciler(db, monkeypatch):
    from orbital.k8s import reconciler as rec

    r = rec.Reconciler()
    monkeypatch.setattr(r, "_deploy", MagicMock())
    monkeypatch.setattr(r, "_scale", MagicMock())
    monkeypatch.setattr(rec.digests, "build_digest", lambda *a: "sha256:" + "0" * 64)
    monkeypatch.setattr(rec, "_fetch_report", lambda *a: None)  # the build pod's report (#399)
    deployment = SimpleNamespace(status=SimpleNamespace(ready_replicas=1, updated_replicas=1))
    apps_api = MagicMock()
    apps_api.read_namespaced_deployment.return_value = deployment
    monkeypatch.setattr(rec.client, "apps_v1", lambda: apps_api)
    return r


def test_a_build_then_its_rollout_are_measured(reconciler, db):
    builds = sample("orbital_build_duration_seconds_count", app_type="static", outcome="succeeded")
    rollouts = sample("orbital_rollout_duration_seconds_count", kind="deploy", outcome="running")
    with db.session_scope(write=True) as s:
        app = _app("site", AppState.building, AppType.static)
        s.add(app)
        s.flush()
        build = Build(app_id=app.id, image="r/apps/x:b1",
                      created_at=datetime.now(UTC) - timedelta(seconds=90))  # fmt: skip
        s.add(build)
        reconciler._succeed_build(build, app)
        assert app.state == AppState.deploying
        reconciler._check_rollout(s, app)
        assert app.state == AppState.running
    assert (
        sample("orbital_build_duration_seconds_count", app_type="static", outcome="succeeded")
        == builds + 1
    )
    assert (
        sample("orbital_build_duration_seconds_sum", app_type="static", outcome="succeeded") >= 90
    )
    assert (
        sample("orbital_rollout_duration_seconds_count", kind="deploy", outcome="running")
        == rollouts + 1
    )


def test_a_failed_build_is_measured(reconciler, db):
    before = sample("orbital_build_duration_seconds_count", app_type="streamlit", outcome="failed")
    with db.session_scope(write=True) as s:
        app = _app("broken", AppState.building)
        s.add(app)
        s.flush()
        build = Build(app_id=app.id)
        s.add(build)
        s.flush()
        reconciler._fail_build(s, build, app, "pip install failed")
    assert (
        sample("orbital_build_duration_seconds_count", app_type="streamlit", outcome="failed")
        == before + 1
    )


def test_a_wake_is_measured_from_the_visitors_request(reconciler, db):
    count = sample("orbital_rollout_duration_seconds_count", kind="wake", outcome="running")
    total = sample("orbital_rollout_duration_seconds_sum", kind="wake", outcome="running")
    with db.session_scope(write=True) as s:
        app = _app("sleepy", AppState.sleeping,
                   wake_requested_at=datetime.now(UTC) - timedelta(seconds=12))  # fmt: skip
        s.add(app)
        s.flush()
        reconciler._maybe_wake(s, app)
        reconciler._check_rollout(s, app)
    assert (
        sample("orbital_rollout_duration_seconds_count", kind="wake", outcome="running")
        == count + 1
    )
    assert sample("orbital_rollout_duration_seconds_sum", kind="wake", outcome="running") >= (
        total + 12
    )


def test_a_rollout_that_fails_is_measured_as_failed(reconciler, db, monkeypatch):
    from orbital.k8s import reconciler as rec

    pending = SimpleNamespace(status=SimpleNamespace(ready_replicas=0, updated_replicas=1))
    rec.client.apps_v1().read_namespaced_deployment.return_value = pending
    waiting = SimpleNamespace(reason="CrashLoopBackOff", message="boom")
    pod = SimpleNamespace(status=SimpleNamespace(container_statuses=[
        SimpleNamespace(state=SimpleNamespace(waiting=waiting))]))  # fmt: skip
    core = MagicMock()
    core.list_namespaced_pod.return_value = SimpleNamespace(items=[pod])
    monkeypatch.setattr(rec.client, "core", lambda: core)
    before = sample("orbital_rollout_duration_seconds_count", kind="restart", outcome="failed")
    with db.session_scope(write=True) as s:
        app = _app("crashy", AppState.running, current_image="img")
        app.pending_action = PendingAction.reboot
        s.add(app)
        s.flush()
        for method in ("_restart", "_ensure_ingress", "_ensure_base_path", "_maybe_hibernate"):
            monkeypatch.setattr(reconciler, method, MagicMock())
        reconciler.step(s, app)  # reboot: deploying
        reconciler._check_rollout(s, app)
        assert app.state == AppState.deploy_failed
    assert (
        sample("orbital_rollout_duration_seconds_count", kind="restart", outcome="failed")
        == before + 1
    )


def test_failed_steps_and_passes_are_recorded(reconciler, db, monkeypatch):
    with db.session_scope(write=True) as s:
        s.add(_app("flaky", AppState.running))
    monkeypatch.setattr(reconciler, "step", MagicMock(side_effect=RuntimeError("api down")))
    monkeypatch.setattr(reconciler, "_sample_metrics", MagicMock())
    monkeypatch.setattr(reconciler, "_gc_orphaned_resources", MagicMock())
    monkeypatch.setattr(reconciler._netpol_probe, "tick", MagicMock())
    errors = sample("orbital_reconciler_step_errors_total", app="flaky")
    ticks = sample("orbital_reconciler_tick_duration_seconds_count")
    with telemetry.tick_timer():
        reconciler.tick()
    assert sample("orbital_reconciler_step_errors_total", app="flaky") == errors + 1
    assert sample("orbital_reconciler_tick_duration_seconds_count") == ticks + 1
    last = sample("orbital_reconciler_last_tick_timestamp_seconds")
    assert abs(last - datetime.now(UTC).timestamp()) < 60


def test_the_leader_gauge_follows_the_lock(reconciler, monkeypatch):
    held = iter([True, False])
    lock = MagicMock()
    lock.acquire.side_effect = lambda: next(held)
    monkeypatch.setattr("orbital.k8s.reconciler.LeaderLock", lambda engine: lock)
    seen = []
    monkeypatch.setattr(
        reconciler, "tick", lambda: seen.append(sample("orbital_reconciler_leader"))
    )

    def standby():
        seen.append(sample("orbital_reconciler_leader"))
        reconciler._stop.set()

    monkeypatch.setattr(reconciler, "sample_only", standby)
    monkeypatch.setattr(reconciler.settings, "reconcile_interval", 0)
    reconciler._run()
    assert seen == [1, 0]


# -- the registry gateway ------------------------------------------------------------

KEY, ADMIN_PW, A, B = "k" * 48, "pw", "aaaaaaaaaaaa", "bbbbbbbbbbbb"


def gateway(metric: str, **labels) -> float:
    return ra.METRICS.get_sample_value(metric, labels) or 0.0


def test_the_gateway_counts_its_verdicts():
    ra._Handler.key, ra._Handler.admin_password = KEY, ADMIN_PW
    server = ThreadingHTTPServer(("127.0.0.1", 0), ra._Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/authz"
    build = "Basic " + ra.basic_auth(*ra.build_credential(KEY, A, 10**9))
    name = "orbital_registry_requests_total"
    counts = {
        "allowed": gateway(name, verdict="allowed", principal="build", action="pull"),
        "forbidden": gateway(name, verdict="forbidden", principal="build", action="push"),
        "unauth": gateway(name, verdict="unauthenticated", principal="none", action="pull"),
    }
    try:

        def ask(method, uri, auth=None):
            headers = {"X-Original-Method": method, "X-Original-URI": uri}
            if auth:
                headers["Authorization"] = auth
            httpx.get(url, headers=headers)

        ask("GET", f"/v2/apps/{A}/manifests/b1", build)
        ask("POST", f"/v2/apps/{B}/blobs/uploads/", build)
        ask("GET", f"/v2/apps/{A}/manifests/b1")
    finally:
        server.shutdown()
    assert gateway(name, verdict="allowed", principal="build", action="pull") == (
        counts["allowed"] + 1
    )
    assert gateway(name, verdict="forbidden", principal="build", action="push") == (
        counts["forbidden"] + 1
    )
    assert gateway(name, verdict="unauthenticated", principal="none", action="pull") == (
        counts["unauth"] + 1
    )


def test_an_apps_address_never_serves_the_metrics(db, monkeypatch):
    """A sleeping app's ingress points at the control plane (the wake path);
    so does, for a moment, a deleted app's. Neither serves /metrics, which is
    for Prometheus inside the cluster."""
    monkeypatch.setenv("ORBITAL_APPS_DOMAIN", "apps.example.com")
    monkeypatch.setenv("ORBITAL_HIBERNATION_ENABLED", "true")
    get_settings.cache_clear()
    from orbital.main import app

    with TestClient(app) as api:
        assert api.get("/metrics", headers={"host": "gone.apps.example.com"}).status_code == 404
        assert api.get("/metrics", headers={"host": "10.244.0.12:8000"}).status_code == 200


@pytest.mark.parametrize(
    ("method", "action"),
    [("GET", "pull"), ("HEAD", "pull"), ("PUT", "push"), ("POST", "push"), ("PATCH", "push"),
     ("DELETE", "delete"), ("OPTIONS", "other")],
)  # fmt: skip
def test_the_gateway_names_each_requests_action(method, action):
    assert ra._action(method) == action
