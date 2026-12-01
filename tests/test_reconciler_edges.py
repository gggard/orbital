"""The reconciler's edge cases, one by one: Job outcomes told only by their
conditions, each failure's message, timeouts at their boundary, builds that
can't start, base images pinned by digest, old scans pruned, and the row
lock each step takes. Found by mutation testing (docs/DEVELOPMENT.md,
"Mutation testing"): test_reconciler_golden.py follows the usual path, where
a finished Job reports both its condition and its counts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fake_k8s import FakeCluster
from sqlalchemy import select

from orbital.config import get_settings
from orbital.gitutil import GitError

SCANS, BUILDS = "streamlit-scans", "streamlit-builds"
REPORT = '{"Results": []}'


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/edges.db")
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_TRIVY_IMAGE", "registry.internal:5000/aquasec/trivy:0.61.1")
    get_settings.cache_clear()
    from orbital import db
    from orbital.k8s import client
    from orbital.k8s import reconciler as rec

    cluster = FakeCluster()
    for name in ("core", "apps_v1", "batch", "networking"):
        monkeypatch.setattr(client, name, lambda: cluster)
    monkeypatch.setattr(rec, "resolve_branch_head", lambda url, branch: "a" * 40)
    monkeypatch.setattr(rec, "build_log_tail", lambda *a, **k: "")
    db.init_engine(f"sqlite:///{tmp_path}/edges.db")
    yield db, cluster, rec, rec.Reconciler()
    get_settings.cache_clear()


def _app(db, **fields):
    from orbital.models import App, AppState, PendingAction

    values = {
        "slug": "sales",
        "state": AppState.running,
        "pending_action": PendingAction.none,
        "current_image": "registry/apps/x@sha256:00",
        "main_file": "app.py",
        "python_version": "3.12",
        "current_build_id": "b00000000001",
        **fields,
    }
    with db.session_scope(write=True) as s:
        app = App(repo_url="https://h/r", branch="main", owner_groups=[], allowed_groups=[],
                  **values)  # fmt: skip
        s.add(app)
        s.flush()
        return app.id


def _step(db, reconciler, app_id, method: str, *args):
    from orbital.models import App

    with db.session_scope(write=True) as s:
        app = s.get(App, app_id)
        getattr(reconciler, method)(s, app, *args)


def _scan(db, app_id):
    from orbital.models import App, ScanResult

    with db.session_scope() as s:
        scan = s.get(ScanResult, s.get(App, app_id).last_scan_id)
        s.expunge(scan)
        return scan


def _job_status(cluster, namespace, prefix, status):
    name = next(n for n, _ in cluster.jobs(namespace) if n.startswith(prefix))
    cluster.objects[("job", namespace, name)]["status"] = status


# -- scans --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "outcome", "error"),
    [
        ({"conditions": [{"type": "Complete", "status": "True"}]}, "succeeded", None),
        ({"conditions": [{"type": "Complete", "status": "False"}]}, "running", None),
        ({"conditions": [{"type": "Failed", "status": "True", "message": "OOMKilled"}]},
         "failed", "OOMKilled"),
        ({"conditions": [{"type": "Failed", "status": "True"}]}, "failed", "scan failed"),
        ({"conditions": [{"type": "Failed", "status": "False"}]}, "running", None),
        ({"succeeded": 1}, "succeeded", None),
        ({"failed": 1}, "failed", "scan job failed"),
    ],
)  # fmt: skip
def test_a_scan_jobs_outcome(env, monkeypatch, status, outcome, error):
    db, cluster, rec, reconciler = env
    monkeypatch.setattr(rec, "scan_log", lambda scan_id, settings: REPORT)
    app_id = _app(db)
    _step(db, reconciler, app_id, "_maybe_scan")
    _job_status(cluster, SCANS, "scan-", status)
    _step(db, reconciler, app_id, "_maybe_scan")
    scan = _scan(db, app_id)
    assert (scan.status.value, scan.error) == (outcome, error)
    assert (scan.finished_at is not None) == (outcome != "running")


def test_a_finished_scan_reads_its_own_report_and_trivy_version(env, monkeypatch):
    db, cluster, rec, reconciler = env
    reports = {}
    monkeypatch.setattr(rec, "scan_log", lambda scan_id, settings: reports.get(scan_id, ""))
    app_id = _app(db)
    _step(db, reconciler, app_id, "_maybe_scan")
    reports[_scan(db, app_id).id] = (
        '{"Results": [{"Target": "x", "Vulnerabilities": [{"VulnerabilityID": "CVE-1",'
        ' "PkgName": "p", "InstalledVersion": "1", "Severity": "CRITICAL"}]}]}'
    )
    _job_status(cluster, SCANS, "scan-", {"succeeded": 1})
    _step(db, reconciler, app_id, "_maybe_scan")
    scan = _scan(db, app_id)
    # the tag, even with a registry port in the image name
    assert (scan.critical_count, scan.trivy_version) == (1, "0.61.1")


def test_a_scan_whose_job_is_gone_fails(env, monkeypatch):
    db, cluster, rec, reconciler = env
    app_id = _app(db)
    _step(db, reconciler, app_id, "_maybe_scan")
    name = next(n for n, _ in cluster.jobs(SCANS))
    del cluster.objects[("job", SCANS, name)]
    _step(db, reconciler, app_id, "_maybe_scan")
    scan = _scan(db, app_id)
    assert (scan.status.value, scan.error) == ("failed", "scan job not found (expired or deleted)")


@pytest.mark.parametrize(("past_deadline", "outcome"), [(0, "running"), (1, "failed")])
def test_a_silent_scan_times_out_after_its_timeout_and_grace(env, monkeypatch, past_deadline,
                                                              outcome):  # fmt: skip
    from orbital.models import ScanResult

    db, cluster, rec, reconciler = env
    app_id = _app(db)
    _step(db, reconciler, app_id, "_maybe_scan")
    scan_id = _scan(db, app_id).id
    started = datetime(2026, 12, 1, tzinfo=UTC)
    with db.session_scope(write=True) as s:
        s.get(ScanResult, scan_id).created_at = started
    deadline = get_settings().scan_timeout_seconds + rec._SCAN_TIMEOUT_GRACE_SECONDS
    now = started + timedelta(seconds=deadline + past_deadline)

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(rec, "datetime", _Clock)
    _step(db, reconciler, app_id, "_maybe_scan")
    scan = _scan(db, app_id)
    assert scan.status.value == outcome
    if outcome == "failed":
        assert scan.error == (
            f"scan timed out after {deadline + 1}s with no terminal status from the scan job"
        )


def test_scans_are_due_after_their_interval_or_a_new_image(env):
    from orbital.models import App, ScanResult, ScanStatus

    db, cluster, rec, reconciler = env
    app_id = _app(db)
    interval = get_settings().scan_interval_seconds
    with db.session_scope(write=True) as s:
        recent = datetime.now(UTC) - timedelta(seconds=interval - 60)
        old = ScanResult(app_id=app_id, image="registry/apps/x@sha256:00",
                         status=ScanStatus.succeeded, finished_at=recent)  # fmt: skip
        s.add(old)
        s.flush()
        s.get(App, app_id).last_scan_id = old.id
        old_id = old.id
    _step(db, reconciler, app_id, "_maybe_scan")
    assert _scan(db, app_id).id == old_id  # not due yet
    with db.session_scope(write=True) as s:
        s.get(ScanResult, old_id).finished_at = datetime.now(UTC) - timedelta(seconds=interval)
    _step(db, reconciler, app_id, "_maybe_scan")
    assert _scan(db, app_id).id != old_id  # due: a new scan


def test_old_finished_scans_are_pruned_per_app(env, monkeypatch):
    from orbital.models import ScanResult, ScanStatus

    db, cluster, rec, reconciler = env
    monkeypatch.setattr(reconciler.settings, "scan_retention_per_app", 2)
    app_id, other_id = _app(db), _app(db, slug="other")
    base = datetime(2026, 1, 1, tzinfo=UTC)
    with db.session_scope(write=True) as s:
        for i in range(4):
            s.add(ScanResult(id=f"done{i}", app_id=app_id, image="i", status=ScanStatus.succeeded,
                             created_at=base + timedelta(days=i)))  # fmt: skip
        s.add(ScanResult(id="busy", app_id=app_id, image="i", status=ScanStatus.running,
                         created_at=base))  # fmt: skip
        s.add(ScanResult(id="theirs", app_id=other_id, image="i", status=ScanStatus.failed,
                         created_at=base))  # fmt: skip
    with db.session_scope(write=True) as s:
        reconciler._prune_old_scans(s, app_id)
    with db.session_scope() as s:
        left = set(s.scalars(select(ScanResult.id)).all())
    assert left == {"done2", "done3", "busy", "theirs"}


# -- builds -------------------------------------------------------------------------


def _events(db) -> list[tuple[str, str, str]]:
    from orbital.models import Event

    with db.session_scope() as s:
        return [(e.text, e.level, e.actor) for e in s.scalars(select(Event)).all()]


def test_a_build_that_cant_resolve_its_commit_fails_and_says_why(env, monkeypatch):
    from orbital.models import App

    db, cluster, rec, reconciler = env

    def unreachable(url, branch):
        assert (url, branch) == ("https://h/r", "main")
        raise GitError("could not read from remote repository")

    monkeypatch.setattr(rec, "resolve_branch_head", unreachable)
    app_id = _app(db, requested_by="dana@example.com")
    _step(db, reconciler, app_id, "_start_build")
    with db.session_scope() as s:
        app = s.get(App, app_id)
        assert (app.state.value, app.pending_action.value, app.error, app.requested_by) == (
            "build_failed", "none", "could not read from remote repository", None)  # fmt: skip
    assert _events(db) == [("build failed", "error", "dana@example.com")]
    assert cluster.jobs(BUILDS) == []


def test_a_build_without_its_base_image_fails_and_says_why(env, monkeypatch):
    from orbital.k8s import digests
    from orbital.models import App

    db, cluster, rec, reconciler = env

    def not_ready(kind, configured, settings):
        raise digests.BaseImageNotReady("base image python-3.12 is still building")

    monkeypatch.setattr(rec.digests, "base_image", not_ready)
    app_id = _app(db)
    _step(db, reconciler, app_id, "_start_build")
    with db.session_scope() as s:
        app = s.get(App, app_id)
        assert (app.state.value, app.error) == (
            "build_failed",
            "base image python-3.12 is still building",
        )
    assert _events(db) == [("build failed", "error", "reconciler")]


@pytest.mark.parametrize(
    ("fields", "kind"),
    [({"python_version": "3.12"}, "python-3.12"),
     ({"app_type": "static", "python_version": None, "main_file": None}, "static")],
)  # fmt: skip
def test_builds_use_the_pinned_base_image_for_their_kind(env, monkeypatch, fields, kind):
    from orbital.models import AppType

    db, cluster, rec, reconciler = env
    seen = {}

    def pinned(asked_kind, configured, settings):
        seen["kind"], seen["configured"] = asked_kind, configured
        return f"base@sha256:{asked_kind}"

    monkeypatch.setattr(rec.digests, "base_image", pinned)
    if "app_type" in fields:
        fields = {**fields, "app_type": AppType.static}
    app_id = _app(db, **fields)
    _step(db, reconciler, app_id, "_start_build")
    assert seen["kind"] == kind and seen["configured"]
    ((name, job),) = cluster.jobs(BUILDS)
    pod = job["spec"]["template"]["spec"]
    containers = pod.get("initContainers", []) + pod["containers"]
    env_vars = {e["name"]: e.get("value") for c in containers for e in c.get("env", [])}
    assert env_vars["BASE_IMAGE"] == f"base@sha256:{kind}"


def test_a_build_job_that_reports_failure_only_by_its_condition(env):
    from orbital.models import App

    db, cluster, rec, reconciler = env
    app_id = _app(db, requested_by="dana@example.com")
    _step(db, reconciler, app_id, "_start_build")
    _job_status(cluster, BUILDS, "build-", {"conditions": [
        {"type": "Failed", "status": "True", "message": "DeadlineExceeded"}]})  # fmt: skip
    _step(db, reconciler, app_id, "_check_build")
    with db.session_scope() as s:
        app = s.get(App, app_id)
        assert (app.state.value, app.error) == ("build_failed", "DeadlineExceeded")
    assert _events(db)[-1] == ("build failed", "error", "dana@example.com")


# -- each app's step runs under its row lock ------------------------------------------


def test_each_step_locks_its_app_row(env, monkeypatch):
    """The API's changes to an app wait for the reconciler's step on it
    (tests/test_concurrency.py races them; this checks the lock is asked for)."""
    db, cluster, rec, reconciler = env
    _app(db)
    real_scope, asked = rec.session_scope, []

    class _Spy:
        def __init__(self, session):
            self._session = session

        def get(self, model, ident, with_for_update=None):
            asked.append(("get", with_for_update))
            return self._session.get(model, ident, with_for_update=with_for_update)

        def __getattr__(self, name):
            return getattr(self._session, name)

    from contextlib import contextmanager

    @contextmanager
    def scope(write=False):
        asked.append(("session", write))
        with real_scope(write=write) as session:
            yield _Spy(session) if write else session

    monkeypatch.setattr(rec, "session_scope", scope)
    monkeypatch.setattr(reconciler, "step", lambda session, app: None)
    monkeypatch.setattr(reconciler, "_sample_metrics", lambda apps: None)
    monkeypatch.setattr(reconciler, "_gc_orphaned_resources", lambda apps: None)
    monkeypatch.setattr(reconciler._netpol_probe, "tick", lambda: None)
    reconciler.tick()
    assert asked == [("session", False), ("session", True), ("get", True)]


# -- starting and stopping ----------------------------------------------------------


def test_start_sets_up_then_runs_in_a_daemon_thread(env, monkeypatch):
    db, cluster, rec, reconciler = env
    started = {}

    class _Thread:
        def __init__(self, target, daemon, name):
            started.update(target=target, daemon=daemon, name=name)

        def start(self):
            started["running"] = True

        def join(self, timeout):
            started["joined"] = timeout

    monkeypatch.setattr(rec.threading, "Thread", _Thread)
    monkeypatch.setattr(reconciler, "ensure_setup", lambda: started.setdefault("set up", True))
    reconciler.start()
    assert started == {"set up": True, "target": reconciler._run, "daemon": True,
                       "name": "reconciler", "running": True}  # fmt: skip

    released = []
    reconciler._leader = type("Lock", (), {"release": lambda self: released.append(True)})()
    reconciler.stop()
    assert reconciler._stop.is_set() and started["joined"] == 10 and released == [True]


def test_the_reconciler_is_one_per_process(env, monkeypatch):
    db, cluster, rec, reconciler = env
    calls = []
    monkeypatch.setattr(rec.Reconciler, "start", lambda self: calls.append("start"))
    monkeypatch.setattr(rec.Reconciler, "stop", lambda self: calls.append("stop"))
    monkeypatch.setattr(rec, "_reconciler", None)
    first = rec.start_reconciler()
    assert isinstance(first, rec.Reconciler) and rec.start_reconciler() is first
    rec.stop_reconciler()
    rec.stop_reconciler()  # already stopped: nothing to do
    assert calls == ["start", "stop"] and rec._reconciler is None


def test_a_standby_replica_samples_every_app(env, monkeypatch):
    db, cluster, rec, reconciler = env
    _app(db), _app(db, slug="other")
    seen = []
    monkeypatch.setattr(
        reconciler, "_sample_metrics", lambda apps: seen.extend(a.slug for a in apps)
    )
    reconciler.sample_only()
    assert sorted(seen) == ["other", "sales"]
    assert reconciler._netpol_probe.settings is reconciler.settings


# -- times are UTC whatever the server's timezone --------------------------------------


@pytest.fixture
def tokyo(monkeypatch):
    import time

    monkeypatch.setenv("TZ", "Asia/Tokyo")  # local time is UTC+9 here
    time.tzset()
    yield
    monkeypatch.delenv("TZ")
    time.tzset()


def test_failures_are_timed_in_utc(env, tokyo):
    from orbital.models import App, Build, ScanResult

    db, cluster, rec, reconciler = env
    app_id = _app(db)
    with db.session_scope(write=True) as s:
        app = s.get(App, app_id)
        build = Build(app_id=app_id)
        scan = ScanResult(app_id=app_id, image="i")
        s.add_all([build, scan])
        s.flush()
        reconciler._fail_build(s, build, app, "boom")
        reconciler._fail_scan(scan, "boom")
        build_id, scan_id = build.id, scan.id
    with db.session_scope() as s:
        for finished in (
            s.get(Build, build_id).finished_at,
            s.get(ScanResult, scan_id).finished_at,
        ):
            assert abs(finished - datetime.now(UTC)) < timedelta(minutes=1)
        assert s.get(Build, build_id).error == "boom"


def test_restarts_are_stamped_and_rollouts_timed_in_utc(env, tokyo):
    from orbital.models import App

    db, cluster, rec, reconciler = env
    stamp = datetime.fromisoformat(rec._now_iso())
    assert abs(stamp - datetime.now(UTC)) < timedelta(minutes=1)  # aware, and right
    app_id = _app(db)
    with db.session_scope() as s:
        app = s.get(App, app_id)
        reconciler._rollout_started(app, "restart")
        kind, started = reconciler._rollouts[app_id]
    assert kind == "restart" and abs(started - datetime.now(UTC)) < timedelta(minutes=1)
