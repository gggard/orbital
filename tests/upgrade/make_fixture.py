"""Build tests/fixtures/db/<version>.db: a backup of a real install of an
earlier release, for tests/test_db_upgrade.py.

    make db-fixture VERSION=v0.2.0

1. checks out the release tag in a temporary git worktree and installs that
   release's locked dependencies into its own virtualenv (uv sync --frozen);
2. starts the release's control plane (uvicorn, SQLite, auth off, the
   fixture encryption key) and seeds it through its API with
   seed_release.py, run with the release's own Python;
3. backs the database up *while it serves*, with the online-backup
   one-liner docs/ADMIN.md gives for releases that predate
   `python -m orbital.backup` - so every release fixture is also a test of
   that documented procedure;
4. writes <version>.db and <version>.json (what was seeded, for the test).

When cutting a release, build the new version's fixture from the release
commit (`make db-fixture VERSION=vX.Y.Z REF=HEAD`) and commit it before
tagging: the release workflow refuses a tag without it (docs/DEVELOPMENT.md,
"Releasing").
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "db"
KEY_FILE = FIXTURES / "encryption-key.txt"
SEED = Path(__file__).with_name("seed_release.py")

# docs/ADMIN.md, "Backup and restore" - releases before orbital.backup
LEGACY_BACKUP_ONELINER = (
    "import sqlite3, sys; src = sqlite3.connect(sys.argv[1]); "
    "dst = sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close()"
)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _run(cmd: list[str], **kw) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def build(version: str, ref: str | None = None, backend: str = "sqlite") -> None:
    """Fixture `version` from the code at `ref` (default: the version's tag;
    when cutting a release, the release commit before it is tagged), on
    `backend`: "sqlite", or "postgres" on the server ORBITAL_FIXTURE_POSTGRES_URL
    points at (e.g. `docker run -p 5432:5432 -e POSTGRES_HOST_AUTH_METHOD=trust
    postgres:16`, then postgresql+psycopg://postgres@127.0.0.1/postgres)."""
    key = KEY_FILE.read_text().strip()
    with tempfile.TemporaryDirectory(prefix=f"orbital-{version}-") as tmp:
        work = Path(tmp)
        tree = work / "tree"
        _run(["git", "-C", str(ROOT), "worktree", "add", "--detach", str(tree), ref or version])
        try:
            env = {
                k: v
                for k, v in os.environ.items()
                if not k.startswith(("VIRTUAL_ENV", "UV_PROJECT"))
            }
            _run(["uv", "sync", "--frozen", "--no-dev", "--project", str(tree)], env=env)
            python = str(tree / ".venv" / "bin" / "python")
            # httpx for the seed script; psycopg because releases up to
            # v0.2.0 didn't ship the PostgreSQL driver they documented
            _run(["uv", "pip", "install", "-p", python, "httpx", "psycopg[binary]"], env=env)

            with _database(backend, version, work) as (db_url, backup_to):
                port = _free_port()
                url = f"http://127.0.0.1:{port}"
                server_env = {
                    **env,
                    "ORBITAL_DATABASE_URL": db_url,
                    "ORBITAL_RECONCILER_ENABLED": "false",
                    "ORBITAL_UI_AUTH_ENABLED": "false",
                    "ORBITAL_SECRETS_ENCRYPTION_KEY": key,
                }
                log = (work / "server.log").open("w")
                server = subprocess.Popen(
                    [python, "-m", "uvicorn", "orbital.main:app", "--port", str(port)],
                    env=server_env, cwd=work, stdout=log, stderr=subprocess.STDOUT,
                )  # fmt: skip
                try:
                    _wait_healthy(url, server, work / "server.log")
                    expectations = work / "expectations.json"
                    _run([python, str(SEED), url, db_url, str(expectations)],
                         env=server_env, cwd=work)  # fmt: skip
                    backup = backup_to(python)  # while it serves, as documented
                finally:
                    server.terminate()
                    server.wait(10)
                    log.close()

            stem = version if backend == "sqlite" else f"{version}.postgres"
            suffix = ".db" if backend == "sqlite" else ".dump"
            FIXTURES.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(backup, FIXTURES / f"{stem}{suffix}")
            shutil.copyfile(expectations, FIXTURES / f"{stem}.json")
            print(f"wrote {FIXTURES / (stem + suffix)} and {stem}.json")
        finally:
            _run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(tree)])


@contextmanager
def _database(backend: str, version: str, work: Path):
    """(database URL, backup function) for a throwaway database."""
    if backend == "sqlite":
        db = work / "orbital.db"

        def sqlite_backup(python: str) -> Path:
            out = work / "backup.db"
            _run([python, "-c", LEGACY_BACKUP_ONELINER, str(db), str(out)], cwd=work)
            return out

        yield f"sqlite:///{db}", sqlite_backup
        return

    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    admin_url = os.environ.get("ORBITAL_FIXTURE_POSTGRES_URL")
    if not admin_url:
        sys.exit("ORBITAL_FIXTURE_POSTGRES_URL is required for --db postgres")
    name = "orbital_fixture_" + version.replace(".", "_").lstrip("v")
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    db_url = make_url(admin_url).set(database=name)

    def postgres_backup(_python: str) -> Path:
        out = work / "backup.dump"
        # docs/ADMIN.md, "Backup and restore" > PostgreSQL
        _run(["pg_dump", "--format=custom", "--no-owner", "--no-privileges",
              f"--file={out}", libpq_url(db_url)])  # fmt: skip
        return out

    try:
        yield db_url.render_as_string(hide_password=False), postgres_backup
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def libpq_url(url) -> str:
    """A SQLAlchemy URL (postgresql+psycopg://...) as libpq tools take it."""
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def _wait_healthy(url: str, proc: subprocess.Popen, log: Path) -> None:
    for _ in range(300):
        try:
            if httpx.get(f"{url}/healthz", timeout=1).status_code == 200:
                return
        except httpx.TransportError:
            pass
        if proc.poll() is not None:
            sys.exit(f"control plane exited:\n{log.read_text()}")
        time.sleep(0.1)
    sys.exit(f"control plane did not become healthy:\n{log.read_text()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build an upgrade-test fixture of a release.")
    parser.add_argument("version", help="the release, e.g. v0.2.0")
    parser.add_argument("ref", nargs="?", help="git ref to build it from (default: the tag)")
    parser.add_argument("--db", choices=["sqlite", "postgres"], default="sqlite")
    args = parser.parse_args()
    if not args.version.startswith("v"):
        parser.error("version must look like vX.Y.Z")
    build(args.version, args.ref, args.db)
