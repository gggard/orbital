"""The NetworkPolicy self-check (orbital.k8s.netpol, issue #336): the probe
pod, how its outcome is read, its life cycle across reconciler ticks, and
how the status is reported (admin overview, /metrics, startup warning)."""

from __future__ import annotations

import logging

import pytest
from fake_k8s import FakeCluster
from fastapi.testclient import TestClient
from pod_security import RESTRICTED, pod_spec_of, violations

from orbital.config import Settings, get_settings, warn_if_network_policies_disabled
from orbital.k8s import netpol
from orbital.models import NetworkPolicyStatus

NS = "streamlit-apps"
KEY = ("pod", NS, netpol.PROBE_POD_NAME)


def _settings(**overrides) -> Settings:
    return Settings(**({"network_policy_enabled": True} | overrides))


# -- the probe pod ---------------------------------------------------------------------


def test_probe_pod_meets_restricted_and_carries_no_token():
    pod = netpol.probe_pod(_settings())
    assert violations(pod, RESTRICTED) == []
    spec = pod_spec_of(pod)
    assert spec["automountServiceAccountToken"] is False
    assert spec["enableServiceLinks"] is False
    assert spec["restartPolicy"] == "Never"
    assert spec["activeDeadlineSeconds"] == netpol.PROBE_DEADLINE_SECONDS
    (container,) = spec["containers"]
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert {"cpu", "memory"} <= set(container["resources"]["limits"])


def test_probe_pod_runs_in_the_apps_namespace_without_an_app_id():
    """So the apps namespace's default-deny policy applies to it like to any
    app, and the orphan sweep (app-id label) never touches it."""
    pod = netpol.probe_pod(_settings())
    assert pod["metadata"]["namespace"] == NS
    assert "app.orbital.io/app-id" not in pod["metadata"]["labels"]


def test_probe_targets_the_control_plane_service_from_settings():
    settings = _settings(
        control_plane_service_host="cp.platform.svc", control_plane_service_port=9000
    )
    command = pod_spec_of(netpol.probe_pod(settings))["containers"][0]["command"]
    assert command[-1] == "http://cp.platform.svc:9000/healthz"


def test_probe_image_defaults_to_the_git_image():
    image = lambda s: pod_spec_of(netpol.probe_pod(s))["containers"][0]["image"]  # noqa: E731
    assert image(_settings(git_image="alpine/git:2.47")) == "alpine/git:2.47"
    assert image(_settings(network_policy_probe_image="busybox:1.37")) == "busybox:1.37"


# -- reading the outcome ---------------------------------------------------------------


def _pod(phase: str | None, *, exit_code: int | None = None, message: str = "", reason=None):
    cluster = FakeCluster()
    body = netpol.probe_pod(_settings())
    cluster.create_namespaced_pod(NS, body)
    status: dict = {"phase": phase} if phase else {}
    if reason:
        status["reason"] = reason
    if exit_code is not None:
        status["containerStatuses"] = [{
            "name": "probe", "ready": False, "restartCount": 0, "image": "i", "imageID": "",
            "state": {"terminated": {"exitCode": exit_code, "message": message}},
        }]  # fmt: skip
    cluster.objects[KEY]["status"] = status
    return cluster.read_namespaced_pod(netpol.PROBE_POD_NAME, NS)


def test_reaching_the_control_plane_means_not_enforced():
    result = netpol.interpret(_pod("Failed", exit_code=netpol.EXIT_REACHABLE, message="reached x"))
    assert result.status == NetworkPolicyStatus.not_enforced
    assert result.isolated is False
    assert result.detail == "reached x"
    assert "Tenant isolation is not enforced" in result.message


def test_being_blocked_means_enforced():
    result = netpol.interpret(_pod("Succeeded", exit_code=netpol.EXIT_BLOCKED, message="timed out"))
    assert result.status == NetworkPolicyStatus.enforced
    assert result.isolated is True


def test_probe_script_retries_a_refused_connection():
    """Refused may only mean no ready endpoint yet (the control plane
    starting): seen as a false "enforced" in the cluster e2e."""
    assert "*refused*" in netpol.PROBE_SCRIPT
    retry_window = (netpol.REFUSED_ATTEMPTS - 1) * netpol.REFUSED_RETRY_SECONDS
    assert retry_window >= 60
    assert retry_window + netpol.REFUSED_ATTEMPTS * 10 < netpol.PROBE_DEADLINE_SECONDS


@pytest.mark.parametrize("code", [1, 126, 127, 137])
def test_any_other_exit_is_an_error_not_a_verdict(code):
    result = netpol.interpret(_pod("Failed", exit_code=code))
    assert result.status == NetworkPolicyStatus.error
    assert result.isolated is None
    assert str(code) in result.detail


def test_a_pod_that_never_ran_is_an_error():
    result = netpol.interpret(_pod("Failed", reason="DeadlineExceeded"))
    assert result.status == NetworkPolicyStatus.error
    assert "DeadlineExceeded" in result.detail


@pytest.mark.parametrize("phase", [None, "Pending", "Running"])
def test_a_running_probe_has_no_outcome_yet(phase):
    assert netpol.interpret(_pod(phase)) is None


# -- settings decide first -------------------------------------------------------------


def test_disabled_policies_are_reported_without_probing():
    assert netpol.configured_status(Settings()) == NetworkPolicyStatus.disabled
    assert netpol.CheckResult(NetworkPolicyStatus.disabled).isolated is False


def test_opt_out_wins():
    for enabled in (True, False):
        settings = Settings(network_policy_enabled=enabled, network_policy_check_enabled=False)
        assert netpol.configured_status(settings) == NetworkPolicyStatus.not_checked


def test_probe_decides_when_policies_are_on():
    assert netpol.configured_status(_settings()) is None


# -- the life cycle --------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _started_probe(settings, clock):
    """A probe whose startup delay is over."""
    probe = netpol.NetworkPolicyProbe(settings, clock)
    clock.now += netpol.STARTUP_DELAY_SECONDS
    return probe


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    get_settings.cache_clear()
    from orbital import db as db_mod

    db_mod.init_engine(f"sqlite:///{tmp_path}/test.db")
    yield db_mod
    get_settings.cache_clear()


@pytest.fixture
def cluster(monkeypatch):
    fake = FakeCluster()
    monkeypatch.setattr(netpol.client, "core", lambda: fake)
    return fake


def _stored(db_mod, settings):
    with db_mod.session_scope() as session:
        return netpol.current(session, settings)


def _finish(cluster, phase, code, message=""):
    cluster.objects[KEY]["status"] = {"phase": phase, "containerStatuses": [{
        "name": "probe", "ready": False, "restartCount": 0, "image": "i", "imageID": "",
        "state": {"terminated": {"exitCode": code, "message": message}},
    }]}  # fmt: skip


def test_probe_runs_at_startup_then_every_interval(db, cluster, caplog):
    settings = _settings(network_policy_check_interval_seconds=3600)
    clock = Clock()
    probe = netpol.NetworkPolicyProbe(settings, clock)
    assert _stored(db, settings).status == NetworkPolicyStatus.pending

    probe.tick()  # the control plane is still starting
    assert KEY not in cluster.objects
    clock.now += netpol.STARTUP_DELAY_SECONDS
    probe.tick()  # then the pod is created
    assert KEY in cluster.objects
    probe.tick()  # still running: nothing changes
    assert KEY in cluster.objects
    assert _stored(db, settings).status == NetworkPolicyStatus.pending

    _finish(cluster, "Failed", netpol.EXIT_REACHABLE, "reached http://cp/healthz")
    with caplog.at_level(logging.WARNING):
        probe.tick()
    assert KEY not in cluster.objects  # deleted afterwards
    stored = _stored(db, settings)
    assert stored.status == NetworkPolicyStatus.not_enforced
    assert stored.detail == "reached http://cp/healthz"
    assert stored.checked_at is not None
    warning = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warning and "Tenant isolation is not enforced" in warning[0].getMessage()

    clock.now += 3599
    probe.tick()
    assert KEY not in cluster.objects  # not due yet
    clock.now += 1
    probe.tick()
    assert KEY in cluster.objects
    _finish(cluster, "Succeeded", netpol.EXIT_BLOCKED)
    probe.tick()
    assert _stored(db, settings).status == NetworkPolicyStatus.enforced


def test_probe_gives_up_on_a_pod_that_never_finishes(db, cluster):
    settings = _settings()
    clock = Clock()
    probe = _started_probe(settings, clock)
    probe.tick()
    clock.now += netpol.PROBE_DEADLINE_SECONDS + 61
    probe.tick()
    assert KEY not in cluster.objects
    assert _stored(db, settings).status == NetworkPolicyStatus.error
    # retried sooner than a full interval
    clock.now += netpol.ERROR_RETRY_SECONDS
    probe.tick()
    assert KEY in cluster.objects


def test_a_leftover_probe_pod_is_replaced_not_trusted(db, cluster):
    settings = _settings()
    cluster.create_namespaced_pod(NS, netpol.probe_pod(settings))
    _finish(cluster, "Failed", netpol.EXIT_REACHABLE)
    probe = _started_probe(settings, Clock())
    probe.tick()  # 409: delete the old one
    assert KEY not in cluster.objects
    assert _stored(db, settings).status == NetworkPolicyStatus.pending
    probe.tick()  # and probe anew
    assert cluster.objects[KEY]["status"] == {}


def test_failing_to_create_the_pod_is_reported(db, cluster):
    settings = _settings()
    cluster.fail_next = 1
    _started_probe(settings, Clock()).tick()
    stored = _stored(db, settings)
    assert stored.status == NetworkPolicyStatus.error
    assert "could not create the probe pod" in stored.detail


@pytest.mark.parametrize(
    "overrides", [{"network_policy_enabled": False}, {"network_policy_check_enabled": False}]
)
def test_no_probe_when_disabled_or_opted_out(db, cluster, overrides):
    settings = _settings(**overrides)
    _started_probe(settings, Clock()).tick()
    assert cluster.objects == {}


def test_settings_override_a_stored_result(db, cluster):
    """A result stored while policies were on doesn't outlive turning them off."""
    netpol.record(netpol.CheckResult(NetworkPolicyStatus.enforced))
    assert _stored(db, _settings()).status == NetworkPolicyStatus.enforced
    assert _stored(db, Settings()).status == NetworkPolicyStatus.disabled


# -- reporting -------------------------------------------------------------------------


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_NETWORK_POLICY_ENABLED", "true")
    get_settings.cache_clear()
    from orbital import db as db_mod
    from orbital.main import app

    db_mod.init_engine(f"sqlite:///{tmp_path}/test.db")
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def test_admin_overview_reports_the_status(api):
    body = api.get("/api/v1/admin/overview").json()["network_policy"]
    assert body["status"] == "pending" and body["isolated"] is None

    netpol.record(netpol.CheckResult(NetworkPolicyStatus.not_enforced, "reached x"))
    body = api.get("/api/v1/admin/overview").json()["network_policy"]
    assert body["status"] == "not_enforced"
    assert body["isolated"] is False
    assert body["detail"] == "reached x"
    assert body["checked_at"]
    assert "Tenant isolation is not enforced" in body["message"]


def test_metrics_endpoint_reports_the_status(api):
    netpol.record(netpol.CheckResult(NetworkPolicyStatus.not_enforced))
    r = api.get("/metrics")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain; version=0.0.4")
    lines = r.text.splitlines()
    assert 'orbital_network_policy_status{status="not_enforced"} 1' in lines
    assert 'orbital_network_policy_status{status="enforced"} 0' in lines
    assert "orbital_tenant_isolation_enforced 0" in lines
    timestamp = "orbital_network_policy_last_check_timestamp_seconds "
    assert any(line.startswith(timestamp) for line in lines)


def test_metrics_leave_isolation_out_while_unknown(api):
    lines = api.get("/metrics").text.splitlines()
    assert 'orbital_network_policy_status{status="pending"} 1' in lines
    assert not any(line.startswith("orbital_tenant_isolation_enforced ") for line in lines)


def test_startup_warning_when_policies_are_disabled(caplog):
    with caplog.at_level(logging.WARNING):
        warn_if_network_policies_disabled(Settings())
    assert "tenant isolation is not enforced" in caplog.text

    for quiet in (_settings(), Settings(network_policy_check_enabled=False)):
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            warn_if_network_policies_disabled(quiet)
        assert caplog.text == ""
