"""One reconciler at a time across control-plane replicas.

With PostgreSQL, `controlPlane.replicas` can be above 1 for API
availability, but two reconcilers acting on the same apps would start
duplicate builds and scans and fight over app states. The replica holding
a PostgreSQL session-level advisory lock reconciles; the others stand by
and take over within one reconcile interval when it goes away (its
connection closes, so PostgreSQL releases the lock).

SQLite deployments are single-replica (the chart enforces it), so the lock
is always held there.
"""

from __future__ import annotations

import contextlib
import logging

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError

log = logging.getLogger(__name__)

# arbitrary, fixed: identifies "the Orbital reconciler" among advisory locks
RECONCILER_LOCK_KEY = 0x0B17A1


class LeaderLock:
    def __init__(self, engine: Engine, key: int = RECONCILER_LOCK_KEY):
        self.engine = engine
        self.key = key
        self._conn: Connection | None = None
        self._held = False

    @property
    def needed(self) -> bool:
        return self.engine.dialect.name == "postgresql"

    def acquire(self) -> bool:
        """Whether this replica may reconcile now. Cheap enough per tick:
        checks a held lock is still alive, or tries to take a free one."""
        if not self.needed:
            return True
        try:
            if self._conn is None:
                self._conn = self.engine.connect().execution_options(isolation_level="AUTOCOMMIT")
            if self._held:
                self._conn.execute(text("SELECT 1"))  # the lock lives as long as this session
            else:
                self._held = bool(
                    self._conn.execute(
                        text("SELECT pg_try_advisory_lock(:key)"), {"key": self.key}
                    ).scalar()
                )
                if self._held:
                    log.info("this replica now runs the reconciler")
        except DBAPIError:
            if self._held:
                log.warning("lost the reconciler lock (database connection failed)")
            self._drop()
        return self._held

    def release(self) -> None:
        if self._conn is not None and self._held:
            # closing the connection releases it anyway
            with contextlib.suppress(DBAPIError):
                self._conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": self.key})
        self._drop()

    def _drop(self) -> None:
        if self._conn is not None:
            with contextlib.suppress(DBAPIError):
                self._conn.close()
        self._conn = None
        self._held = False
