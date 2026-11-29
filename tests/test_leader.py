"""orbital.leader: one reconciler at a time across control-plane replicas."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text

from orbital.leader import LeaderLock


def test_sqlite_needs_no_lock(tmp_path):
    lock = LeaderLock(create_engine(f"sqlite:///{tmp_path}/o.db"))
    assert not lock.needed and lock.acquire()


@pytest.fixture
def engines(postgres_url):
    made = [create_engine(postgres_url) for _ in range(2)]
    yield made
    for engine in made:
        engine.dispose()


def test_only_one_replica_holds_the_lock(engines):
    first, second = LeaderLock(engines[0]), LeaderLock(engines[1])
    assert first.acquire()
    assert not second.acquire()
    assert first.acquire(), "the holder keeps it tick after tick"
    first.release()
    assert second.acquire(), "a standby takes over once it's released"
    second.release()


def test_a_dead_holder_releases_the_lock(engines):
    """A replica that dies (its database session ends) frees the lock for a
    standby, and the dead session's own lock object notices it lost it."""
    first, second = LeaderLock(engines[0]), LeaderLock(engines[1])
    assert first.acquire()
    pid = first._conn.execute(text("SELECT pg_backend_pid()")).scalar()
    with engines[1].connect() as admin:
        admin.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
        admin.commit()
    assert second.acquire()
    assert not first.acquire(), "lost it with its session, and the standby has it now"
    second.release()
    assert first.acquire(), "and can take it back after"
    first.release()


def test_standby_replicas_do_not_reconcile(engines, monkeypatch):
    """The reconcile loop only ticks on the lock holder; standbys sample
    metrics for their own API and change nothing."""
    from orbital.k8s import reconciler as rec

    holder = LeaderLock(engines[0])
    assert holder.acquire()
    calls = []
    r = rec.Reconciler.__new__(rec.Reconciler)
    r.settings = type("S", (), {"reconcile_interval": 0})()
    r._stop = type(
        "E", (), {"is_set": lambda self: len(calls) >= 3, "wait": lambda self, _: None}
    )()
    r.tick = lambda: calls.append("tick")
    r.sample_only = lambda: calls.append("sample")
    monkeypatch.setattr(rec.db, "get_engine", lambda: engines[1])
    r._run()
    assert calls == ["sample", "sample", "sample"]
    holder.release()


def test_replicas_starting_together_prepare_the_schema_once(postgres_databases):
    """Without the schema lock, two replicas starting on a fresh PostgreSQL
    raced on CREATE TYPE/TABLE and one crashed - every time."""
    import threading

    from orbital import db

    for _ in range(3):
        url = postgres_databases()
        errors: list[BaseException] = []

        def start(url=url, errors=errors):
            engine = create_engine(url)
            try:
                db.prepare_schema(engine, key=None)
            except Exception as e:  # noqa: BLE001 - collected, asserted below
                errors.append(e)
            finally:
                engine.dispose()

        threads = [threading.Thread(target=start) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors, errors
