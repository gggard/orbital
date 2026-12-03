"""Cluster tier: system packages from the admin's allowlist (issue #362).

The e2e platform allows the Debian package `tree`
(builds.systemPackages.allowed in e2e/minikube-values.yaml). Through the
real CLI and a real BuildKit build:

- an app whose packages.txt lists it builds, the build log shows apt
  installing it, and the running app's image has it, still running as uid
  1000 on a read-only root filesystem (e2e/fixtures/system-packages);
- an app whose packages.txt also lists a package that isn't allowed fails
  to build (exit 8), and the build log names that package.

Needs `kubectl` for the look inside the app's pod (ORBITAL_E2E_FAULTS=1,
like test_cluster_failures.py), and build pods that can reach Debian's
mirrors (or the platform's apt proxy or mirror).
"""

from __future__ import annotations

import os
import subprocess
import uuid

import pytest
from conftest import Orbital
from test_cli_cluster import DEPLOY_TIMEOUT, STATIC_BRANCH, STATIC_REPO, URL, eventually, fetch
from test_cluster_failures import settled

pytestmark = pytest.mark.skipif(
    not URL or os.environ.get("ORBITAL_E2E_FAULTS") != "1",
    reason="needs a cluster and kubectl (ORBITAL_E2E_URL, ORBITAL_E2E_FAULTS=1)",
)

APPS_NS = os.environ.get("ORBITAL_E2E_APPS_NAMESPACE", "streamlit-apps")
FIXTURE = "e2e/fixtures/system-packages"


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


def create(orbital: Orbital, slug: str, main_file: str):
    """The app from this repository's fixture (the branch under test, like the
    static site of test_cli_cluster.py)."""
    return orbital(
        "apps", "create", slug, "--repo", STATIC_REPO, "--branch", STATIC_BRANCH,
        "--main-file", main_file, "--no-hibernate", "--wait", "--timeout", DEPLOY_TIMEOUT,
    )  # fmt: skip


def test_an_allowed_package_is_installed_into_the_app_image(orbital, slug):
    created = create(orbital, slug, f"{FIXTURE}/streamlit_app.py")
    assert created.code == 0, created.stderr[-4000:]
    app = created.json
    assert app["state"] == "running"

    logs = orbital("builds", "logs", slug).stdout
    assert f"installing system packages from {FIXTURE}/packages.txt: tree" in logs
    assert "apt-get install -y --no-install-recommends tree" in logs  # the generated Dockerfile
    eventually(lambda: fetch(app["url"], "/_stcore/health").text.strip() == "ok")

    def in_app(*command: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["kubectl", "-n", APPS_NS, "exec", f"deploy/app-{app['id']}", "-c", "app", "--",
             *command],
            capture_output=True, text=True, timeout=120,
        )  # fmt: skip

    version = in_app("tree", "--version")
    assert version.returncode == 0 and version.stdout.startswith("tree v"), version
    # what the app pod always was: non-root, read-only root filesystem
    assert in_app("id", "-u").stdout.strip() == "1000"
    assert in_app("touch", "/usr/local/bin/orbital-e2e").returncode != 0
    # apt's lists and downloads stayed in the build's cache mounts
    assert in_app("sh", "-c", "ls /var/lib/apt/lists | wc -l").stdout.strip() == "0"


def test_a_package_that_is_not_allowed_fails_the_build(orbital, slug):
    result = create(orbital, slug, f"{FIXTURE}/not-allowed/streamlit_app.py")
    assert result.code == 8, result.stderr[-4000:]
    app = settled(orbital, slug)
    assert app["state"] == "build_failed", app
    logs = orbital("builds", "logs", slug).stdout
    assert f"{FIXTURE}/not-allowed/packages.txt: not allowed on this platform: cowsay" in logs
    assert "Allowed system packages: tree" in logs
