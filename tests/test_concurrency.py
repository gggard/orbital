"""Concurrency: parallel API requests while the reconciler runs (issue #305).

A real control plane: the FastAPI app served by uvicorn in a thread (sync
endpoints run in its threadpool, as in production), the real Reconciler
ticking in another thread against the in-memory Kubernetes
(tests/fake_k8s.py), and a "cluster" thread finishing builds and rollouts.
Requests are fired together from a thread pool, released by a barrier.

On SQLite and PostgreSQL, it checks that:

- no request gets a 5xx, and the reconciler logs no failed reconcile (which
  is where `database is locked` would show up);
- N concurrent deploys of one app start exactly one build;
- concurrent settings changes are all kept;
- a delete always wins, whatever is requested at the same moment.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import httpx
import pytest
import uvicorn
from fake_k8s import FakeCluster

from orbital.config import get_settings

TICK = 0.02  # seconds between reconciler ticks: many interleavings per test


class Platform:
    def __init__(self, url: str, cluster: FakeCluster):
        from orbital import db
        from orbital.k8s.reconciler import Reconciler
        from orbital.main import app

        db.init_engine(url)
        self.cluster = cluster
        self.settings = get_settings()
        self.reconciler = Reconciler()
        self.stopped = threading.Event()
        self.driving = threading.Event()  # the cluster finishes builds/rollouts
        self.driving.set()
        self.tick_errors: list[BaseException] = []
        port = _free_port()
        self.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off")
        )
        self.threads = [
            threading.Thread(target=self.server.run, daemon=True),
            threading.Thread(target=self._reconcile, daemon=True),
            threading.Thread(target=self._drive_cluster, daemon=True),
        ]
        for t in self.threads:
            t.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            assert time.monotonic() < deadline, "uvicorn did not start"
            time.sleep(0.01)
        self.url = f"http://127.0.0.1:{port}"
        self.api = httpx.Client(base_url=self.url, timeout=30)

    def _reconcile(self) -> None:
        while not self.stopped.is_set():
            try:
                self.reconciler.tick()
            except Exception as e:  # noqa: BLE001 - asserted on by the tests
                self.tick_errors.append(e)
            time.sleep(TICK)

    def _drive_cluster(self) -> None:
        while not self.stopped.is_set():
            if self.driving.is_set():
                for ns in (self.settings.builds_namespace, self.settings.scans_namespace):
                    for name, obj in self.cluster.jobs(ns):
                        if not obj["status"]:
                            self.cluster.finish_job(ns, name, ok=True)
                self.cluster.finish_rollouts()
            time.sleep(TICK)

    def stop(self) -> None:
        self.stopped.set()
        self.server.should_exit = True
        for t in self.threads:
            t.join(10)
        self.api.close()

    # -- helpers -------------------------------------------------------------------

    def app(self, app_id: str) -> dict | None:
        r = self.api.get(f"/api/v1/apps/{app_id}")
        return None if r.status_code == 404 else r.json()

    def wait(self, check, what: str, timeout: float = 15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = check()
            if result:
                return result
            time.sleep(TICK)
        pytest.fail(f"timed out waiting for {what}")

    def running_app(self, slug: str, **fields) -> str:
        r = self.api.post("/api/v1/apps", json={"slug": slug, "repo_url": "https://x/y", **fields})
        assert r.status_code == 201, r.text
        app_id = r.json()["id"]
        self.wait(lambda: (a := self.app(app_id)) and a["state"] == "running"
                  and a["pending_action"] == "none" and not a["restart_pending"],
                  f"{slug} running")  # fmt: skip
        return app_id

    def settled(self, app_id: str) -> dict:
        return self.wait(
            lambda: (
                (a := self.app(app_id)) is not None
                and a["pending_action"] == "none"
                and not a["restart_pending"]
                and a["state"] in ("running", "build_failed", "deploy_failed")
                and a
            ),
            f"{app_id} to settle",
        )

    def builds(self, app_id: str) -> list[dict]:
        return self.api.get(f"/api/v1/apps/{app_id}/builds").json()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def together(*calls):
    """Run the calls at the same moment (a barrier releases them); their
    results, in order."""
    barrier = threading.Barrier(len(calls))

    def run(call):
        barrier.wait()
        return call()

    with ThreadPoolExecutor(len(calls)) as pool:
        return list(pool.map(run, calls))


class _Errors(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.records: list[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)


@contextmanager
def _platform(url: str, cluster: FakeCluster):
    errors = _Errors()
    logging.getLogger("orbital").addHandler(errors)
    platform = Platform(url, cluster)
    try:
        yield platform
    finally:
        platform.stop()
        logging.getLogger("orbital").removeHandler(errors)
    failures = [r.getMessage() + (f": {r.exc_info[1]!r}" if r.exc_info else "")
                for r in errors.records]  # fmt: skip
    assert not failures, "the control plane logged errors:\n" + "\n".join(failures)
    assert not platform.tick_errors, platform.tick_errors


@pytest.fixture(params=["sqlite", "postgres"])
def platform(request, tmp_path, monkeypatch):
    from orbital.k8s import client, reconciler

    if request.param == "sqlite":
        url = f"sqlite:///{tmp_path}/orbital.db"
    else:
        url = request.getfixturevalue("postgres_url")
    monkeypatch.setenv("ORBITAL_DATABASE_URL", url)
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_SCAN_ENABLED", "false")
    get_settings.cache_clear()
    cluster = FakeCluster()
    for name in ("core", "apps_v1", "batch", "networking"):
        monkeypatch.setattr(client, name, lambda: cluster)
    monkeypatch.setattr(client, "ensure_namespace", lambda name: None)
    monkeypatch.setattr(reconciler, "resolve_branch_head", lambda repo, branch: "a" * 40)
    monkeypatch.setattr(reconciler, "build_log_tail", lambda *a, **k: "")
    monkeypatch.setattr(reconciler.Reconciler, "_sample_metrics", lambda self, apps: None)
    with _platform(url, cluster) as p:
        yield p
    get_settings.cache_clear()


ROUNDS = int(os.environ.get("ORBITAL_CONCURRENCY_ROUNDS", "5"))


def test_concurrent_deploys_start_exactly_one_build(platform):
    app_id = platform.running_app("deploys")
    for _ in range(ROUNDS):
        _deploy_burst(platform, app_id)


def _deploy_burst(platform, app_id: str) -> None:
    before = len(platform.builds(app_id))
    platform.driving.clear()  # the build can't finish mid-burst
    deploy = f"/api/v1/apps/{app_id}/deploy"
    responses = together(*[lambda: platform.api.post(deploy)] * 8)
    assert {r.status_code for r in responses} <= {202, 409}, [r.text for r in responses]
    platform.wait(lambda: len(platform.builds(app_id)) > before, "the build to start")
    time.sleep(10 * TICK)  # any duplicate would start within a few ticks
    assert len(platform.builds(app_id)) == before + 1
    platform.driving.set()
    platform.settled(app_id)


def test_concurrent_settings_changes_are_all_kept(platform):
    app_id = platform.running_app("settings")
    for i in range(ROUNDS):
        _settings_burst(platform, app_id, i)


def _settings_burst(platform, app_id: str, i: int) -> None:
    url = f"/api/v1/apps/{app_id}"
    tags, public, idle, secrets = [f"round-{i}"], i % 2 == 0, 600 + i, f'ROUND = "{i}"'
    responses = together(
        lambda: platform.api.patch(url, json={"tags": tags}),
        lambda: platform.api.patch(url, json={"public": public}),
        lambda: platform.api.patch(url, json={"hibernate_after_seconds": idle}),
        lambda: platform.api.put(f"{url}/secrets", json={"secrets_toml": secrets}),
        lambda: platform.api.post(f"{url}/deploy"),
    )
    assert all(r.status_code < 500 for r in responses), [r.text for r in responses]
    app = platform.settled(app_id)
    assert (app["tags"], app["public"], app["hibernate_after_seconds"]) == (tags, public, idle)
    assert platform.api.get(f"{url}/secrets").text == secrets


def test_delete_always_wins(platform):
    """Found the reconciler writing decisions made on a stale read: a delete
    committed mid-tick was overwritten (PostgreSQL: the app never went away)
    or failed the tick with `database is locked` and a racing request with a
    500 (SQLite)."""
    for i in range(ROUNDS):
        _delete_race(platform, platform.running_app(f"doomed-{i}", secrets_toml='K = "v"'))


def _delete_race(platform, app_id: str) -> None:
    url = f"/api/v1/apps/{app_id}"
    responses = together(
        lambda: platform.api.post(f"{url}/deploy"),
        lambda: platform.api.post(f"{url}/reboot"),
        lambda: platform.api.put(f"{url}/secrets", json={"secrets_toml": 'K = "w"'}),
        lambda: platform.api.patch(url, json={"branch": "next"}),
        lambda: platform.api.delete(url),
    )
    assert all(r.status_code < 500 for r in responses), [r.text for r in responses]
    assert responses[-1].status_code == 202
    platform.wait(lambda: platform.app(app_id) is None, f"{app_id} to be deleted")
    platform.wait(lambda: not platform.cluster.objects_of(app_id), f"{app_id}'s objects to go")
