"""Upgrading from every earlier release, on SQLite and PostgreSQL: restore
its backup, check everything.

tests/fixtures/db/ holds real backups of installs of each release
(tests/upgrade/make_fixture.py: the release's own code, seeded through its
API, backed up while serving with the procedure docs/ADMIN.md documents):
<version>.db (SQLite) and <version>.postgres.dump (pg_dump), each with a
.json of what was seeded.

Each test restores a backup the documented way - SQLite: `python -m
orbital.backup stage`, then a start, which swaps it in; PostgreSQL:
`pg_restore`, then a start and `python -m orbital.backup resync` - and
checks that:

- the schema ends up identical to a fresh install's (every table, column,
  type - with PostgreSQL ENUM values -, nullability and index): a model
  change without a migration fails here, which a fresh-database test suite
  never notices;
- every seeded row survives, and the API serves it: apps, builds, scans,
  analytics, secrets (decrypted with the release's key), the old API token;
- the platform keeps working on the old data: deploy, secrets, delete;
- starting again changes nothing.

The PostgreSQL cases need ORBITAL_TEST_POSTGRES_URL (tests/conftest.py) and
`pg_restore` (or PG_RESTORE_BIN).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select, table
from sqlalchemy.engine import make_url

from orbital import backup
from orbital.config import get_settings

FIXTURES = Path(__file__).parent / "fixtures" / "db"
KEY = (FIXTURES / "encryption-key.txt").read_text().strip()
RELEASES = sorted(p.stem for p in FIXTURES.glob("v*.db"))
POSTGRES_RELEASES = sorted(p.name.removesuffix(".postgres.dump")
                           for p in FIXTURES.glob("v*.postgres.dump"))  # fmt: skip
CASES = [pytest.param((v, "sqlite"), id=f"{v}-sqlite") for v in RELEASES] + [
    pytest.param((v, "postgres"), id=f"{v}-postgres") for v in POSTGRES_RELEASES
]


@dataclass
class Restored:
    version: str
    backend: str
    url: str
    fresh_url: str  # an empty database on the same backend
    expected: dict


def _expected(version: str, backend: str) -> dict:
    stem = version if backend == "sqlite" else f"{version}.postgres"
    return json.loads((FIXTURES / f"{stem}.json").read_text())


def _pg_restore(dump: Path, url: str) -> None:
    exe = os.environ.get("PG_RESTORE_BIN") or shutil.which("pg_restore")
    if not exe:
        if os.environ.get("ORBITAL_REQUIRE_POSTGRES") == "1":
            pytest.fail("pg_restore is required (ORBITAL_REQUIRE_POSTGRES=1)")
        pytest.skip("pg_restore not installed")
    libpq = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    # docs/ADMIN.md, "Backup and restore" > PostgreSQL
    subprocess.run([exe, "--clean", "--if-exists", "--no-owner", "--no-privileges",
                    f"--dbname={libpq}", str(dump)], check=True)  # fmt: skip


@pytest.fixture(params=CASES)
def restored(request, tmp_path, monkeypatch):
    """A control plane started on a restored backup of `version`."""
    version, backend = request.param
    if backend == "sqlite":
        db_path = tmp_path / "orbital.db"
        url, fresh_url = f"sqlite:///{db_path}", f"sqlite:///{tmp_path}/fresh.db"
    else:
        new_database = request.getfixturevalue("postgres_databases")
        url, fresh_url = new_database(), new_database()
    monkeypatch.setenv("ORBITAL_DATABASE_URL", url)
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_SECRETS_ENCRYPTION_KEY", KEY)
    get_settings.cache_clear()
    from orbital import db

    if backend == "sqlite":
        report = backup.stage(FIXTURES / f"{version}.db", db_path, key=KEY)
        assert report.ok, report.problems
        db.init_engine(url)  # swaps the staged backup in, then migrates it
        assert db_path.exists() and not backup.restore_path(db_path).exists()
    else:
        _pg_restore(FIXTURES / f"{version}.postgres.dump", url)
        db.init_engine(url)  # migrates it
        assert backup.main(["resync"]) == 0
    yield Restored(version, backend, url, fresh_url, _expected(version, backend))
    get_settings.cache_clear()


@pytest.fixture
def client(restored):
    from orbital.main import app

    with TestClient(app) as c:
        yield c


def _schema(url: str) -> dict:
    engine = create_engine(url)
    insp = inspect(engine)
    out = {}
    for name in sorted(insp.get_table_names()):
        out[name] = {
            "columns": {
                c["name"]: (
                    str(c["type"]).split("(")[0],
                    sorted(getattr(c["type"], "enums", None) or []),
                    c["nullable"],
                )
                for c in insp.get_columns(name)
            },
            "indexes": sorted((i["name"], bool(i["unique"])) for i in insp.get_indexes(name)),
            "pk": insp.get_pk_constraint(name)["constrained_columns"],
        }
    engine.dispose()
    return out


def _row_counts(url: str) -> dict[str, int]:
    engine = create_engine(url)
    with engine.connect() as conn:
        counts = {
            name: conn.execute(select(func.count()).select_from(table(name))).scalar_one()
            for name in inspect(conn).get_table_names()
        }
    engine.dispose()
    return counts


def test_every_release_has_a_fixture():
    assert {"v0.1.0", "v0.2.0"} <= set(RELEASES)
    assert set(POSTGRES_RELEASES) == set(RELEASES), "every release, on both databases"
    for version in RELEASES:
        for backend in ("sqlite", "postgres"):
            assert _expected(version, backend)["apps"], (version, backend)


def test_schema_matches_a_fresh_install(restored):
    from orbital import models

    engine = create_engine(restored.fresh_url)
    models.Base.metadata.create_all(engine)
    engine.dispose()
    upgraded, fresh = _schema(restored.url), _schema(restored.fresh_url)
    assert upgraded.keys() == fresh.keys(), "tables differ"
    for name in fresh:
        assert upgraded[name] == fresh[name], f"{name} differs from a fresh install"


def test_seeded_data_survives_and_is_served(restored, client):
    expected = restored.expected

    served = {a["slug"]: a for a in client.get("/api/v1/apps").json()}
    assert served.keys() == expected["apps"].keys()
    for slug, fields in expected["apps"].items():
        app = client.get(f"/api/v1/apps/{fields['id']}").json()
        assert {k: app[k] for k in fields} == fields, slug
        assert app["pending_action"] == "none"
        # restored: deployed apps are re-applied from the restored records
        assert app["restart_pending"] is (fields["state"] == "running"), slug
        builds = client.get(f"/api/v1/apps/{fields['id']}/builds").json()
        assert [b["id"] for b in builds] == expected["builds"][slug]
        for build in builds:  # timestamps come back RFC 3339 with an offset
            assert datetime.fromisoformat(build["created_at"]).utcoffset() == timedelta(0)
            # filled in (issue #384): a repository couldn't change before
            assert build["repo_url"] == app["repo_url"], slug
            # unknown before issue #399
            assert build["trigger"] is build["requested_by"] is None, slug
            assert build["commit_message"] is build["commit_author"] is None, slug
        # filled in (issue #399): the build whose image the app runs
        deployed = {b["id"]: b for b in builds}.get(app["deployed_build_id"])
        if fields["state"] == "running":
            assert deployed is not None and deployed["phase"] == "succeeded", slug
            assert app["current_commit"] == deployed["commit_sha"], slug
            assert app["deployed_at"] == deployed["finished_at"], slug
        elif deployed is None:
            assert app["current_commit"] is app["deployed_at"] is None, slug
        assert app["last_webhook"] is app["last_poll_error"] is None, slug

    scan = expected["scan"]
    app_id = expected["apps"][scan["app"]]["id"]
    scans = client.get(f"/api/v1/apps/{app_id}/scans").json()
    assert [s["id"] for s in scans] == [scan["id"]]
    vulns = client.get(f"/api/v1/apps/{app_id}/scans/{scan['id']}/vulnerabilities").json()
    assert len(vulns) == scan["vulnerabilities"]

    for slug, views in expected["view_events"].items():
        analytics = client.get(f"/api/v1/apps/{expected['apps'][slug]['id']}/analytics").json()
        assert analytics["total_views"] == views, analytics

    for slug, plaintext in expected["secrets"].items():
        app_id = expected["apps"][slug]["id"]
        assert client.get(f"/api/v1/apps/{app_id}/secrets").text == plaintext


def test_old_api_token_still_authenticates(restored, monkeypatch):
    token = restored.expected["token"]
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "true")
    monkeypatch.setenv("ORBITAL_ADMIN_GROUPS", json.dumps(token["groups"]))
    monkeypatch.setenv("ORBITAL_SESSION_SECRET", "test-session-secret-0123456789abcdef")
    get_settings.cache_clear()
    # the fixture's token was minted with a 90-day lifetime at release time:
    # check it the day after it was minted, wherever "now" is
    minted = datetime.fromisoformat(token["expires_at"]) - timedelta(days=89)

    import orbital.api.security as security

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return minted.astimezone(tz or UTC)

    monkeypatch.setattr(security, "datetime", _Clock)
    from orbital.main import app

    with TestClient(app) as c:
        assert c.get("/api/v1/apps").status_code == 401
        auth = {"Authorization": f"Bearer {token['value']}"}
        r = c.get("/api/v1/apps", headers=auth)
        assert r.status_code == 200, r.text
        assert len(r.json()) == len(restored.expected["apps"])
        assert c.get("/api/v1/me", headers=auth).json()["email"] == "ci-bot@example.com"


def test_the_platform_keeps_working_on_old_data(restored, client):
    apps = restored.expected["apps"]
    dashboard, broken = apps["sales-dashboard"]["id"], apps["broken-app"]["id"]

    assert client.post(f"/api/v1/apps/{dashboard}/deploy").status_code == 202
    assert client.get(f"/api/v1/apps/{dashboard}").json()["pending_action"] == "deploy"
    assert client.put(f"/api/v1/apps/{dashboard}/secrets",
                      json={"secrets_toml": 'NEW = "1"'}).status_code == 202  # fmt: skip
    assert client.get(f"/api/v1/apps/{dashboard}/secrets").text == 'NEW = "1"'
    r = client.patch(f"/api/v1/apps/{broken}", json={"tags": ["retired"]})
    assert r.status_code == 200 and r.json()["tags"] == ["retired"]
    assert client.delete(f"/api/v1/apps/{broken}").status_code == 202
    created = client.post(
        "/api/v1/apps", json={"slug": "new-app", "repo_url": "https://github.com/x/y"}
    )
    assert created.status_code == 201, created.text
    r = client.get("/api/v1/admin/activity")
    assert r.status_code == 200, r.text
    recorded = {e["slug"] for e in r.json()}
    assert "new-app" in recorded, f"new actions are recorded on the upgraded database: {recorded}"


def test_starting_again_changes_nothing(restored):
    from orbital import db

    before = _schema(restored.url), _row_counts(restored.url)
    db.init_engine(restored.url)
    assert (_schema(restored.url), _row_counts(restored.url)) == before
