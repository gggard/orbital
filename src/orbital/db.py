import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings

log = logging.getLogger(__name__)

_engine = None
_SessionLocal: sessionmaker | None = None
_WriteSessionLocal: sessionmaker | None = None
# requests that only read: their session's transaction never takes SQLite's
# write lock up front (see _begin_immediate)
READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def init_engine(database_url: str | None = None):
    global _engine, _SessionLocal, _WriteSessionLocal
    url = database_url or get_settings().database_url
    from .backup import apply_staged_restore, resync_after_restore, sqlite_path

    path = sqlite_path(url)
    # a backup staged with `python -m orbital.backup stage` replaces the
    # database before anything opens it (docs/ADMIN.md, Backup and restore)
    restored = path is not None and apply_staged_restore(path)
    # timeout: how long SQLite waits for another connection's write lock (a
    # reconciler step holds it while it calls Kubernetes, which can take
    # seconds on a real cluster); the driver's default is 5 s
    connect_args = {"check_same_thread": False, "timeout": 30} if url.startswith("sqlite") else {}
    _engine = create_engine(url, connect_args=connect_args)
    if url.startswith("sqlite"):
        _begin_immediate(_engine)
    _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    _WriteSessionLocal = sessionmaker(
        bind=_engine.execution_options(orbital_writes=True), expire_on_commit=False
    )
    prepare_schema(_engine, key=get_settings().secrets_encryption_key)
    if restored:
        resync_after_restore(_engine)
    return _engine


def prepare_schema(engine, *, key: str | None) -> None:
    """Create missing tables and migrate, safely from several replicas at once."""
    from . import models

    with schema_lock(engine):
        models.Base.metadata.create_all(engine)
        migrate(engine, key=key)


# arbitrary, fixed; distinct from orbital.leader.RECONCILER_LOCK_KEY
SCHEMA_LOCK_KEY = 0x0B17A2


@contextmanager
def schema_lock(engine):
    """Serialize startup schema work across control-plane replicas: on
    PostgreSQL with several replicas, concurrent create_all/migrations race
    (duplicate CREATE TYPE/TABLE) and crash all but one. A session-level
    advisory lock on its own connection, so the schema work itself runs on
    ordinary connections and commits normally. No-op on SQLite (one replica)."""
    if engine.dialect.name != "postgresql":
        yield
        return
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("SELECT pg_advisory_lock(:key)"), {"key": SCHEMA_LOCK_KEY})
        try:
            yield
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": SCHEMA_LOCK_KEY})


def migrate(engine, *, key: str | None) -> None:
    """Bring a database created by an earlier release up to date (create_all
    only adds missing tables, never missing columns or data changes).
    Idempotent; tests/test_db_upgrade.py restores every release's backup and
    checks it ends up like a fresh install."""
    from . import models

    _create_enum_types(engine, models)
    _migrate_apps_table(engine, models)
    _migrate_builds_table(engine, models)
    _backfill_deployed_builds(engine)
    _migrate_enum_values(engine, models)
    if key:
        encrypt_legacy_secrets(engine, key)


def encrypt_legacy_secrets(engine, key: str) -> int:
    """Encrypt app secrets stored in plaintext by releases before secrets
    encryption (v0.1.0; issue #73 added encryption without migrating existing
    rows, so they failed to decrypt after an upgrade). A row that decrypts is
    left alone; a plaintext row is recognised by parsing as TOML (what the API
    always validated it as). Returns the number of rows encrypted."""
    import tomllib

    from cryptography.fernet import Fernet, InvalidToken

    fernet = Fernet(key)
    encrypted = 0
    with engine.begin() as conn:
        rows = conn.execute(
            text("SELECT id, slug, secrets_toml FROM apps WHERE secrets_toml IS NOT NULL")
        ).all()
        for app_id, slug, value in rows:
            try:
                fernet.decrypt(value.encode())
                continue
            except InvalidToken:
                pass
            try:
                tomllib.loads(value)
            except tomllib.TOMLDecodeError:
                # neither ours nor plaintext: most likely encrypted with a
                # different key - leave it for the operator (docs/ADMIN.md)
                log.error("app %s: secrets do not decrypt with the configured key", slug)
                continue
            conn.execute(
                text("UPDATE apps SET secrets_toml = :v WHERE id = :id"),
                {"v": fernet.encrypt(value.encode()).decode(), "id": app_id},
            )
            encrypted += 1
    if encrypted:
        log.warning(
            "encrypted the plaintext secrets of %d app(s) from an earlier release", encrypted
        )
    return encrypted


# Columns added to `apps` after its initial release, as (name, DDL type,
# SQL literal default). The DDL type carries its own DEFAULT for `ALTER
# TABLE ... ADD COLUMN` (postgres); the literal is used again for the
# SQLite rebuild path below, where a raw `INSERT SELECT` bypasses
# mapped_column's Python-side `default=` entirely (that's ORM-insert-time
# only, not a DDL-level DEFAULT) and would otherwise violate NOT NULL on
# any column not already present in the old table.
_COMMIT_SHA = "VARCHAR(40)"  # a full commit id
_APPS_NEW_COLUMNS = [
    ("app_type", "VARCHAR(20) NOT NULL DEFAULT 'streamlit'", "'streamlit'"),
    ("build_command", "VARCHAR(500)", None),
    ("output_dir", "VARCHAR(500) NOT NULL DEFAULT '.'", "'.'"),
    ("tags", "JSON NOT NULL DEFAULT '[]'", "'[]'"),
    ("last_scan_id", "VARCHAR(12)", None),
    ("scan_requested_at", "DATETIME", None),
    ("requested_by", "VARCHAR(255)", None),
    ("webhook_secret", "TEXT", None),
    # git_credentials exists by then: create_all runs before migrate()
    ("git_credential_id", "VARCHAR(12) REFERENCES git_credentials (id)", None),
    ("storage_size", "VARCHAR(20)", None),
    ("start_command", "VARCHAR(500)", None),
    ("health_path", "VARCHAR(200)", None),
    ("pinned_commit", _COMMIT_SHA, None),
    # issue #399. A None DDL type: the model column's, compiled for the
    # database (an enum is a PostgreSQL type, created by _create_enum_types)
    ("deploy_trigger", None, None),
    ("deployed_build_id", "VARCHAR(12)", None),
    ("deployed_commit", _COMMIT_SHA, None),
    ("deployed_at", None, None),
    ("last_webhook_at", None, None),
    ("last_webhook_outcome", None, None),
    ("last_webhook_commit", _COMMIT_SHA, None),
    ("last_poll_error", "TEXT", None),
]
# Columns that used to be NOT NULL (streamlit-only fields, now optional so
# static apps can leave them unset).
_APPS_NOW_NULLABLE = ("main_file", "python_version")


def _migrate_apps_table(engine, models) -> None:
    """Idempotently bring an existing `apps` table up to date with the
    current model. Safe to call on every startup: each check is a no-op if
    already applied.
    """
    inspector = inspect(engine)
    if "apps" not in inspector.get_table_names():
        return  # fresh DB - create_all just built the current schema

    columns = {col["name"]: col for col in inspector.get_columns("apps")}
    missing = [(name, ddl) for name, ddl, _ in _APPS_NEW_COLUMNS if name not in columns]
    still_not_null = [
        name for name in _APPS_NOW_NULLABLE if not columns.get(name, {}).get("nullable", True)
    ]
    # `apps_old` left over means a previous SQLite rebuild attempt got partway
    # through (see _sqlite_rebuild_apps_table) - must finish/redo it even if
    # `apps` itself now looks complete, since the row copy may never have run.
    stale_rebuild = "apps_old" in inspector.get_table_names()
    if not missing and not still_not_null and not stale_rebuild:
        return

    if engine.dialect.name == "sqlite":
        # SQLite has no ALTER COLUMN to add/drop NOT NULL, so rebuild the
        # table against the current model definition and copy the data over.
        _sqlite_rebuild_apps_table(engine, models)
        return

    with engine.begin() as conn:
        for name, ddl in missing:
            ddl = ddl or _column_ddl(engine, models.App, name)
            conn.execute(text(f"ALTER TABLE apps ADD COLUMN {name} {ddl}"))
        for name in still_not_null:
            conn.execute(text(f"ALTER TABLE apps ALTER COLUMN {name} DROP NOT NULL"))


def _column_ddl(engine, model, name: str) -> str:
    """The DDL type of a model column, for `ALTER TABLE ... ADD COLUMN`."""
    return model.__table__.c[name].type.compile(dialect=engine.dialect)


# Enum columns added to existing tables, as (model, column): on PostgreSQL,
# their types must exist before the columns are added (create_all only
# creates the types of the tables it creates).
_ADDED_ENUM_COLUMNS = (
    ("App", "deploy_trigger"),
    ("App", "last_webhook_outcome"),
    ("Build", "trigger"),
)


def _create_enum_types(engine, models) -> None:
    """Create the PostgreSQL types of enum columns added after their table's
    first release (issue #399: App.deploy_trigger and Build.trigger share
    one, App.last_webhook_outcome). SQLite stores enums as strings."""
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        for model, name in _ADDED_ENUM_COLUMNS:
            getattr(models, model).__table__.c[name].type.create(conn, checkfirst=True)


# Columns added to `builds` after its initial release, all nullable: a plain
# ADD COLUMN on both databases, with the model's type.
_BUILDS_NEW_COLUMNS = ("repo_url", "commit_message", "commit_author", "trigger", "requested_by")


def _migrate_builds_table(engine, models) -> None:
    """Add the columns new to `builds`. builds.repo_url (issue #384) is the
    repository a build fetched: before it, an app's repository couldn't
    change, so an earlier build fetched the app's repository, which fills
    the column in. The commit's message and author, and what triggered the
    build (issue #399), stay unknown for earlier builds."""
    inspector = inspect(engine)
    if "builds" not in inspector.get_table_names():
        return
    existing = {col["name"] for col in inspector.get_columns("builds")}
    missing = [name for name in _BUILDS_NEW_COLUMNS if name not in existing]
    if not missing:
        return
    with engine.begin() as conn:
        for name in missing:
            # quoted: "trigger" is an SQL keyword (names from the model only)
            ddl = _column_ddl(engine, models.Build, name)
            conn.execute(text(f'ALTER TABLE builds ADD COLUMN "{name}" {ddl}'))
        if "repo_url" in missing:
            conn.execute(
                text(
                    "UPDATE builds SET repo_url = "
                    "(SELECT apps.repo_url FROM apps WHERE apps.id = builds.app_id) "
                    "WHERE repo_url IS NULL"
                )
            )


def _backfill_deployed_builds(engine) -> None:
    """apps.deployed_build_id, deployed_commit and deployed_at (issue #399)
    for apps deployed before them: the latest build whose image the app
    runs, and when that build finished (when a rollback was applied wasn't
    recorded). Only fills rows that lack them: a no-op once done."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE apps SET deployed_build_id = (SELECT b.id FROM builds b "
                "WHERE b.app_id = apps.id AND b.image = apps.current_image "
                "ORDER BY b.created_at DESC LIMIT 1) "
                "WHERE deployed_build_id IS NULL AND current_image IS NOT NULL"
            )
        )
        conn.execute(
            text(
                "UPDATE apps SET "
                "deployed_commit = (SELECT b.commit_sha FROM builds b "
                "WHERE b.id = apps.deployed_build_id), "
                "deployed_at = (SELECT b.finished_at FROM builds b "
                "WHERE b.id = apps.deployed_build_id) "
                "WHERE deployed_build_id IS NOT NULL AND deployed_at IS NULL "
                "AND deployed_commit IS NULL"
            )
        )


def _migrate_enum_values(engine, models) -> None:
    """Add the values new to an enum to its PostgreSQL type (create_all only
    creates missing types): AppType.python (issue #361),
    PendingAction.rollback (issue #355), and values added later to the
    enums of issue #399. SQLite stores enums
    as plain strings, with no list of values to update. ADD VALUE runs
    outside a transaction: a value added in one can't be used before it
    commits."""
    if engine.dialect.name != "postgresql":
        return
    apps = models.App.__table__.c
    # (Build.trigger has App.deploy_trigger's type)
    for column in (apps.app_type, apps.pending_action, apps.deploy_trigger,
                   apps.last_webhook_outcome):  # fmt: skip
        enum_type = column.type
        with engine.connect() as conn:
            existing = set(
                conn.execute(
                    text(
                        "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                        "WHERE t.typname = :name"
                    ),
                    {"name": enum_type.name},
                ).scalars()
            )
        if not existing:
            continue  # not a native enum here (a column added as VARCHAR)
        missing = [value for value in enum_type.enums if value not in existing]
        if not missing:
            continue
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            for value in missing:
                # names from the model, never from user input
                conn.execute(text(f"ALTER TYPE {enum_type.name} ADD VALUE IF NOT EXISTS '{value}'"))


def _sqlite_rebuild_apps_table(engine, models) -> None:
    """Rebuild `apps` against the current model, preserving data.

    SQLite has no ALTER COLUMN, so this renames the live table out of the
    way, recreates `apps` from the current model, copies the data across,
    then drops the renamed original.

    Every statement here is its own SQLite autocommit - Python's sqlite3
    driver commits each DDL statement individually, so `engine.begin()`
    does NOT make this sequence atomic; a failure partway through (e.g. an
    index name collision) can leave both `apps_old` and a partial `apps`
    behind. So this function re-derives everything from live introspection
    rather than trusting arguments computed before a possible earlier
    failure, and is safe to simply call again: if `apps_old` already exists,
    that's the authoritative last-known-good data, and any partial `apps`
    from an earlier attempt is discarded and redone.
    """
    apps_table = models.App.__table__
    inspector = inspect(engine)
    tables = inspector.get_table_names()

    if "apps_old" not in tables:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE apps RENAME TO apps_old"))
    elif "apps" in tables:
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE apps"))

    old_columns = [c["name"] for c in inspect(engine).get_columns("apps_old")]
    common = [c for c in old_columns if c in apps_table.columns]
    # Columns new to this table that aren't in the old data need an explicit
    # literal in the SELECT list (see _APPS_NEW_COLUMNS docstring above) -
    # nullable ones (build_command) are fine left out entirely (-> NULL).
    extra = [
        (name, literal)
        for name, _, literal in _APPS_NEW_COLUMNS
        if name not in common and literal is not None
    ]
    insert_cols = ", ".join([*common, *(name for name, _ in extra)])
    select_cols = ", ".join([*common, *(literal for _, literal in extra)])

    with engine.begin() as conn:
        # SQLite's index namespace is database-wide, not per-table: renaming
        # apps -> apps_old does NOT rename the indexes defined on it (e.g.
        # the unique index on slug), so they must be dropped before the new
        # `apps` table - which defines the same index names - can be created.
        stale_indexes = (
            conn.execute(
                text(
                    "SELECT name FROM sqlite_master "
                    "WHERE type='index' AND tbl_name='apps_old' AND sql IS NOT NULL"
                )
            )
            .scalars()
            .all()
        )
        for name in stale_indexes:
            conn.execute(text(f"DROP INDEX {name}"))
        apps_table.create(conn)
        conn.execute(text(f"INSERT INTO apps ({insert_cols}) SELECT {select_cols} FROM apps_old"))
        conn.execute(text("DROP TABLE apps_old"))


def _begin_immediate(engine) -> None:
    """On SQLite, a session that will write (session_scope(write=True)) takes
    the write lock when its transaction begins. With the driver's default
    deferred BEGIN, a transaction that reads and then writes (an API change,
    a reconciler step) fails at once with `database is locked` when another
    connection wrote in between - no busy timeout applies to that upgrade
    (tests/test_concurrency.py).

    Read-only sessions keep a deferred BEGIN: they are never blocked by a
    writer's lock, only for the moment it commits. Taking the write lock for
    them too made every GET wait behind a reconciler step - a step deleting
    an app on a real cluster held it past the busy timeout, and the CLI's
    `apps delete --wait` polling got a 500 (found by the cluster e2e job;
    tests/test_sqlite_locking.py)."""

    @event.listens_for(engine, "connect")
    def _no_driver_begin(dbapi_connection, _record):
        dbapi_connection.isolation_level = None  # SQLAlchemy emits BEGIN itself

    @event.listens_for(engine, "begin")
    def _begin(conn):
        writes = conn.get_execution_options().get("orbital_writes", False)
        conn.exec_driver_sql("BEGIN IMMEDIATE" if writes else "BEGIN")


def get_engine():
    if _engine is None:
        init_engine()
    assert _engine is not None
    return _engine


@contextmanager
def session_scope(*, write: bool = False) -> Iterator[Session]:
    """A session committed on exit. write=True for one that will write: on
    SQLite it takes the write lock when it begins (see _begin_immediate)."""
    if _SessionLocal is None or _WriteSessionLocal is None:
        init_engine()
    factory = _WriteSessionLocal if write else _SessionLocal
    assert factory is not None
    session: Session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db(request: Request) -> Iterator[Session]:
    """FastAPI dependency. Always declare it with `scope="function"`: FastAPI's
    default ("request") runs this commit *after* the response is sent, so a
    client could get a 201 and its next request (on another connection or
    replica) still not see the row - found by the PostgreSQL e2e job.
    tests/test_api.py checks every route uses it that way.

    A GET reads (any write it makes is incidental, like an activity
    timestamp); other methods change things and get a writing session."""
    with session_scope(write=request.method not in READ_METHODS) as session:
        yield session


# The one place routes get their session from. scope="function": commit
# before the response is sent (see get_db). FastAPI added the parameter in
# 0.120; static analyzers with older stubs don't know it yet.
DbSession = Annotated[Session, Depends(get_db, scope="function")]  # NOSONAR
