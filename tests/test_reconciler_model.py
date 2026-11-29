"""Model-based test of the reconciler (issue #301).

A Hypothesis state machine interleaves random

- user actions through the real API: create, deploy, reboot, delete, wake,
  secrets, settings changes;
- cluster outcomes on an in-memory Kubernetes (tests/fake_k8s.py): builds
  and scans finishing or failing, rollouts becoming ready, crash loops,
  Kubernetes API errors, idle apps, new commits;
- reconciler ticks (the real Reconciler.tick),

and checks after every step that:

- every app state transition is one SPEC.md §6 allows (the diagram there is
  parsed: it is the authoritative list);
- `current_build_id` always names one of the app's own builds;
- a reconciler tick only builds an app it was asked to build (so secrets
  changes, reboots and wakes never rebuild);
- every build Job in the cluster has its Build record (none orphaned);
- an app that's gone left nothing behind in the cluster;

and at the end, once the cluster cooperates, that every app settles: no
pending action left, a stable state, and a running app has its workload.

`make test` runs a small budget; the nightly CI run a larger one
(ORBITAL_MODEL_EXAMPLES / ORBITAL_MODEL_STEPS).
"""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fake_k8s import FakeCluster
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    Bundle,
    RuleBasedStateMachine,
    invariant,
    multiple,
    rule,
    run_state_machine_as_test,
)
from kubernetes.client import ApiException
from sqlalchemy import select

from orbital.config import get_settings
from orbital.gitutil import GitError

SPEC = Path(__file__).resolve().parent.parent / "SPEC.md"
SPEC_NAMES = {
    "Created": "created", "Building": "building", "Deploying": "deploying",
    "Running": "running", "Sleeping": "sleeping", "BuildFailed": "build_failed",
    "DeployFailed": "deploy_failed", "Deleting": "deleting", "[*]": None,
}  # fmt: skip
STABLE = {"running", "sleeping", "build_failed", "deploy_failed"}
SLUGS = ["alpha", "beta", "gamma"]
BRANCHES = ["main", "release", "broken"]  # "broken" can't be resolved


def spec_transitions() -> set[tuple[str | None, str | None]]:
    """The (from, to) edges of SPEC.md §6's state diagram; None is [*]."""
    section = SPEC.read_text().split("## 6. App State Machine", 1)[1].split("\n## ", 1)[0]
    edges = re.findall(r"^\s*(\[\*\]|\w+) --> (\[\*\]|\w+)", section, re.M)
    assert edges, "no transitions found in SPEC.md §6"
    return {(SPEC_NAMES[a], SPEC_NAMES[b]) for a, b in edges}


ALLOWED = spec_transitions()
CURRENT: dict = {}  # the running example's cluster and git heads


def test_spec_diagram_names_every_state():
    from orbital.models import AppState

    states = {s for edge in ALLOWED for s in edge} - {None}
    assert states == {s.value for s in AppState}


class ReconcilerMachine(RuleBasedStateMachine):
    apps = Bundle("apps")

    def __init__(self):
        super().__init__()
        from orbital import db
        from orbital.k8s.reconciler import Reconciler
        from orbital.main import app as api

        url = f"sqlite:///{CURRENT['tmp'].mktemp('model')}/orbital.db"
        os.environ["ORBITAL_DATABASE_URL"] = url
        get_settings.cache_clear()
        db.init_engine(url)
        self.cluster = CURRENT["cluster"] = FakeCluster()
        CURRENT["heads"] = {"main": "a" * 40, "release": "b" * 40}
        self.api = TestClient(api)
        self.reconciler = Reconciler()
        self.settings = get_settings()
        self.states: dict[str, str] = {}  # last seen state per app id
        self.seen: set[str] = set()

    # -- helpers ---------------------------------------------------------------------

    def rows(self):
        from orbital import db
        from orbital.models import App, Build

        with db.session_scope() as s:
            apps = {a.id: a for a in s.scalars(select(App)).all()}
            builds = s.scalars(select(Build)).all()
            s.expunge_all()
        return apps, builds

    def _tick(self):
        try:
            self.reconciler.tick()
        except ApiException:
            pass  # the reconcile loop logs a failed tick and retries (Reconciler._run)

    # -- user actions (through the API) ----------------------------------------------

    @rule(target=apps, slug=st.sampled_from(SLUGS), static=st.booleans(),
          branch=st.sampled_from(BRANCHES), secrets=st.booleans())  # fmt: skip
    def create(self, slug, static, branch, secrets):
        body = {"slug": slug, "repo_url": "https://github.com/x/y", "branch": branch}
        if static:
            body |= {"app_type": "static", "output_dir": "dist"}
        if secrets and not static:
            body["secrets_toml"] = 'K = "v"'
        r = self.api.post("/api/v1/apps", json=body)
        assert r.status_code in (201, 409), r.text
        return r.json()["id"] if r.status_code == 201 else multiple()

    @rule(app=apps)
    def deploy(self, app):
        assert self.api.post(f"/api/v1/apps/{app}/deploy").status_code in (202, 404, 409)

    @rule(app=apps)
    def reboot(self, app):
        assert self.api.post(f"/api/v1/apps/{app}/reboot").status_code in (202, 404, 409)

    @rule(app=apps)
    def wake(self, app):
        assert self.api.post(f"/api/v1/apps/{app}/wake").status_code in (202, 404, 409)

    @rule(app=apps)
    def delete(self, app):
        assert self.api.delete(f"/api/v1/apps/{app}").status_code in (202, 404)

    @rule(app=apps, value=st.sampled_from(['K = "v2"', ""]))
    def set_secrets(self, app, value):
        r = self.api.put(f"/api/v1/apps/{app}/secrets", json={"secrets_toml": value})
        assert r.status_code in (202, 404), r.text

    @rule(app=apps, change=st.sampled_from([
        {"tags": ["x"]}, {"public": False}, {"hibernate_enabled": False},
        {"branch": "main"}, {"branch": "release"}, {"branch": "broken"},
    ]))  # fmt: skip
    def update(self, app, change):
        assert self.api.patch(f"/api/v1/apps/{app}", json=change).status_code in (200, 404)

    # -- cluster outcomes ------------------------------------------------------------

    @rule(data=st.data(), ok=st.booleans())
    def build_finishes(self, data, ok):
        running = [n for n, o in self.cluster.jobs(self.settings.builds_namespace)
                   if not o["status"]]  # fmt: skip
        if running:
            name = data.draw(st.sampled_from(sorted(running)))
            self.cluster.finish_job(self.settings.builds_namespace, name, ok=ok)

    @rule(data=st.data(), ok=st.booleans())
    def scan_finishes(self, data, ok):
        running = [n for n, o in self.cluster.jobs(self.settings.scans_namespace)
                   if not o["status"]]  # fmt: skip
        if running:
            name = data.draw(st.sampled_from(sorted(running)))
            self.cluster.finish_job(self.settings.scans_namespace, name, ok=ok)

    @rule()
    def rollouts_become_ready(self):
        self.cluster.finish_rollouts()

    @rule(app=apps, crashing=st.booleans())
    def pods_crash(self, app, crashing):
        (self.cluster.crashing.add if crashing else self.cluster.crashing.discard)(app)

    @rule(n=st.integers(1, 3))
    def kubernetes_api_fails(self, n):
        self.cluster.fail_next = n

    @rule(branch=st.sampled_from(["main", "release"]))
    def new_commit(self, branch):
        head = CURRENT["heads"][branch]
        CURRENT["heads"][branch] = f"{int(head[:8], 16) + 1:08x}{head[8:]}"

    @rule(app=apps)
    def goes_idle(self, app):
        from orbital import db
        from orbital.models import App

        with db.session_scope() as s:
            if (row := s.get(App, app)) is not None:
                row.last_active_at = datetime.now(UTC) - timedelta(days=30)

    # -- the reconciler --------------------------------------------------------------

    @rule()
    def tick(self):
        before, builds_before = self.rows()
        counts = {b.app_id for b in builds_before}
        n_before = {i: sum(b.app_id == i for b in builds_before) for i in counts}
        self._tick()
        _, builds_after = self.rows()
        for app_id in {b.app_id for b in builds_after}:
            new = sum(b.app_id == app_id for b in builds_after) - n_before.get(app_id, 0)
            if new:
                was = before.get(app_id)
                assert new == 1, f"{new} builds started at once for {app_id}"
                assert was is not None and was.pending_action.value == "deploy", (
                    f"a build started for {app_id} without a deploy request "
                    f"(pending_action={was and was.pending_action.value})"
                )

    # -- invariants ------------------------------------------------------------------

    @invariant()
    def transitions_follow_the_spec(self):
        # every assignment to App.state, as it happened (model_env's listener)
        made, CURRENT["transitions"][:] = list(CURRENT["transitions"]), []
        for app_id, old, new in made:
            if old != new:
                assert (old, new) in ALLOWED, f"app {app_id}: {old} -> {new} is not in SPEC §6"
            if app_id is not None:  # a new app gets its id when inserted
                self.states[app_id] = new
        apps, _ = self.rows()
        for app_id in self.states.keys() - apps.keys():  # rows that went away
            assert (self.states[app_id], None) in ALLOWED, (
                f"app {app_id} disappeared from {self.states[app_id]}, not via deleting"
            )
            del self.states[app_id]
        self.seen |= apps.keys()

    @invariant()
    def current_build_is_the_apps_own(self):
        apps, builds = self.rows()
        by_id = {b.id: b for b in builds}
        for app in apps.values():
            if app.current_build_id is not None:
                build = by_id.get(app.current_build_id)
                assert build is not None and build.app_id == app.id, app.current_build_id

    @invariant()
    def every_build_job_has_its_build(self):
        _, builds = self.rows()
        known = {f"build-{b.id}" for b in builds}
        orphans = {n for n, _ in self.cluster.jobs(self.settings.builds_namespace)} - known
        assert not orphans, f"build Jobs without a Build record: {orphans}"

    @invariant()
    def deleted_apps_leave_nothing(self):
        apps, _ = self.rows()
        for app_id in self.seen - apps.keys():
            assert not self.cluster.objects_of(app_id), (app_id, self.cluster.objects_of(app_id))

    def teardown(self):
        """Once the cluster cooperates, every app settles."""
        try:
            self.cluster.fail_next = 0
            self.cluster.crashing.clear()
            for _ in range(15):
                for ns in (self.settings.builds_namespace, self.settings.scans_namespace):
                    for name, obj in self.cluster.jobs(ns):
                        if not obj["status"]:
                            self.cluster.finish_job(ns, name, ok=True)
                self.cluster.finish_rollouts()
                self._tick()
                self.transitions_follow_the_spec()
            apps, _ = self.rows()
            for app in apps.values():
                assert app.pending_action.value == "none", (app.slug, app.pending_action)
                assert app.state.value in STABLE, (app.slug, app.state)
                if app.state.value == "running":
                    kinds = {k for k, _, _ in self.cluster.objects_of(app.id)}
                    assert {"deployment", "service", "ingress"} <= kinds, (app.slug, kinds)
        finally:
            self.api.close()


@pytest.fixture
def model_env(tmp_path_factory, monkeypatch):
    from orbital.k8s import client, reconciler

    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "false")
    for name in ("core", "apps_v1", "batch", "networking"):
        monkeypatch.setattr(client, name, lambda: CURRENT["cluster"])
    monkeypatch.setattr(client, "ensure_namespace", lambda name: None)

    def resolve(repo_url, branch):
        if branch not in CURRENT["heads"]:
            raise GitError(f"branch {branch!r} not found")
        return CURRENT["heads"][branch]

    monkeypatch.setattr(reconciler, "resolve_branch_head", resolve)
    monkeypatch.setattr(reconciler, "build_log_tail", lambda *a, **k: "")
    monkeypatch.setattr(reconciler, "scan_log", lambda *a, **k: "")
    monkeypatch.setattr(reconciler, "_GC_INTERVAL_SECONDS", -1)  # sweep every tick
    monkeypatch.setattr(reconciler.Reconciler, "_sample_metrics", lambda self, apps: None)
    CURRENT["tmp"] = tmp_path_factory
    CURRENT["transitions"] = []

    from sqlalchemy import event

    from orbital.models import App, AppState

    def record(target, value, oldvalue, initiator):
        # oldvalue is a NO_VALUE/NEVER_SET symbol, not an AppState, for a new app
        old = oldvalue.value if isinstance(oldvalue, AppState) else None
        new = value.value if isinstance(value, AppState) else value
        CURRENT["transitions"].append((target.id, old, new))

    event.listen(App.state, "set", record, active_history=True)
    yield
    event.remove(App.state, "set", record)
    get_settings.cache_clear()


def test_reconciler_state_machine(model_env):
    run_state_machine_as_test(
        ReconcilerMachine,
        settings=settings(
            max_examples=int(os.environ.get("ORBITAL_MODEL_EXAMPLES", "40")),
            stateful_step_count=int(os.environ.get("ORBITAL_MODEL_STEPS", "40")),
            deadline=None,
            suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
        ),
    )
