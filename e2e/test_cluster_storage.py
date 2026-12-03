"""Cluster tier, persistent storage (issue #360): a file an app writes to
its volume ($ORBITAL_DATA_DIR) is still there after a reboot, a redeploy,
and a sleep and wake; a volume that can't grow keeps its size and says why;
deleting the app deletes the volume.

Needs `kubectl` pointed at the cluster, to write and read the file in the
app's pod, so it only runs when ORBITAL_E2E_FAULTS=1 (CI's minikube jobs),
on a platform with storage and hibernation on (e2e/minikube-values.yaml):

    ORBITAL_E2E_APPS_NAMESPACE   default streamlit-apps
"""

from __future__ import annotations

import json
import os
import time
import uuid

import pytest
from conftest import Orbital
from test_cli_cluster import (
    DEPLOY_TIMEOUT,
    STREAMLIT_BRANCH,
    STREAMLIT_MAIN,
    STREAMLIT_REPO,
    URL,
)
from test_cluster_failures import APP_ID_LABEL, kubectl

pytestmark = pytest.mark.skipif(
    not URL or os.environ.get("ORBITAL_E2E_FAULTS") != "1",
    reason="needs a cluster and kubectl (ORBITAL_E2E_URL, ORBITAL_E2E_FAULTS=1)",
)

APPS_NS = os.environ.get("ORBITAL_E2E_APPS_NAMESPACE", "streamlit-apps")
SLEEP_AFTER_SECONDS = 20


@pytest.fixture
def orbital(tmp_path) -> Orbital:
    """The CLI against the cluster (as in test_cli_cluster.py; conftest's
    `orbital` is the local tier's)."""
    assert URL
    return Orbital(URL, tmp_path, token=os.environ.get("ORBITAL_E2E_TOKEN"))


@pytest.fixture
def slug(orbital):
    """A unique slug per test, deleted afterwards whatever happened."""
    name = f"e2e-{uuid.uuid4().hex[:8]}"
    yield name
    orbital("apps", "delete", name, "--yes", "--wait", "--timeout", "5m")


def get(kind: str, name: str) -> dict | None:
    out = kubectl("-n", APPS_NS, "get", kind, name, "--ignore-not-found", "-o", "json")
    return json.loads(out) if out.strip() else None


def app_pod(app_id: str, timeout: float = 300) -> str:
    """The app's one ready pod (Recreate: never two at once, but the old one
    may still be terminating)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pods = json.loads(
            kubectl("-n", APPS_NS, "get", "pods", "-l", f"{APP_ID_LABEL}={app_id}", "-o", "json")
        )["items"]
        ready = [
            p["metadata"]["name"]
            for p in pods
            if not p["metadata"].get("deletionTimestamp")
            and p["status"].get("containerStatuses")
            and all(c.get("ready") for c in p["status"]["containerStatuses"])
        ]
        if len(ready) == 1:
            return ready[0]
        time.sleep(2)
    pytest.fail(f"no ready pod for app {app_id} within {timeout:.0f}s")


def in_app(app_id: str, script: str) -> str:
    return kubectl("-n", APPS_NS, "exec", app_pod(app_id), "--", "sh", "-c", script).strip()


def wait_for(orbital: Orbital, slug: str, state: str, timeout: float = 300) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app = orbital("apps", "get", slug).json
        if app["state"] == state:
            return app
        time.sleep(3)
    pytest.fail(f"{slug} wasn't {state} within {timeout:.0f}s")


def test_the_volume_outlives_reboot_redeploy_and_sleep(orbital, slug):
    created = orbital(
        "apps", "create", slug, "--repo", STREAMLIT_REPO, "--branch", STREAMLIT_BRANCH,
        "--main-file", STREAMLIT_MAIN, "--storage-size", "1Gi", "--no-hibernate",
        "--wait", "--timeout", DEPLOY_TIMEOUT,
    )  # fmt: skip
    assert created.code == 0, created.stderr[-4000:]
    app_id = created.json["id"]
    assert created.json["storage_size"] == "1Gi"
    name = f"app-{app_id}"
    claim = get("pvc", name)
    assert claim is not None
    assert claim["metadata"]["labels"][APP_ID_LABEL] == app_id
    assert claim["spec"]["accessModes"] == ["ReadWriteOnce"]
    deployment = get("deployment", name)
    assert deployment is not None
    assert deployment["spec"]["strategy"]["type"] == "Recreate"

    marker = uuid.uuid4().hex
    assert in_app(app_id, 'echo "$ORBITAL_DATA_DIR"') == "/data"
    in_app(app_id, f'echo {marker} > "$ORBITAL_DATA_DIR/marker"')

    rebooted = orbital("reboot", slug, "--wait", "--timeout", "5m")
    assert rebooted.code == 0, rebooted.stderr[-4000:]
    assert in_app(app_id, 'cat "$ORBITAL_DATA_DIR/marker"') == marker

    redeployed = orbital("deploy", slug, "--wait", "--timeout", DEPLOY_TIMEOUT)
    assert redeployed.code == 0, redeployed.stderr[-4000:]
    assert in_app(app_id, 'cat "$ORBITAL_DATA_DIR/marker"') == marker

    # nobody visits it: asleep shortly after
    updated = orbital(
        "apps", "update", slug, "--hibernate", "--hibernate-after-seconds", str(SLEEP_AFTER_SECONDS)
    )
    assert updated.code == 0, updated.stderr
    wait_for(orbital, slug, "sleeping")
    asleep = get("deployment", name)
    assert asleep is not None and asleep["spec"]["replicas"] == 0
    assert get("pvc", name) is not None
    woken = orbital("wake", slug, "--wait", "--timeout", "5m")
    assert woken.code == 0, woken.stderr[-4000:]
    assert in_app(app_id, 'cat "$ORBITAL_DATA_DIR/marker"') == marker

    orbital("apps", "update", slug, "--no-hibernate")
    wait_for(orbital, slug, "running")
    _grows_or_says_why(orbital, slug, app_id)
    assert in_app(app_id, 'cat "$ORBITAL_DATA_DIR/marker"') == marker

    deleted = orbital("apps", "delete", slug, "--yes", "--wait", "--timeout", "5m")
    assert deleted.code == 0, deleted.stderr
    deadline = time.monotonic() + 120
    while get("pvc", name) is not None:
        assert time.monotonic() < deadline, f"the volume {name} outlived its app"
        time.sleep(2)


def _grows_or_says_why(orbital: Orbital, slug: str, app_id: str) -> None:
    """Growing the volume: where the StorageClass can't (minikube's hostpath
    provisioner), the app restarts on its 1Gi volume, says so, and its
    storage_size goes back to 1Gi."""
    claim = get("pvc", f"app-{app_id}")
    assert claim is not None
    class_name = claim["spec"].get("storageClassName")
    storage_class = json.loads(kubectl("get", "storageclass", class_name, "-o", "json"))
    grown = orbital("apps", "update", slug, "--storage-size", "2Gi", "--wait", "--timeout", "5m")
    assert grown.code == 0, grown.stderr[-4000:]
    claim = get("pvc", f"app-{app_id}")
    assert claim is not None
    requested = claim["spec"]["resources"]["requests"]["storage"]
    if storage_class.get("allowVolumeExpansion"):
        assert grown.json["storage_size"] == "2Gi"
        assert requested == "2Gi"
        return
    assert grown.json["storage_size"] == "1Gi"
    assert requested == "1Gi"
    events = orbital("admin", "activity", "--limit", "100").json
    assert any(
        e["slug"] == slug and e["text"].startswith("persistent storage not grown to 2Gi")
        for e in events
    ), events
