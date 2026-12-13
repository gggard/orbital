"""The reconciler's whole job, step by step, against a reviewed record
(tests/snapshots/reconciler_lifecycle.yaml).

Two apps (a Streamlit app with secrets and persistent storage, a static
site) go through set-up, build, deploy, scan, reboot, new secrets, a grown
volume, hibernation and wake, a git poll, a broken build, a crash loop and
deletion, on the in-memory cluster
(fake_k8s.py). After each step the record holds every object in the
cluster, each app's row, its builds and scans, and the activity feed. The
other reconciler tests check one behaviour each; this one checks everything
the reconciler writes, so a change to any manifest field, name, namespace,
state or message shows up as a diff to review (found by mutation testing:
docs/DEVELOPMENT.md, "Mutation testing").

When a change is intended, regenerate the record and review its diff:

    ORBITAL_UPDATE_SNAPSHOTS=1 .venv/bin/pytest tests/test_reconciler_golden.py
"""

from __future__ import annotations

import copy
import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from fake_k8s import FakeCluster
from sqlalchemy import select

from orbital.config import get_settings


class _NoAliases(yaml.SafeDumper):
    """Writes each object in full (no &id001 anchors), for a readable record."""

    def ignore_aliases(self, data):
        return True


SNAPSHOT = Path(__file__).parent / "snapshots" / "reconciler_lifecycle.yaml"
UPDATE = os.environ.get("ORBITAL_UPDATE_SNAPSHOTS") == "1"
HEAD = "c0ffee" * 6 + "c0fe"
REPORT = json.dumps({"Results": [{"Target": "app", "Vulnerabilities": [
    {"VulnerabilityID": "CVE-2026-0001", "PkgName": "libfoo", "InstalledVersion": "1.0",
     "FixedVersion": "1.1", "Severity": "CRITICAL", "Title": "a bad thing"},
    {"VulnerabilityID": "CVE-2026-0002", "PkgName": "libbar", "InstalledVersion": "2.0",
     "Severity": "HIGH", "Title": "a lesser thing"},
]}]})  # fmt: skip


@pytest.fixture
def world(tmp_path, monkeypatch):
    for name, value in {
        "ORBITAL_DATABASE_URL": f"sqlite:///{tmp_path}/golden.db",
        "ORBITAL_RECONCILER_ENABLED": "false",
        "ORBITAL_APPS_DOMAIN": "apps.example.com",
        "ORBITAL_REGISTRY_PUSH_URL": "registry.internal:5000",
        "ORBITAL_REGISTRY_PULL_PREFIX": "registry.example.com",
        "ORBITAL_REGISTRY_AUTH_KEY": "k" * 48,
        "ORBITAL_CONTROL_PLANE_SERVICE_HOST": "orbital-control-plane.orbital-platform.svc",
        "ORBITAL_HIBERNATION_TIMEOUT_SECONDS": "3600",
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    from orbital import db
    from orbital.k8s import client
    from orbital.k8s import reconciler as rec

    cluster = FakeCluster()
    for name in ("core", "apps_v1", "batch", "networking"):
        monkeypatch.setattr(client, name, lambda: cluster)
    monkeypatch.setattr(client, "ensure_namespace", lambda name: None)
    monkeypatch.setattr(rec, "resolve_branch_head", lambda url, branch: HEAD)
    monkeypatch.setattr(rec, "build_log_tail", lambda *a, **k: "Step 3/5: pip install\nerror")
    monkeypatch.setattr(rec, "scan_log", lambda *a, **k: REPORT)
    monkeypatch.setattr(rec, "_GC_INTERVAL_SECONDS", -1)  # sweep every pass
    monkeypatch.setattr(rec.Reconciler, "_sample_metrics", lambda self, apps: None)
    db.init_engine(os.environ["ORBITAL_DATABASE_URL"])
    yield db, cluster, rec.Reconciler()
    get_settings.cache_clear()


# -- the record ------------------------------------------------------------------------


class _Names:
    """Stable names for the run's random ids and times."""

    def __init__(self) -> None:
        self.seen: dict[str, str] = {}

    def name(self, value: str, kind: str) -> str:
        if value not in self.seen:
            count = sum(1 for v in self.seen.values() if v.startswith(f"<{kind}-"))
            self.seen[value] = f"<{kind}-{count + 1}>"
        return self.seen[value]

    def scrub(self, text: str) -> str:
        for value, name in sorted(self.seen.items(), key=lambda kv: -len(kv[0])):
            text = text.replace(value, name)
        # (UTC times only: a time without its offset stays, and shows in the diff)
        text = re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(\+00:00|Z)", "<time>", text)
        # a build's registry credential embeds its expiry (registry_auth)
        return re.sub(r"(REGISTRY_AUTH\n\s+value: )\S+", r"\1<credential>", text)


def _record(db, cluster: FakeCluster, names: _Names) -> dict:
    from orbital.models import App, Build, Event, ScanResult

    with db.session_scope() as s:
        apps = s.scalars(select(App).order_by(App.created_at, App.slug)).all()
        for app in apps:
            names.name(app.id, "app")
        builds = s.scalars(select(Build).order_by(Build.created_at, Build.id)).all()
        for build in builds:
            names.name(build.id, "build")
            names.name(FakeCluster.digest_of(build.id).removeprefix("sha256:"), "digest")
        scans = s.scalars(select(ScanResult).order_by(ScanResult.created_at)).all()
        for scan in scans:
            names.name(scan.id, "scan")
        state = {
            "apps": {
                a.slug: {
                    "state": a.state.value, "pending_action": a.pending_action.value,
                    "error": a.error, "current_image": a.current_image,
                    "current_build": a.current_build_id, "secrets_dirty": a.secrets_dirty,
                    "wake_requested": a.wake_requested_at is not None,
                    "pinned_commit": a.pinned_commit,
                    "last_scan": a.last_scan_id, "storage_size": a.storage_size,
                    "deploy_trigger": a.deploy_trigger and a.deploy_trigger.value,
                    "deployed_build": a.deployed_build_id, "deployed_commit": a.deployed_commit,
                    "deployed": a.deployed_at is not None, "last_poll_error": a.last_poll_error,
                }
                for a in apps
            },
            "builds": [
                {"id": b.id, "app": b.app_id, "commit": b.commit_sha, "phase": b.phase.value,
                 "image": b.image, "error": b.error, "finished": b.finished_at is not None,
                 "trigger": b.trigger and b.trigger.value, "requested_by": b.requested_by,
                 "message": b.commit_message, "author": b.commit_author}
                for b in builds
            ],
            "scans": [
                {"id": c.id, "app": c.app_id, "status": c.status.value, "image": c.image,
                 "critical": c.critical_count, "high": c.high_count, "error": c.error,
                 "trivy": c.trivy_version}
                for c in scans
            ],
            "activity": [
                f"{e.slug}: {e.text} ({e.level}, {e.actor})"
                for e in s.scalars(select(Event).order_by(Event.created_at)).all()
            ],
        }  # fmt: skip
    # copies: a later patch (a scale to zero, a grown volume) changes the
    # cluster's objects in place, and showed in the earlier steps' records
    objects = {
        f"{kind} {ns}/{name}": copy.deepcopy({k: v for k, v in obj.items() if k != "status"})
        for (kind, ns, name), obj in sorted(cluster.objects.items())
    }
    return {"cluster": objects, **state}


class Lifecycle:
    def __init__(self, world):
        self.db, self.cluster, self.reconciler = world
        self.names = _Names()
        self.steps: dict[str, dict] = {}

    def tick(self, times: int = 1) -> None:
        for _ in range(times):
            self.reconciler.tick()

    def checkpoint(self, step: str) -> None:
        self.steps[step] = _record(self.db, self.cluster, self.names)

    def change(self, slug: str, **fields) -> None:
        from orbital.models import App

        with self.db.session_scope(write=True) as s:
            app = s.scalars(select(App).where(App.slug == slug)).one()
            for key, value in fields.items():
                setattr(app, key, value)

    def app_id(self, slug: str) -> str:
        from orbital.models import App

        with self.db.session_scope() as s:
            return s.scalars(select(App.id).where(App.slug == slug)).one()

    def finish_jobs(self, ok: bool = True) -> None:
        for namespace in ("streamlit-builds", "streamlit-scans"):
            for name, job in self.cluster.jobs(namespace):
                if not job.get("status"):
                    self.cluster.finish_job(namespace, name, ok=ok)


def _create(db, **fields):
    from orbital import crypto
    from orbital.models import App, BuildTrigger, PendingAction

    secrets = fields.pop("secrets", None)
    with db.session_scope(write=True) as s:
        # as POST /apps does
        app = App(repo_url=f"https://github.com/acme/{fields['slug']}", branch="main",
                  owner_groups=["data-team"], allowed_groups=[],
                  pending_action=PendingAction.deploy, deploy_trigger=BuildTrigger.create,
                  requested_by="alice@example.com", **fields)  # fmt: skip
        if secrets:
            app.secrets_toml = crypto.encrypt(secrets, get_settings())
        s.add(app)


def test_the_reconciler_lifecycle_matches_the_record(world):
    from orbital.models import AppType, BuildTrigger, PendingAction

    life = Lifecycle(world)
    db, cluster, reconciler = world
    reconciler.ensure_setup()
    life.checkpoint("set up")

    _create(db, slug="sales", main_file="app.py", python_version="3.12",
            secrets='[db]\npassword = "s3cr3t"\n', hibernate_enabled=True,
            storage_size="1Gi")  # fmt: skip
    _create(db, slug="handbook", app_type=AppType.static, build_command="npm run build",
            output_dir="dist", public=False, hibernate_enabled=False)  # fmt: skip
    life.tick()
    life.checkpoint("builds started")

    life.finish_jobs()
    life.tick()
    life.checkpoint("built: deploying")

    cluster.finish_rollouts()
    life.tick()
    life.checkpoint("running: scans started")

    life.finish_jobs()
    life.tick()
    life.checkpoint("scanned")

    life.change("sales", pending_action=PendingAction.reboot)
    life.tick()
    life.checkpoint("reboot: restarting")
    cluster.finish_rollouts()
    life.tick()

    from orbital import crypto

    life.change("sales", secrets_toml=crypto.encrypt('[db]\npassword = "n3w"\n', get_settings()),
                secrets_dirty=True)  # fmt: skip
    life.tick()
    life.checkpoint("new secrets: redeploying")
    cluster.finish_rollouts()
    life.tick()

    # what PATCH /apps/{id} {"storage_size": "2Gi"} does (api/apps.py)
    life.change("sales", storage_size="2Gi", secrets_dirty=True)
    life.tick()
    life.checkpoint("volume grown: restarting")
    cluster.finish_rollouts()
    life.tick()

    life.change("sales", last_active_at=datetime.now(UTC) - timedelta(hours=2))
    life.tick()
    life.checkpoint("idle: asleep")

    life.change("sales", wake_requested_at=datetime.now(UTC))
    life.tick()
    life.checkpoint("visited: waking")
    cluster.finish_rollouts()
    life.tick()
    life.checkpoint("awake")

    # a new commit on the branch: the poll finds it and rebuilds
    life.change("handbook", poll_enabled=True, last_polled_at=None)
    from orbital.k8s import reconciler as rec

    rec.resolve_branch_head = lambda url, branch: "beef" * 10
    life.tick()
    life.checkpoint("polled: new commit")
    life.tick()
    life.finish_jobs(ok=False)
    life.tick()
    life.checkpoint("build failed")

    # what POST /apps/{id}/rollback does (api/apps.py, issue #355): back to
    # the build that worked, no rebuild, pinned to its commit
    from orbital.models import Build

    with db.session_scope() as s:
        first = s.scalars(
            select(Build).where(Build.app_id == life.app_id("handbook")).order_by(Build.created_at)
        ).first()
        assert first is not None and first.image
        first_id, first_image, first_sha = first.id, first.image, first.commit_sha
    life.change("handbook", current_build_id=first_id, current_image=first_image,
                pinned_commit=first_sha, pending_action=PendingAction.rollback)  # fmt: skip
    life.tick()
    life.checkpoint("rolled back: deploying the earlier build")
    cluster.finish_rollouts()
    life.tick()
    life.checkpoint("rolled back: running, pinned")

    # a rebuild of a pinned app (a settings change) builds its commit
    life.change("handbook", pending_action=PendingAction.deploy,
                deploy_trigger=BuildTrigger.settings)  # fmt: skip
    life.tick()
    life.checkpoint("pinned: rebuilding its commit")
    life.finish_jobs()
    life.tick()
    cluster.finish_rollouts()
    life.tick()

    cluster.crashing.add(life.app_id("sales"))
    life.change("sales", pending_action=PendingAction.reboot)
    life.tick(2)
    life.checkpoint("crash loop: deploy failed")

    # an object left behind by an app the database no longer has
    labels = {"app.orbital.io/app-id": "0rphan0rphan"}
    cluster.objects[("deployment", "streamlit-apps", "app-0rphan0rphan")] = {
        "metadata": {"name": "app-0rphan0rphan", "labels": labels},
        "spec": {"replicas": 1, "selector": {"matchLabels": labels}, "template": {
            "metadata": {"labels": labels},
            "spec": {"containers": [{"name": "app", "image": "gone"}]}}},
        "status": {},
    }  # fmt: skip
    cluster.objects[("persistent_volume_claim", "streamlit-apps", "app-0rphan0rphan")] = {
        "metadata": {"name": "app-0rphan0rphan", "labels": labels},
        "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "1Gi"}}},
        "status": {},
    }
    life.change("sales", pending_action=PendingAction.delete)
    life.change("handbook", pending_action=PendingAction.delete)
    life.tick()
    life.checkpoint("deleted, orphan swept")

    recorded = yaml.safe_load(life.names.scrub(yaml.safe_dump(life.steps, sort_keys=False)))
    if UPDATE or not SNAPSHOT.exists():
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(
            "# tests/test_reconciler_golden.py: regenerate with ORBITAL_UPDATE_SNAPSHOTS=1\n"
            + yaml.dump(recorded, Dumper=_NoAliases, sort_keys=False, width=100)
        )
        if not UPDATE:
            pytest.fail(f"wrote {SNAPSHOT.name}: review it, then rerun")
    expected = yaml.safe_load(SNAPSHOT.read_text())
    for step in expected:
        assert recorded.get(step) == expected[step], f"step {step!r} differs from the record"
    assert list(recorded) == list(expected)
