"""SQLite: which transactions take the write lock up front (orbital.db).

A session that writes (a reconciler step, a request that isn't a GET) takes
the lock when it begins, so a read-then-write can't fail with `database is
locked`. A read must not wait for it: on a real cluster a reconciler step
holds the lock while it calls Kubernetes, and a step deleting an app held it
past the busy timeout - the CLI's `apps delete --wait` polling got a 500
(found by the cluster e2e job on SQLite).
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from orbital.config import get_settings

HOLD = 2.0  # seconds the "reconciler step" holds the write lock


@pytest.fixture
def client(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path}/orbital.db"
    monkeypatch.setenv("ORBITAL_DATABASE_URL", url)
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "false")
    get_settings.cache_clear()
    from orbital import db
    from orbital.main import app

    db.init_engine(url)
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


@pytest.fixture
def app_id(client) -> str:
    r = client.post("/api/v1/apps", json={"slug": "demo", "repo_url": "https://github.com/x/y"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


@contextmanager
def a_long_reconciler_step(app_id: str):
    """A writing session that has written and holds the lock for HOLD
    seconds, in another thread, as a reconciler step calling Kubernetes."""
    from orbital import db
    from orbital.models import App

    locked, failures = threading.Event(), []

    def step():
        try:
            with db.session_scope(write=True) as session:
                session.get(App, app_id).error = "reconciling"
                session.flush()
                locked.set()
                time.sleep(HOLD)
        except Exception as e:  # noqa: BLE001 - asserted below
            failures.append(e)
            locked.set()

    thread = threading.Thread(target=step)
    thread.start()
    assert locked.wait(5)
    try:
        yield
    finally:
        thread.join()
    assert not failures, failures


def _timed(call):
    start = time.monotonic()
    result = call()
    return result, time.monotonic() - start


def test_a_read_session_does_not_wait_for_a_writer(app_id):
    from orbital import db
    from orbital.models import App

    with a_long_reconciler_step(app_id):
        (slug, _), elapsed = _timed(lambda: _read_slug(db, App, app_id))
    assert slug == "demo"
    assert elapsed < HOLD / 2, f"the read waited {elapsed:.1f}s for the writer"


def _read_slug(db, App, app_id):
    with db.session_scope() as session:
        return session.get(App, app_id).slug, None


def test_get_requests_do_not_wait_for_a_reconciler_step(client, app_id):
    with a_long_reconciler_step(app_id):
        r, elapsed = _timed(lambda: client.get(f"/api/v1/apps/{app_id}"))
        listing, listing_elapsed = _timed(lambda: client.get("/api/v1/apps"))
    assert r.status_code == 200 and listing.status_code == 200
    assert max(elapsed, listing_elapsed) < HOLD / 2, "a GET waited for the writer"


def test_a_change_waits_for_a_reconciler_step_instead_of_failing(client, app_id):
    with a_long_reconciler_step(app_id):
        r, elapsed = _timed(
            lambda: client.patch(f"/api/v1/apps/{app_id}", json={"tags": ["after"]})
        )
    assert r.status_code == 200, r.text
    assert elapsed >= HOLD / 2, "the change didn't wait for the lock"
    assert client.get(f"/api/v1/apps/{app_id}").json()["tags"] == ["after"]
