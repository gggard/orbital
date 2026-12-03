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
- a new health path restarts the app without a rebuild.
"""

from __future__ import annotations

import os
import uuid

import pytest
from conftest import Orbital
from test_cli_cluster import DEPLOY_TIMEOUT, STATIC_BRANCH, STATIC_REPO, URL, eventually, fetch

pytestmark = pytest.mark.skipif(not URL, reason="needs a cluster (ORBITAL_E2E_URL)")

COMMAND = "uvicorn --app-dir e2e/fixtures/python-fastapi main:app --host 0.0.0.0 --port $PORT"


@pytest.fixture
def orbital(tmp_path) -> Orbital:
    assert URL
    return Orbital(URL, tmp_path, token=os.environ.get("ORBITAL_E2E_TOKEN"))


@pytest.fixture
def slug(orbital):
    """A unique slug per test, deleted afterwards whatever happened."""
    name = f"e2e-{uuid.uuid4().hex[:8]}"
    yield name
    orbital("apps", "delete", name, "--yes", "--wait", "--timeout", "5m")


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
