"""Upgrading from every earlier release: restore its backup, check everything.

tests/fixtures/db/<version>.db is a real backup of an install of that release
(tests/upgrade/make_fixture.py: the release's own code, seeded through its
API, backed up with the procedure docs/ADMIN.md documents). <version>.json
records what was seeded.

Each test restores a backup the documented way - `python -m orbital.backup
stage`, then a control-plane start (db.init_engine), which swaps it in and
migrates it - and checks that:

- the schema ends up identical to a fresh install's (every table, column,
  nullability and index): a column added to any model without a migration
  fails here, which a fresh-database test suite never notices;
- every seeded row survives, and the API serves it: apps, builds, scans,
  analytics, secrets (decrypted with the release's key), the old API token;
- the platform keeps working on the old data: deploy, secrets, delete;
- starting again changes nothing.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect

from orbital import backup
from orbital.config import get_settings

FIXTURES = Path(__file__).parent / "fixtures" / "db"
KEY = (FIXTURES / "encryption-key.txt").read_text().strip()
RELEASES = sorted(p.stem for p in FIXTURES.glob("v*.db"))


def _expected(version: str) -> dict:
    return json.loads((FIXTURES / f"{version}.json").read_text())


@pytest.fixture(params=RELEASES)
def restored(request, tmp_path, monkeypatch):
    """A control plane started on a restored backup of `version`."""
    version = request.param
    db_path = tmp_path / "orbital.db"
    url = f"sqlite:///{db_path}"
    monkeypatch.setenv("ORBITAL_DATABASE_URL", url)
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_SECRETS_ENCRYPTION_KEY", KEY)
    get_settings.cache_clear()

    report = backup.stage(FIXTURES / f"{version}.db", db_path, key=KEY)
    assert report.ok, report.problems
    from orbital import db

    db.init_engine(url)  # swaps the staged backup in, then migrates it
    assert db_path.exists() and not backup.restore_path(db_path).exists()
    yield version, db_path, url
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
    for table in sorted(insp.get_table_names()):
        out[table] = {
            "columns": {
                c["name"]: (str(c["type"]).split("(")[0], c["nullable"])
                for c in insp.get_columns(table)
            },
            "indexes": sorted((i["name"], bool(i["unique"])) for i in insp.get_indexes(table)),
            "pk": insp.get_pk_constraint(table)["constrained_columns"],
        }
    engine.dispose()
    return out


def test_every_release_has_a_fixture():
    assert {"v0.1.0", "v0.2.0"} <= set(RELEASES)
    for version in RELEASES:
        assert (FIXTURES / f"{version}.json").exists(), version


def test_schema_matches_a_fresh_install(restored, tmp_path):
    _, _, url = restored
    from orbital import models

    fresh_url = f"sqlite:///{tmp_path}/fresh.db"
    engine = create_engine(fresh_url)
    models.Base.metadata.create_all(engine)
    engine.dispose()
    upgraded, fresh = _schema(url), _schema(fresh_url)
    assert upgraded.keys() == fresh.keys(), "tables differ"
    for table in fresh:
        assert upgraded[table] == fresh[table], f"{table} differs from a fresh install"


def test_seeded_data_survives_and_is_served(restored, client):
    version, _, _ = restored
    expected = _expected(version)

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
    version, _, _ = restored
    token = _expected(version)["token"]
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
        assert len(r.json()) == len(_expected(version)["apps"])
        assert c.get("/api/v1/me", headers=auth).json()["email"] == "ci-bot@example.com"


def test_the_platform_keeps_working_on_old_data(restored, client):
    version, _, _ = restored
    apps = _expected(version)["apps"]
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
    activity = client.get("/api/v1/activity").json()
    assert activity, "new actions are recorded on the upgraded database"


def test_starting_again_changes_nothing(restored):
    _, db_path, url = restored
    from orbital import db

    before = _schema(url), backup._row_counts(db_path)
    db.init_engine(url)
    assert (_schema(url), backup._row_counts(db_path)) == before
