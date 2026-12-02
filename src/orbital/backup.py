"""Back up and restore the control plane's SQLite database.

Run inside the control-plane container (docs/ADMIN.md, "Backup and
restore"):

    python -m orbital.backup create - > orbital.db       # consistent online copy
    python -m orbital.backup verify orbital.db           # check a copy, offline
    python -m orbital.backup stage - < orbital.db        # restore on next start
    python -m orbital.backup resync                      # after a pg_restore

- `create` uses SQLite's online backup API: a consistent snapshot taken while
  the control plane keeps serving. A manifest (Orbital version, row counts,
  checksum, key fingerprint) goes to stderr, or next to the file.
- `verify` checks a backup without touching the live database: integrity,
  migration to this version (on a temporary copy), row counts, and that the
  configured encryption key decrypts the stored app secrets.
- `stage` verifies a backup, then places it next to the live database as
  `<db>.restore`. At the next start the control plane swaps it in
  (`apply_staged_restore`, called by db.init_engine) and keeps the previous
  database as `<db>.pre-restore-<timestamp>`, so a restore can be undone.

PostgreSQL deployments use pg_dump / pg_restore instead (docs/ADMIN.md),
then `resync`: a restore done outside the control plane doesn't trigger the
re-apply that a staged SQLite restore does at startup.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import BinaryIO

log = logging.getLogger(__name__)

RESTORE_SUFFIX = ".restore"
PRE_RESTORE_SUFFIX = ".pre-restore-"
REJECTED_SUFFIX = ".restore-rejected"
# SQLite's side files: they belong to the database file they sit next to
_SIDE_FILES = ("-journal", "-wal", "-shm")


class BackupError(Exception):
    """A backup or restore step failed; the live database was not changed."""


def sqlite_path(database_url: str) -> Path | None:
    """The file behind a sqlite:/// URL; None for other databases or :memory:."""
    for prefix in ("sqlite:///", "sqlite+pysqlite:///"):
        if database_url.startswith(prefix):
            path = database_url.removeprefix(prefix).split("?", 1)[0]
            return None if path in ("", ":memory:") else Path(path)
    return None


def _readonly(path: Path) -> sqlite3.Connection:
    """Open a database file read-only. The path is percent-encoded into the
    URI, so characters such as `?` or `#` in it can't add URI parameters
    (e.g. override mode=ro)."""
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def key_fingerprint(key: str) -> str:
    """Identifies which encryption key a backup needs, without revealing it."""
    return "sha256:" + hashlib.sha256(key.encode()).hexdigest()[:16]


def _version() -> str:
    try:
        return metadata.version("orbital")
    except metadata.PackageNotFoundError:  # pragma: no cover - source checkout
        return "unknown"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _row_counts(path: Path) -> dict[str, int]:
    conn = _readonly(path)
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        return {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
    finally:
        conn.close()


def _integrity_check(path: Path) -> None:
    try:
        conn = _readonly(path)
        try:
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
            has_apps = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='apps'"
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.DatabaseError as e:
        raise BackupError(f"{path} is not a SQLite database: {e}") from e
    if result != "ok":
        raise BackupError(f"{path} failed the SQLite integrity check: {result}")
    if not has_apps:
        raise BackupError(f"{path} is not an Orbital database (no apps table)")


@dataclass
class Manifest:
    orbital_version: str
    created_at: str
    sha256: str
    size_bytes: int
    rows: dict[str, int]
    key_fingerprint: str | None = None


def create(db_path: Path, out_path: Path, *, key: str | None = None) -> Manifest:
    """A consistent copy of the live database at `out_path` (online: the
    control plane can keep serving), and its manifest."""
    if not db_path.exists():
        raise BackupError(f"no database at {db_path}")
    out_path = out_path.resolve()
    if out_path == db_path.resolve() or out_path.name.startswith(db_path.name + "-"):
        raise BackupError(f"refusing to write the backup over the live database ({out_path})")
    if out_path.exists():
        raise BackupError(f"{out_path} already exists: choose a new file name")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".partial")
    src = _readonly(db_path)
    dst = sqlite3.connect(tmp)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    tmp.replace(out_path)
    return Manifest(
        orbital_version=_version(),
        created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        sha256=_sha256(out_path),
        size_bytes=out_path.stat().st_size,
        rows=_row_counts(out_path),
        key_fingerprint=key_fingerprint(key) if key else None,
    )


@dataclass
class Report:
    rows: dict[str, int]
    secrets_checked: int
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def verify(backup_path: Path, *, key: str | None) -> Report:
    """Check a backup without touching the live database: SQLite integrity,
    migration to this version (on a temporary copy), and - given the
    encryption key - that every app's secrets decrypt."""
    from cryptography.fernet import Fernet, InvalidToken
    from sqlalchemy import create_engine, text

    from . import db, models

    _integrity_check(backup_path)
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "verify.db"
        shutil.copyfile(backup_path, copy)
        url = f"sqlite:///{copy}"
        before = _row_counts(copy)
        engine = create_engine(url)
        try:
            models.Base.metadata.create_all(engine)
            db.migrate(engine, key=key)  # as the control plane will at startup
        except Exception as e:  # noqa: BLE001 - reported, the live DB is untouched
            engine.dispose()
            raise BackupError(f"{backup_path} could not be migrated to this version: {e}") from e
        problems = []
        checked = 0
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT slug, secrets_toml FROM apps WHERE secrets_toml IS NOT NULL")
            ).all()
            # git credentials (issue #356) are encrypted with the same key
            credentials = conn.execute(text("SELECT name, secret FROM git_credentials")).all()
        engine.dispose()
        encrypted = [(f"app {slug}: secrets do", value) for slug, value in rows] + [
            (f"git credential {name} does", value) for name, value in credentials
        ]
        if key is None:
            if encrypted:
                problems.append(
                    f"{len(rows)} app(s) store secrets and {len(credentials)} git "
                    "credential(s) are stored, but no encryption key was given: "
                    "set ORBITAL_SECRETS_ENCRYPTION_KEY to check them"
                )
        else:
            fernet = Fernet(key)
            for what, ciphertext in encrypted:
                try:
                    fernet.decrypt(ciphertext.encode())
                    checked += 1
                except InvalidToken:
                    problems.append(f"{what} not decrypt with this key")
        after = _row_counts(copy)
        lost = {t: n for t, n in before.items() if after.get(t, 0) < n and t != "apps_old"}
        if lost:
            problems.append(f"rows lost while migrating: {lost}")
        return Report(rows=after, secrets_checked=checked, problems=problems)


def stage(backup_path: Path, db_path: Path, *, key: str | None) -> Report:
    """Verify `backup_path`, then place it as `<db>.restore` for the next start."""
    report = verify(backup_path, key=key)
    if not report.ok:
        raise BackupError("backup rejected: " + "; ".join(report.problems))
    target = restore_path(db_path)
    tmp = target.with_name(target.name + ".partial")
    shutil.copyfile(backup_path, tmp)
    tmp.replace(target)  # atomic: a half-written file is never picked up
    return report


def restore_path(db_path: Path) -> Path:
    return db_path.with_name(db_path.name + RESTORE_SUFFIX)


def _move_with_side_files(src: Path, dst: Path) -> None:
    src.replace(dst)
    for suffix in _SIDE_FILES:
        side = src.with_name(src.name + suffix)
        if side.exists():
            side.replace(dst.with_name(dst.name + suffix))


def _utcnow() -> datetime:
    return datetime.now(UTC)


def apply_staged_restore(db_path: Path, *, now: Callable[[], datetime] = _utcnow) -> bool:
    """Swap a staged `<db>.restore` in place of the live database, before
    anything opens it; the previous database is kept as
    `<db>.pre-restore-<timestamp>`. Returns whether a restore happened.

    Safe to rerun after a crash at any step: the staged file is only renamed
    into place after the previous database was moved aside, and a missing
    live database just means that step already happened.
    """
    staged = restore_path(db_path)
    if not staged.exists():
        return False
    try:
        _integrity_check(staged)
    except BackupError as e:
        rejected = db_path.with_name(db_path.name + REJECTED_SUFFIX)
        staged.replace(rejected)
        log.error("staged restore rejected, keeping the current database: %s", e)
        return False
    kept = None
    if db_path.exists():
        kept = db_path.with_name(
            db_path.name + PRE_RESTORE_SUFFIX + now().strftime("%Y%m%dT%H%M%SZ")
        )
        _move_with_side_files(db_path, kept)
    staged.replace(db_path)
    log.warning("restored the database from a staged backup; previous one kept at %s", kept)
    return True


def resync_after_restore(engine) -> int:
    """After a restore the cluster still runs the pre-restore workloads: an
    app deleted since the backup has none, and every app's Secret may hold
    newer secrets than the restored database. Have the reconciler re-apply
    every app that has an image from the restored records (the secrets-
    changed path: no rebuild). Apps created since the backup are removed by
    its orphan sweep. Returns the number of apps queued."""
    from sqlalchemy import text

    with engine.begin() as conn:
        result = conn.execute(
            text("UPDATE apps SET secrets_dirty = :dirty WHERE current_image IS NOT NULL"),
            {"dirty": True},  # a bound bool: PostgreSQL rejects 1 for a boolean
        )
    return result.rowcount


# -- command line ---------------------------------------------------------------------


def _settings_db_path() -> Path:
    from .config import get_settings

    url = get_settings().database_url
    path = sqlite_path(url)
    if path is None:
        raise BackupError(
            "the database is not SQLite: back it up with your database's own tools "
            "(PostgreSQL: pg_dump), see docs/ADMIN.md"
        )
    return path


def _resync() -> int:
    from sqlalchemy import create_engine

    from .config import get_settings

    engine = create_engine(get_settings().database_url)
    try:
        queued = resync_after_restore(engine)
    finally:
        engine.dispose()
    print(f"{queued} app(s) queued to be re-applied by the reconciler", file=sys.stderr)
    return 0


def _key_from_env() -> str | None:
    return os.environ.get("ORBITAL_SECRETS_ENCRYPTION_KEY") or None


def _read_input(arg: str, stdin: BinaryIO, tmpdir: str) -> Path:
    if arg != "-":
        return Path(arg)
    path = Path(tmpdir) / "input.db"
    with path.open("wb") as f:
        shutil.copyfileobj(stdin, f)
    return path


def main(argv: list[str] | None = None, *, stdin: BinaryIO | None = None,
         stdout: BinaryIO | None = None) -> int:  # fmt: skip
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer
    parser = argparse.ArgumentParser(
        prog="python -m orbital.backup",
        description="Back up and restore the control plane's SQLite database.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create", help="write a consistent copy of the live database")
    p.add_argument("out", help="output file, or '-' for stdout (manifest goes to stderr)")
    p = sub.add_parser("verify", help="check a backup without touching the live database")
    p.add_argument("backup", help="backup file, or '-' for stdin")
    p = sub.add_parser("stage", help="verify a backup and restore it on the next start")
    p.add_argument("backup", help="backup file, or '-' for stdin")
    sub.add_parser(
        "resync",
        help="after restoring the database outside the control plane (pg_restore): "
        "re-apply every deployed app from the restored records",
    )
    args = parser.parse_args(argv)
    if args.command == "resync":
        return _resync()

    try:
        with tempfile.TemporaryDirectory() as tmp:
            if args.command == "create":
                db_path = _settings_db_path()
                out = Path(tmp) / "backup.db" if args.out == "-" else Path(args.out)
                manifest = create(db_path, out, key=_key_from_env())
                text = json.dumps(asdict(manifest), indent=2)
                if args.out == "-":
                    with out.open("rb") as f:
                        shutil.copyfileobj(f, stdout)
                    stdout.flush()
                    print(text, file=sys.stderr)
                else:
                    out.with_name(out.name + ".json").write_text(text + "\n")
                    print(text)
            else:
                backup = _read_input(args.backup, stdin, tmp)
                if args.command == "verify":
                    report = verify(backup, key=_key_from_env())
                else:
                    db_path = _settings_db_path()
                    report = stage(backup, db_path, key=_key_from_env())
                print(json.dumps({**asdict(report), "ok": report.ok}, indent=2), file=sys.stderr)
                if args.command == "stage":
                    print(
                        f"staged at {restore_path(db_path)}: restart the control plane to "
                        "restore (kubectl -n <namespace> rollout restart "
                        "deploy/orbital-control-plane)",
                        file=sys.stderr,
                    )
                return 0 if report.ok else 1
    except BackupError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
