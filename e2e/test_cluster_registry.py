"""Cluster tier: what a build may do in the registry (issue #334).

A build runs the app's own code, so its registry credential must not open
anything but its own app's repository. This takes the credential a real
build got (from its Job) and tries it against the chart's registry
gateway: it reads and writes its own app's images and reads the base
images, but can't read or write another app's, list the registry or get in
without a credential.

Needs `kubectl` (ORBITAL_E2E_FAULTS=1, like test_cluster_failures.py) and
the chart's internal registry (e2e/minikube-values.yaml).

    ORBITAL_E2E_REGISTRY   namespace/service of the registry
                           (default orbital-platform/orbital-registry)
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import uuid
from collections.abc import Iterator

import httpx
import pytest
from conftest import Orbital
from test_cli_cluster import STATIC_BRANCH, STATIC_OUTPUT_DIR, STATIC_REPO, URL

pytestmark = pytest.mark.skipif(
    not URL or os.environ.get("ORBITAL_E2E_FAULTS") != "1",
    reason="needs a cluster and kubectl (ORBITAL_E2E_URL, ORBITAL_E2E_FAULTS=1)",
)

REGISTRY_NS, REGISTRY_SVC = os.environ.get(
    "ORBITAL_E2E_REGISTRY", "orbital-platform/orbital-registry"
).split("/")
BUILDS_NS = os.environ.get("ORBITAL_E2E_BUILDS_NAMESPACE", "streamlit-builds")


@pytest.fixture
def orbital(tmp_path) -> Orbital:
    assert URL
    return Orbital(URL, tmp_path, token=os.environ.get("ORBITAL_E2E_TOKEN"))


@pytest.fixture
def two_apps(orbital) -> Iterator[tuple[str, str]]:
    """Two running static apps (quick to build), deleted afterwards."""
    slugs = [f"e2e-reg-{uuid.uuid4().hex[:6]}" for _ in range(2)]
    ids = []
    try:
        for slug in slugs:
            created = orbital(
                "apps", "create", slug, "--type", "static", "--repo", STATIC_REPO,
                "--branch", STATIC_BRANCH, "--output-dir", STATIC_OUTPUT_DIR,
                "--wait", "--timeout", "15m",
            )  # fmt: skip
            assert created.code == 0, created.stderr[-4000:]
            ids.append(created.json["id"])
        yield ids[0], ids[1]
    finally:
        for slug in slugs:
            orbital("apps", "delete", slug, "--yes", "--wait", "--timeout", "5m")


@pytest.fixture
def registry() -> Iterator[str]:
    """The registry's gateway, port-forwarded to this machine."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    forward = subprocess.Popen(
        ["kubectl", "-n", REGISTRY_NS, "port-forward", f"svc/{REGISTRY_SVC}", f"{port}:5000"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(60):
            try:
                httpx.get(f"{url}/v2/", timeout=2)
                break
            except httpx.TransportError:
                time.sleep(1)
        yield url
    finally:
        forward.terminate()
        forward.wait(10)


def build_credential(app_id: str) -> str:
    """The `user:password` (base64) the app's build Job got."""
    out = subprocess.run(
        ["kubectl", "-n", BUILDS_NS, "get", "jobs", "-l", f"app.orbital.io/app-id={app_id}",
         "-o", "json"],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    for job in json.loads(out)["items"]:
        for env in job["spec"]["template"]["spec"]["containers"][0].get("env", []):
            if env["name"] == "REGISTRY_AUTH":
                return env["value"]
    pytest.fail(f"no build Job with a registry credential for app {app_id}")


def test_a_build_can_only_reach_its_own_apps_images(two_apps, registry):
    mine, other = two_apps
    auth = {"Authorization": f"Basic {build_credential(mine)}"}

    def status(method: str, path: str, headers=auth) -> int:
        return httpx.request(method, f"{registry}{path}", headers=headers, timeout=30).status_code

    # its own app's images, and the base images it builds on
    assert status("GET", f"/v2/apps/{mine}/tags/list") == 200
    assert status("GET", "/v2/static-base/tags/list") == 200
    # nothing of another app's
    assert status("GET", f"/v2/apps/{other}/tags/list") == 403
    assert status("POST", f"/v2/apps/{other}/blobs/uploads/") == 403
    # nor copying another app's blobs in with a mount whose source is in a
    # form body (where the gateway can't see it)
    form = {**auth, "Content-Type": "application/x-www-form-urlencoded"}
    assert status("POST", f"/v2/apps/{mine}/blobs/uploads/", headers=form) == 403
    # no listing, no writing the base images
    assert status("GET", "/v2/_catalog") == 403
    assert status("POST", "/v2/static-base/blobs/uploads/") == 403
    # and nothing at all without a credential
    assert status("GET", f"/v2/apps/{mine}/tags/list", headers={}) == 401
