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

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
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


def build(version: str, ref: str | None = None) -> None:
    """Fixture `version` from the code at `ref` (default: the version's tag;
    when cutting a release, the release commit before it is tagged)."""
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
            }  # noqa: E501
            _run(["uv", "sync", "--frozen", "--no-dev", "--project", str(tree)], env=env)
            python = str(tree / ".venv" / "bin" / "python")
            _run(["uv", "pip", "install", "-p", python, "httpx"], env=env)

            db = work / "orbital.db"
            port = _free_port()
            url = f"http://127.0.0.1:{port}"
            server_env = {
                **env,
                "ORBITAL_DATABASE_URL": f"sqlite:///{db}",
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
                _run([python, str(SEED), url, f"sqlite:///{db}", str(expectations)],
                     env=server_env, cwd=work)  # fmt: skip
                backup = work / "backup.db"
                _run([python, "-c", LEGACY_BACKUP_ONELINER, str(db), str(backup)], cwd=work)
            finally:
                server.terminate()
                server.wait(10)
                log.close()

            FIXTURES.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(backup, FIXTURES / f"{version}.db")
            shutil.copyfile(expectations, FIXTURES / f"{version}.json")
            print(f"wrote {FIXTURES / f'{version}.db'} and .json")
        finally:
            _run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(tree)])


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
    if len(sys.argv) not in (2, 3) or not sys.argv[1].startswith("v"):
        sys.exit("usage: make_fixture.py vX.Y.Z [git-ref]")
    build(*sys.argv[1:])
