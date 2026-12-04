"""Cluster tier: a Python web app (issue #361), through the real CLI and a
real BuildKit build.

The FastAPI app of e2e/fixtures/python-fastapi, from this repository (the
branch under test, like the static site of test_cli_cluster.py): its
dependencies come from the repository root's uv.lock, its start command
points uvicorn at the fixture's directory. Checks that:

- the build bakes the command into the image, $PORT replaced, and the app
  answers through the ingress at its health path;
- the app gets PORT, its secrets as TOML in ORBITAL_SECRETS_FILE, and runs
  as uid 1000;
- a new health path restarts the app without a rebuild;
- a clone changes an app's type (issue #385): a static site cloned into
  this FastAPI app, while the source still serves.
"""

from __future__ import annotations

import os
import uuid

import pytest
from conftest import Orbital
from test_cli_cluster import (
    DEPLOY_TIMEOUT,
    STATIC_BRANCH,
    STATIC_MARKER,
    STATIC_OUTPUT_DIR,
    STATIC_REPO,
    URL,
    eventually,
    fetch,
)

pytestmark = pytest.mark.skipif(not URL, reason="needs a cluster (ORBITAL_E2E_URL)")

COMMAND = "uvicorn --app-dir e2e/fixtures/python-fastapi main:app --host 0.0.0.0 --port $PORT"


@pytest.fixture
def orbital(tmp_path) -> Orbital:
    assert URL
    return Orbital(URL, tmp_path, token=os.environ.get("ORBITAL_E2E_TOKEN"))


def _slug(orbital):
    name = f"e2e-{uuid.uuid4().hex[:8]}"
    yield name
    orbital("apps", "delete", name, "--yes", "--wait", "--timeout", "5m")


@pytest.fixture
def slug(orbital):
    """A unique slug per test, deleted afterwards whatever happened."""
    yield from _slug(orbital)


@pytest.fixture
def other_slug(orbital):
    """A second one."""
    yield from _slug(orbital)


def test_a_fastapi_app_builds_runs_and_restarts(orbital, slug):
    created = orbital(
        "apps", "create", slug, "--type", "python", "--repo", STATIC_REPO,
        "--branch", STATIC_BRANCH, "--start-command", COMMAND, "--health-path", "/healthz",
        "--no-hibernate", "--secrets-file", "-", "--wait", "--timeout", DEPLOY_TIMEOUT,
        input='API_KEY = "s3cr3t"\n',
    )  # fmt: skip
    assert created.code == 0, created.stderr[-4000:]
    app = created.json
    assert (app["app_type"], app["state"]) == ("python", "running")

    logs = orbital("builds", "logs", slug).stdout
    assert "using ./uv.lock" in logs
    assert (
        '[detect] start command: ["uvicorn", "--app-dir", "e2e/fixtures/python-fastapi", '
        '"main:app", "--host", "0.0.0.0", "--port", "8501"]'
    ) in logs

    eventually(lambda: fetch(app["url"], "/healthz").json() == {"ok": True})
    index = fetch(app["url"], "/").json()
    assert index["app"] == "orbital-e2e-python-fastapi"
    assert (index["port"], index["secret_keys"], index["uid"]) == ("8501", ["API_KEY"], 1000)

    build = app["current_build_id"]
    restarted = orbital(
        "apps", "update", slug, "--health-path", "/docs", "--wait", "--timeout", DEPLOY_TIMEOUT
    )
    assert restarted.code == 0, restarted.stderr[-4000:]
    assert "restart scheduled" in restarted.stderr
    assert (restarted.json["state"], restarted.json["current_build_id"]) == ("running", build)
    eventually(lambda: fetch(app["url"], "/docs").status_code == 200)


def test_a_clone_changes_the_type(orbital, slug, other_slug):
    """Issue #385: a static site, cloned into a Python web app (the type,
    the start command); the clone builds and serves on its own, the source
    keeps serving."""
    site = orbital(
        "apps", "create", slug, "--type", "static", "--repo", STATIC_REPO,
        "--branch", STATIC_BRANCH, "--output-dir", STATIC_OUTPUT_DIR, "--no-hibernate",
        "--wait", "--timeout", DEPLOY_TIMEOUT,
    )  # fmt: skip
    assert site.code == 0, site.stderr[-4000:]
    eventually(lambda: STATIC_MARKER in fetch(site.json["url"]).text)

    cloned = orbital(
        "apps", "clone", slug, other_slug, "--type", "python", "--start-command", COMMAND,
        "--health-path", "/healthz", "--wait", "--timeout", DEPLOY_TIMEOUT,
    )  # fmt: skip
    assert cloned.code == 0, cloned.stderr[-4000:]
    app = cloned.json
    assert (app["app_type"], app["state"], app["output_dir"]) == ("python", "running", ".")
    assert app["repo_url"] == STATIC_REPO and app["branch"] == STATIC_BRANCH
    assert app["hibernate_enabled"] is False  # the source's
    eventually(lambda: fetch(app["url"], "/healthz").json() == {"ok": True})
    assert fetch(app["url"], "/").json()["app"] == "orbital-e2e-python-fastapi"
    assert STATIC_MARKER in fetch(site.json["url"]).text
