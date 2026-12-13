"""Model-based test of the reconciler (issue #301).

A Hypothesis state machine interleaves random

- user actions through the real API: create, deploy (of the branch head or
  of a given commit), rollback, reboot, delete, wake, secrets, settings
  changes, persistent storage added or grown;
- cluster outcomes on an in-memory Kubernetes (tests/fake_k8s.py): builds
  and scans finishing or failing, rollouts becoming ready, crash loops,
  Kubernetes API errors, idle apps, new commits, volumes that can't grow;
- reconciler ticks (the real Reconciler.tick),

and checks after every step that:

- every app state transition is one SPEC.md §6 allows (the diagram there is
  parsed: it is the authoritative list);
- `current_build_id` always names one of the app's own builds;
- a reconciler tick only builds an app it was asked to build (so secrets
  changes, reboots, wakes and rollbacks never rebuild), and builds a pinned
  app's commit (issue #355);
- a push never redeploys a pinned app;
- every build Job in the cluster has its Build record (none orphaned), and
  every Build marked running has its Job;
- an app that's gone left nothing behind in the cluster;
- every workload runs its app's image by the digest its build reported, not
  by tag (k8s/digests.py);
- a workload mounts a volume only if its app has storage, its own claim,
  which is never smaller than the size the app says it has (issue #360);

and at the end, once the cluster cooperates, that every app settles: no
pending action left, a stable state, and a running app has its workload.

`make test` runs a small budget; the nightly CI run a larger one
(ORBITAL_MODEL_EXAMPLES / ORBITAL_MODEL_STEPS).
"""

from __future__ import annotations

import contextlib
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
from orbital.k8s.digests import pinned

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

        url = CURRENT["new_database"]()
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
        # the reconcile loop logs a failed tick and retries (Reconciler._run)
        with contextlib.suppress(ApiException):
            self.reconciler.tick()

    # -- user actions (through the API) ----------------------------------------------

    @rule(target=apps, slug=st.sampled_from(SLUGS), static=st.booleans(),
          branch=st.sampled_from(BRANCHES), secrets=st.booleans(),
          storage=st.booleans())  # fmt: skip
    def create(self, slug, static, branch, secrets, storage=False):
        body = {"slug": slug, "repo_url": "https://github.com/x/y", "branch": branch}
        if static:
            body |= {"app_type": "static", "output_dir": "dist"}
        if secrets and not static:
            body["secrets_toml"] = 'K = "v"'
        if storage and not static:
            body["storage_size"] = "1Gi"
        r = self.api.post("/api/v1/apps", json=body)
        assert r.status_code in (201, 409), r.text
        return r.json()["id"] if r.status_code == 201 else multiple()

    @rule(app=apps)
    def deploy(self, app):
        assert self.api.post(f"/api/v1/apps/{app}/deploy").status_code in (202, 404, 409)

    @rule(app=apps, commit=st.sampled_from(["c" * 40, "d" * 40]))
    def deploy_commit(self, app, commit):
        r = self.api.post(f"/api/v1/apps/{app}/deploy", json={"commit": commit})
        assert r.status_code in (202, 404, 409), r.text

    @rule(app=apps, pick=st.integers(0, 7))
    def rollback(self, app, pick):
        """Redeploy one of the app's builds, picked by index in creation
        order (the same choice on replay): accepted exactly when it's one of
        the latest succeeded ones and the app isn't building or deleting."""
        current = self.api.get(f"/api/v1/apps/{app}")
        if current.status_code == 404:
            return
        builds = self.api.get(f"/api/v1/apps/{app}/builds").json()
        if not builds:
            return
        build = builds[pick % len(builds)]
        r = self.api.post(f"/api/v1/apps/{app}/rollback", json={"build_id": build["id"]})
        busy = current.json()["state"] in ("building", "deleting")
        assert r.status_code == (202 if build["redeployable"] and not busy else 409), r.text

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
        assert r.status_code in (202, 404, 409), r.text

    @rule(app=apps, change=st.sampled_from([
        {"tags": ["x"]}, {"public": False}, {"hibernate_enabled": False},
        {"branch": "main"}, {"branch": "release"}, {"branch": "broken"},
        {"storage_size": "1Gi"}, {"storage_size": "2Gi"},
        {"repo_url": "https://github.com/x/y"}, {"repo_url": "https://github.com/x/moved"},
    ]))  # fmt: skip
    def update(self, app, change):
        # 409: the app is being deleted; 422: a static app's storage, or a
        # volume asked to shrink
        r = self.api.patch(f"/api/v1/apps/{app}", json=change)
        assert r.status_code in (200, 404, 409, 422), r.text
        if r.status_code == 422:
            assert "storage_size" in change, r.text

    @rule(app=apps, branch=st.sampled_from(["main", "release"]))
    def push_webhook(self, app, branch):
        """A git host's push webhook for the branch's head, in any state:
        during a build it schedules the next one (#365)."""
        r = self.api.get(f"/api/v1/apps/{app}")
        if r.status_code == 404:
            return
        before = r.json()
        payload = {"ref": f"refs/heads/{branch}", "after": CURRENT["heads"][branch]}
        r = self.api.post(before["webhook_path"], json=payload, headers={"X-GitHub-Event": "push"})
        # 404: deleted in between; 429: the per-app webhook rate limit
        assert r.status_code in (202, 404, 429), r.text
        if before["pinned_commit"] and before["pending_action"] != "deploy":
            after = self.api.get(f"/api/v1/apps/{app}").json()
            assert after["pending_action"] != "deploy", "a push redeployed a pinned app"

    # -- cluster outcomes ------------------------------------------------------------

    def _finish_one(self, namespace: str, pick: int, ok: bool) -> None:
        # jobs in creation order, picked by index: the same choice on every
        # replay (job names carry random ids)
        running = [n for n, o in self.cluster.jobs(namespace) if not o["status"]]
        if running:
            self.cluster.finish_job(namespace, running[pick % len(running)], ok=ok)

    @rule(pick=st.integers(0, 7), ok=st.booleans())
    def build_finishes(self, pick, ok):
        self._finish_one(self.settings.builds_namespace, pick, ok)

    @rule(pick=st.integers(0, 7), ok=st.booleans())
    def scan_finishes(self, pick, ok):
        self._finish_one(self.settings.scans_namespace, pick, ok)

    @rule()
    def rollouts_become_ready(self):
        self.cluster.finish_rollouts()

    @rule(app=apps, crashing=st.booleans())
    def pods_crash(self, app, crashing):
        (self.cluster.crashing.add if crashing else self.cluster.crashing.discard)(app)

    @rule(n=st.integers(1, 3), after=st.integers(0, 12))
    def kubernetes_api_fails(self, n, after):
        """n calls fail, after `after` more succeed: anywhere in a tick."""
        self.cluster.fail_next, self.cluster.fail_after = n, after

    @rule(branch=st.sampled_from(["main", "release"]))
    def new_commit(self, branch):
        head = CURRENT["heads"][branch]
        CURRENT["heads"][branch] = f"{int(head[:8], 16) + 1:08x}{head[8:]}"

    @rule(fixed=st.booleans())
    def volumes_can_grow(self, fixed):
        self.cluster.fixed_size_volumes = fixed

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
                if was.pinned_commit:
                    newest = max((b for b in builds_after if b.app_id == app_id),
                                 key=lambda b: b.created_at)  # fmt: skip
                    assert newest.commit_sha == was.pinned_commit, (app_id, newest.commit_sha)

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
    def every_running_build_has_its_job(self):
        apps, builds = self.rows()
        jobs = {n for n, _ in self.cluster.jobs(self.settings.builds_namespace)}
        # an app being deleted may have lost its Jobs before its rows: a
        # teardown that fails halfway rolls the rows back, and the next tick
        # finishes it (deleted_apps_leave_nothing checks the end result)
        deleting = {a.id for a in apps.values() if a.state.value == "deleting"}
        stale = [
            b.id
            for b in builds
            if b.phase.value == "running"
            and f"build-{b.id}" not in jobs
            and b.app_id not in deleting
        ]
        assert not stale, f"builds marked running with no Job: {stale}"

    @invariant()
    def workloads_run_what_their_build_pushed(self):
        apps, builds = self.rows()
        for b in builds:
            if b.phase.value == "succeeded":
                assert b.image.endswith("@" + FakeCluster.digest_of(b.id)), (b.id, b.image)
        for app in apps.values():
            # the digest one of the app's builds reported, whatever that build's
            # phase now (a step that deployed it, then failed, rolled it back)
            reported = {
                pinned(
                    self.settings.app_image(app.id, b.id, pull=True), FakeCluster.digest_of(b.id)
                )
                for b in builds
                if b.app_id == app.id
            }
            assert app.current_image is None or app.current_image in reported, (
                app.slug,
                app.current_image,
            )
            for (kind, _, _), obj in list(self.cluster.objects.items()):
                labels = obj["metadata"].get("labels", {})
                if kind == "deployment" and labels.get("app.orbital.io/app-id") == app.id:
                    image = obj["spec"]["template"]["spec"]["containers"][0]["image"]
                    assert image in reported, (app.slug, image)

    @invariant()
    def deployed_build_is_one_of_the_apps_succeeded_builds(self):
        """What AppOut.deployed_* name (issue #399): an image the app's own
        build pushed, and its commit. Every build here was queued through
        the API, the webhook or the git poll: each says which."""
        apps, builds = self.rows()
        by_id = {b.id: b for b in builds}
        for b in builds:
            assert b.trigger is not None, b.id
        for app in apps.values():
            if app.deployed_build_id is None:
                assert app.deployed_commit is None and app.deployed_at is None, app.slug
                continue
            build = by_id[app.deployed_build_id]
            assert build.app_id == app.id and build.phase.value == "succeeded", app.slug
            assert app.deployed_commit == build.commit_sha and app.deployed_at, app.slug

    @invariant()
    def volumes_are_the_apps_own(self):
        """A workload mounts a volume only if its app has storage, its own
        claim; a claim exists only for an app with storage, and is at least
        the size the app says it has (issue #360)."""
        from orbital.k8s.metrics import parse_quantity

        apps, _ = self.rows()
        claim_names = {n for k, _, n in self.cluster.objects if k == "persistent_volume_claim"}
        for (kind, _, _), obj in list(self.cluster.objects.items()):
            app_id = obj["metadata"].get("labels", {}).get("app.orbital.io/app-id")
            app = apps.get(app_id)
            if app is None:
                continue
            if kind == "deployment":
                claims = [v["persistentVolumeClaim"]["claimName"]
                          for v in obj["spec"]["template"]["spec"]["volumes"]
                          if "persistentVolumeClaim" in v]  # fmt: skip
                assert claims in ([], [f"app-{app_id}"]), (app.slug, claims)
                assert not claims or app.storage_size, (app.slug, "mounts a volume")
                assert set(claims) <= claim_names, (app.slug, "mounts a missing claim")
            if kind == "persistent_volume_claim":
                assert app.storage_size, (app.slug, "a claim without storage")
                size = obj["spec"]["resources"]["requests"]["storage"]
                assert parse_quantity(size) >= parse_quantity(app.storage_size) or (
                    app.secrets_dirty  # grown, not applied yet
                ), (app.slug, size, app.storage_size)

    @invariant()
    def deleted_apps_leave_nothing(self):
        apps, _ = self.rows()
        for app_id in self.seen - apps.keys():
            assert not self.cluster.objects_of(app_id), (app_id, self.cluster.objects_of(app_id))

    def teardown(self):
        """Once the cluster cooperates, every app settles."""
        try:
            self.cluster.fail_next = self.cluster.fail_after = 0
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
            # each example opens its own engine (and, on PostgreSQL, its own
            # database): close its pooled connections, or a long run exhausts
            # the server's max_connections ("too many clients already")
            from orbital import db

            db.get_engine().dispose()


@pytest.fixture
def model_env(tmp_path_factory, monkeypatch):
    from orbital.k8s import client, reconciler

    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_APP_STORAGE_ENABLED", "true")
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
    CURRENT["new_database"] = lambda: f"sqlite:///{tmp_path_factory.mktemp('model')}/orbital.db"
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


@pytest.fixture(params=["sqlite", "postgres"])
def backend(request, model_env):
    """The state machine runs on both databases (PostgreSQL: a fresh one per
    example, on the ORBITAL_TEST_POSTGRES_URL server)."""
    if request.param == "postgres":
        CURRENT["new_database"] = request.getfixturevalue("postgres_databases")
    return request.param


def test_reconciler_state_machine(backend):
    run_state_machine_as_test(
        ReconcilerMachine,
        settings=settings(
            max_examples=int(os.environ.get("ORBITAL_MODEL_EXAMPLES", "40")),
            stateful_step_count=int(os.environ.get("ORBITAL_MODEL_STEPS", "40")),
            deadline=None,
            suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
        ),
    )


# -- regressions: the failing sequences the state machine found, replayed ------------


def _replay():
    machine = ReconcilerMachine()
    machine.check_all = lambda: [
        getattr(machine, name)()
        for name in ("transitions_follow_the_spec", "current_build_is_the_apps_own",
                     "every_build_job_has_its_build", "every_running_build_has_its_job",
                     "deleted_apps_leave_nothing", "workloads_run_what_their_build_pushed",
                     "volumes_are_the_apps_own",
                     "deployed_build_is_one_of_the_apps_succeeded_builds")
    ]  # fmt: skip
    return machine


def test_a_deploy_after_delete_does_not_resurrect_the_app(model_env):
    """create -> delete -> deploy used to replace the pending delete: the
    app was rebuilt (deleting -> building) instead of deleted."""
    m = _replay()
    app = m.create(slug="alpha", static=False, branch="main", secrets=False)
    m.delete(app)
    assert m.api.post(f"/api/v1/apps/{app}/deploy").status_code == 409
    m.tick()
    m.check_all()
    assert m.rows()[0] == {} and not m.cluster.objects_of(app)
    m.teardown()


def test_an_api_error_late_in_a_tick_does_not_orphan_a_build_job(model_env):
    """create -> an API error after one successful call -> tick: the sweep at
    the end of the tick failed and rolled the whole tick back, leaving the
    build Job it had created without its Build record."""
    m = _replay()
    app = m.create(slug="alpha", static=False, branch="main", secrets=False)
    # after the base-image lookup and the Job's creation
    m.kubernetes_api_fails(n=1, after=2)
    m.tick()
    m.check_all()
    apps, builds = m.rows()
    assert apps[app].state.value == "building" and len(builds) == 1
    m.teardown()


def test_a_step_that_fails_halfway_rolls_back_only_its_own_writes(model_env):
    """The Job of a new build can't be created: its Build record goes too
    (no build left 'running' forever), and other apps' changes are kept."""
    m = _replay()
    first = m.create(slug="alpha", static=False, branch="main", secrets=False)
    second = m.create(slug="beta", static=False, branch="main", secrets=False)
    # the first app's create_namespaced_job (after its base-image lookup)
    m.kubernetes_api_fails(n=1, after=1)
    m.tick()
    m.check_all()
    apps, builds = m.rows()
    assert apps[first].pending_action.value == "deploy" and "API" in (apps[first].error or "")
    assert apps[second].state.value == "building"
    assert [b.app_id for b in builds] == [second]
    m.teardown()


def test_deleting_an_app_whose_builds_were_scanned(backend):
    """Scan results reference the build they scanned: deleting the app used
    to violate that foreign key on PostgreSQL (the cascade deleted builds
    first) and the app stayed deleting forever. Found by the e2e cluster job
    on PostgreSQL; SQLite doesn't enforce foreign keys."""
    m = _replay()
    app = m.create(slug="alpha", static=False, branch="main", secrets=False)
    m.tick()  # build started
    m.build_finishes(pick=0, ok=True)
    m.tick()  # deploying
    m.rollouts_become_ready()
    m.tick()  # running, scan started
    m.scan_finishes(pick=0, ok=True)
    m.tick()  # scan recorded
    apps, _ = m.rows()
    assert apps[app].last_scan_id, "the app has a scan of its build"
    m.delete(app)
    m.tick()
    m.check_all()
    assert m.rows()[0] == {}, f"still there: {m.rows()[0]}"
    m.teardown()


def test_an_app_runs_its_image_by_the_digest_its_build_reported(model_env):
    """The app is deployed, and stays deployed through a reboot, by the
    digest its own build reported, not by tag."""
    m = _replay()
    app = m.create(slug="alpha", static=False, branch="main", secrets=False)
    m.tick()  # build started
    m.build_finishes(pick=0, ok=True)
    m.tick()  # deploying
    m.rollouts_become_ready()
    m.tick()
    m.check_all()
    apps, builds = m.rows()
    expected = pinned(
        m.settings.app_image(app, builds[0].id, pull=True), FakeCluster.digest_of(builds[0].id)
    )
    assert apps[app].current_image == expected
    m.reboot(app)
    m.tick()
    m.check_all()
    m.teardown()


def test_a_reboot_requested_just_before_hibernation_does_not_stay_pending(backend):
    """reboot -> the app goes idle -> tick: hibernation put the app to sleep
    before the reboot ran, and the reboot stayed pending for as long as it
    slept, which stopped its git polling and scans (only an app with nothing
    pending gets them). Found by the nightly model test (issue #428)."""
    m = _replay()
    app = m.create(slug="alpha", static=False, branch="main", secrets=False)
    m.tick()  # build started
    m.build_finishes(pick=0, ok=True)
    m.tick()  # deploying
    m.rollouts_become_ready()
    m.tick()  # running
    m.reboot(app)
    m.goes_idle(app)
    m.tick()
    m.check_all()
    apps, _ = m.rows()
    assert apps[app].state.value == "sleeping"
    assert apps[app].pending_action.value == "none"
    m.teardown()
