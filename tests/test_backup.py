"""orbital.backup: create / verify / stage, and the restore swap at startup."""

from __future__ import annotations

import io
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from orbital import backup
from orbital.config import get_settings

KEY = Fernet.generate_key().decode()
SECRETS = 'TOKEN = "abc"\n'


@pytest.fixture
def live(tmp_path, monkeypatch) -> Path:
    """A live control-plane database with two apps, one with secrets."""
    db_path = tmp_path / "data" / "orbital.db"
    db_path.parent.mkdir()
    url = f"sqlite:///{db_path}"
    monkeypatch.setenv("ORBITAL_DATABASE_URL", url)
    monkeypatch.setenv("ORBITAL_SECRETS_ENCRYPTION_KEY", KEY)
    get_settings.cache_clear()
    from orbital import db
    from orbital.models import App

    db.init_engine(url)
    with db.session_scope() as s:
        s.add(App(id="a1", slug="one", repo_url="https://x/y",
                  secrets_toml=Fernet(KEY).encrypt(SECRETS.encode()).decode()))  # fmt: skip
        s.add(App(id="a2", slug="two", repo_url="https://x/z"))
    yield db_path
    get_settings.cache_clear()


def _slugs(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return [r[0] for r in conn.execute("SELECT slug FROM apps ORDER BY slug")]
    finally:
        conn.close()


def test_sqlite_path():
    assert backup.sqlite_path("sqlite:////data/orbital.db") == Path("/data/orbital.db")
    assert backup.sqlite_path("sqlite:///./orbital.db") == Path("./orbital.db")
    assert backup.sqlite_path("sqlite:///:memory:") is None
    assert backup.sqlite_path("postgresql://db/orbital") is None


def test_create_is_a_consistent_copy_with_a_manifest(live, tmp_path):
    out = tmp_path / "backups" / "b.db"
    manifest = backup.create(live, out, key=KEY)
    assert _slugs(out) == ["one", "two"]
    assert manifest.rows["apps"] == 2
    assert manifest.sha256.startswith("sha256:") and manifest.size_bytes == out.stat().st_size
    assert manifest.key_fingerprint == backup.key_fingerprint(KEY)
    assert KEY not in json.dumps(manifest.__dict__)  # identifies the key, never reveals it


def test_create_never_overwrites(live, tmp_path):
    with pytest.raises(backup.BackupError, match="live database"):
        backup.create(live, live)
    with pytest.raises(backup.BackupError, match="live database"):
        backup.create(live, live.with_name("orbital.db-wal"))
    existing = tmp_path / "taken.db"
    existing.write_bytes(b"keep me")
    with pytest.raises(backup.BackupError, match="already exists"):
        backup.create(live, existing)
    assert existing.read_bytes() == b"keep me"


def test_paths_cannot_inject_sqlite_uri_parameters(live, tmp_path):
    """`?`/`#` in a file name are encoded, not read as URI parameters."""
    odd = tmp_path / "back?mode=rwc#x.db"
    backup.create(live, odd)
    assert odd.exists() and _slugs(odd) == ["one", "two"]
    assert backup.verify(odd, key=KEY).ok


def test_create_needs_a_database(tmp_path):
    with pytest.raises(backup.BackupError, match="no database"):
        backup.create(tmp_path / "missing.db", tmp_path / "b.db")


def test_verify_checks_migration_and_secrets(live, tmp_path):
    out = tmp_path / "b.db"
    backup.create(live, out)
    report = backup.verify(out, key=KEY)
    assert report.ok and report.secrets_checked == 1 and report.rows["apps"] == 2

    wrong = backup.verify(out, key=Fernet.generate_key().decode())
    assert not wrong.ok and "do not decrypt" in wrong.problems[0]
    keyless = backup.verify(out, key=None)
    assert not keyless.ok and "no encryption key" in keyless.problems[0]


def test_verify_checks_git_credentials_decrypt(live, tmp_path):
    """Git credentials (issue #356) are encrypted with the same key."""
    from orbital import db
    from orbital.models import GitCredential, GitCredentialKind, GitCredentialScope

    with db.session_scope(write=True) as s:
        s.add(GitCredential(name="gh", kind=GitCredentialKind.https_token, host="github.com",
                            scope=GitCredentialScope.app, created_by="a",
                            secret=Fernet(KEY).encrypt(b"ghp_token").decode()))  # fmt: skip
    out = tmp_path / "b.db"
    backup.create(live, out)
    report = backup.verify(out, key=KEY)
    assert report.ok and report.secrets_checked == 2 and report.rows["git_credentials"] == 1

    wrong = backup.verify(out, key=Fernet.generate_key().decode())
    assert "git credential gh does not decrypt with this key" in wrong.problems
    keyless = backup.verify(out, key=None)
    assert "1 git credential(s) are stored" in keyless.problems[0]


def test_verify_rejects_what_is_not_an_orbital_database(tmp_path):
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not a database at all" * 100)
    with pytest.raises(backup.BackupError, match="not a SQLite database"):
        backup.verify(junk, key=KEY)
    other = tmp_path / "other.db"
    sqlite3.connect(other).execute("CREATE TABLE t (x)").connection.close()
    with pytest.raises(backup.BackupError, match="not an Orbital database"):
        backup.verify(other, key=KEY)


def test_stage_then_startup_restores_and_keeps_the_previous_database(live, tmp_path):
    out = tmp_path / "b.db"
    backup.create(live, out)
    conn = sqlite3.connect(live)  # a change made after the backup...
    conn.execute("DELETE FROM apps WHERE slug = 'two'")
    conn.commit()
    conn.close()

    backup.stage(out, live, key=KEY)
    assert backup.restore_path(live).exists()
    from orbital import db

    db.init_engine(f"sqlite:///{live}")  # what a restart does
    assert _slugs(live) == ["one", "two"]  # ...is undone by the restore
    assert not backup.restore_path(live).exists()
    kept = list(live.parent.glob("orbital.db.pre-restore-*"))
    assert len(kept) == 1 and _slugs(kept[0]) == ["one"]  # and can be undone


def test_a_restore_has_the_reconciler_reapply_every_deployed_app(live, tmp_path):
    """The cluster still runs pre-restore workloads (an app deleted since has
    none, Secrets may be newer): apps with an image are re-applied from the
    restored records, without a rebuild."""
    conn = sqlite3.connect(live)
    conn.execute("UPDATE apps SET current_image = 'img:1', state = 'running' WHERE slug = 'one'")
    conn.commit()
    conn.close()
    out = tmp_path / "b.db"
    backup.create(live, out)
    backup.stage(out, live, key=KEY)
    from orbital import db

    db.init_engine(f"sqlite:///{live}")
    conn = sqlite3.connect(live)
    dirty = dict(conn.execute("SELECT slug, secrets_dirty FROM apps").fetchall())
    conn.close()
    assert dirty == {"one": 1, "two": 0}  # "two" was never deployed: nothing to apply
    db.init_engine(f"sqlite:///{live}")  # a plain restart queues nothing more


def test_stage_refuses_a_bad_backup_and_stages_nothing(live, tmp_path):
    out = tmp_path / "b.db"
    backup.create(live, out)
    with pytest.raises(backup.BackupError, match="rejected"):
        backup.stage(out, live, key=Fernet.generate_key().decode())
    assert not backup.restore_path(live).exists()


def test_apply_moves_side_files_with_the_database(tmp_path):
    live, staged = tmp_path / "orbital.db", tmp_path / "orbital.db.restore"
    for path in (live, staged):
        sqlite3.connect(path).execute("CREATE TABLE apps (slug)").connection.close()
    (tmp_path / "orbital.db-wal").write_bytes(b"wal")
    when = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert backup.apply_staged_restore(live, now=lambda: when) is True
    assert (tmp_path / "orbital.db.pre-restore-20260102T030405Z").exists()
    assert (tmp_path / "orbital.db.pre-restore-20260102T030405Z-wal").read_bytes() == b"wal"
    assert not (tmp_path / "orbital.db-wal").exists() and live.exists()


def test_apply_without_a_staged_file_does_nothing(tmp_path):
    assert backup.apply_staged_restore(tmp_path / "orbital.db") is False


def test_apply_after_a_crash_between_the_two_renames(tmp_path):
    """The live database was moved aside, then the process died: the next
    start finishes the restore."""
    staged = tmp_path / "orbital.db.restore"
    sqlite3.connect(staged).execute("CREATE TABLE apps (slug)").connection.close()
    assert backup.apply_staged_restore(tmp_path / "orbital.db") is True  # nothing to keep
    assert not list(tmp_path.glob("*.pre-restore-*"))
    assert (tmp_path / "orbital.db").exists() and not staged.exists()


def test_a_corrupt_staged_file_is_set_aside_and_the_database_kept(tmp_path):
    live = tmp_path / "orbital.db"
    sqlite3.connect(live).execute("CREATE TABLE apps (slug)").connection.close()
    (tmp_path / "orbital.db.restore").write_bytes(b"garbage" * 100)
    assert backup.apply_staged_restore(live) is False
    assert (tmp_path / "orbital.db.restore-rejected").exists()
    assert sqlite3.connect(live).execute("SELECT count(*) FROM apps").fetchone() == (0,)


# -- command line ---------------------------------------------------------------------


def test_cli_create_to_stdout_verify_and_stage(live, tmp_path, capsys):
    out = io.BytesIO()
    assert backup.main(["create", "-"], stdout=out) == 0
    manifest = json.loads(capsys.readouterr().err)
    assert manifest["rows"]["apps"] == 2
    data = out.getvalue()
    assert data.startswith(b"SQLite format 3")

    file = tmp_path / "b.db"
    file.write_bytes(data)
    assert backup.main(["verify", str(file)]) == 0
    assert json.loads(capsys.readouterr().err)["ok"] is True

    assert backup.main(["stage", "-"], stdin=io.BytesIO(data)) == 0
    assert "rollout restart" in capsys.readouterr().err
    assert backup.restore_path(live).exists()


def test_cli_create_to_a_file_writes_the_manifest_next_to_it(live, tmp_path, capsys):
    out = tmp_path / "nightly" / "orbital.db"
    assert backup.main(["create", str(out)]) == 0
    assert json.loads(out.with_name("orbital.db.json").read_text())["rows"]["apps"] == 2


def test_cli_reports_failures(live, tmp_path, capsys, monkeypatch):
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"x" * 100)
    assert backup.main(["verify", str(junk)]) == 1
    assert "error:" in capsys.readouterr().err

    good = tmp_path / "b.db"
    backup.create(live, good)
    monkeypatch.setenv("ORBITAL_SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    assert backup.main(["verify", str(good)]) == 1
    assert json.loads(capsys.readouterr().err)["ok"] is False

    monkeypatch.setenv("ORBITAL_DATABASE_URL", "postgresql://db/orbital")
    get_settings.cache_clear()
    assert backup.main(["create", "-"], stdout=io.BytesIO()) == 1
    assert "pg_dump" in capsys.readouterr().err


def test_plaintext_secrets_from_v0_1_are_encrypted_at_startup(tmp_path, monkeypatch):
    """v0.1.0 stored secrets in plaintext; encryption came without a data
    migration, so they failed to decrypt after an upgrade."""
    from sqlalchemy import create_engine, text

    from orbital import db, models

    engine = create_engine(f"sqlite:///{tmp_path}/o.db")
    models.Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for app_id, value in (("p1", SECRETS), ("p2", "gAAAA-not-ours-not-toml ===")):
            conn.execute(text(
                "INSERT INTO apps (id, slug, repo_url, branch, app_type, output_dir, public, "
                "tags, state, pending_action, secrets_toml, secrets_dirty, webhook_token, "
                "hibernate_enabled, last_active_at, poll_enabled, created_at, updated_at) "
                "VALUES (:id, :id, 'r', 'main', 'streamlit', '.', 1, '[]', 'running', 'none', "
                ":v, 0, :id, 1, '2026-01-01', 0, '2026-01-01', '2026-01-01')"
            ), {"id": app_id, "v": value})  # fmt: skip
    assert db.encrypt_legacy_secrets(engine, KEY) == 1
    assert db.encrypt_legacy_secrets(engine, KEY) == 0  # idempotent
    with engine.connect() as conn:
        stored = dict(conn.execute(text("SELECT id, secrets_toml FROM apps")).all())
    assert Fernet(KEY).decrypt(stored["p1"].encode()).decode() == SECRETS
    assert stored["p2"] == "gAAAA-not-ours-not-toml ==="  # left for the operator


# -- PostgreSQL: the documented pg_dump / pg_restore / resync procedure ----------------


def _pg_tool(name: str) -> str:
    import os
    import shutil

    exe = os.environ.get(f"{name.upper()}_BIN") or shutil.which(name)
    if not exe:
        if os.environ.get("ORBITAL_REQUIRE_POSTGRES") == "1":
            pytest.fail(f"{name} is required (ORBITAL_REQUIRE_POSTGRES=1)")
        pytest.skip(f"{name} not installed")
    return exe


def test_postgres_backup_and_restore_round_trip(postgres_url, tmp_path, monkeypatch):
    """docs/ADMIN.md, Backup and restore > PostgreSQL: pg_dump while serving,
    pg_restore over a changed database, then resync: the backed-up state is
    back and every deployed app is queued to be re-applied."""
    import subprocess

    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    from orbital import db
    from orbital.models import App

    libpq = make_url(postgres_url).set(drivername="postgresql").render_as_string(False)
    monkeypatch.setenv("ORBITAL_DATABASE_URL", postgres_url)
    monkeypatch.setenv("ORBITAL_SECRETS_ENCRYPTION_KEY", KEY)
    get_settings.cache_clear()
    db.init_engine(postgres_url)
    with db.session_scope() as s:
        s.add(App(id="p1", slug="kept", repo_url="https://x/y", current_image="img:1",
                  secrets_toml=Fernet(KEY).encrypt(SECRETS.encode()).decode()))  # fmt: skip
        s.add(App(id="p2", slug="never-deployed", repo_url="https://x/z"))

    dump = tmp_path / "orbital.dump"
    subprocess.run([_pg_tool("pg_dump"), "--format=custom", "--no-owner", "--no-privileges",
                    f"--file={dump}", libpq], check=True)  # fmt: skip
    with db.session_scope() as s:  # changes after the backup...
        s.delete(s.get(App, "p1"))
        s.add(App(id="p3", slug="created-later", repo_url="https://x/w"))
    db.get_engine().dispose()

    subprocess.run([_pg_tool("pg_restore"), "--clean", "--if-exists", "--no-owner",
                    "--no-privileges", f"--dbname={libpq}", str(dump)], check=True)  # fmt: skip
    db.init_engine(postgres_url)
    assert backup.main(["resync"]) == 0

    engine = create_engine(postgres_url)
    with engine.connect() as conn:
        rows = dict(conn.execute(text("SELECT slug, secrets_dirty FROM apps")).all())
        secret = conn.execute(text("SELECT secrets_toml FROM apps WHERE id = 'p1'")).scalar()
    engine.dispose()
    assert rows == {"kept": True, "never-deployed": False}  # ...are undone
    assert Fernet(KEY).decrypt(secret.encode()).decode() == SECRETS


def test_sqlite_only_commands_point_postgres_users_to_pg_dump(monkeypatch, capsys):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", "postgresql+psycopg://db/orbital")
    get_settings.cache_clear()
    for command in (["create", "-"], ["stage", "-"]):
        assert backup.main(command, stdin=io.BytesIO(b""), stdout=io.BytesIO()) == 1
        assert "pg_dump" in capsys.readouterr().err
