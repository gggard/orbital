"""Cluster tier, failure injection (issue #304): what a real cluster does to
Orbital while the CLI waits (`--wait`), and what Orbital must do about it.

For each failure, the reconciler either recovers or fails cleanly with a
useful `error`, no app is left with a pending action, and the CLI exits with
the documented code (docs/CLI.md#exit-codes).

Needs `kubectl` pointed at the cluster, so it only runs when
ORBITAL_E2E_FAULTS=1 (CI's minikube jobs, .github/workflows/e2e.yml):

    ORBITAL_E2E_PLATFORM_NAMESPACE   default orbital-platform
    ORBITAL_E2E_BUILDS_NAMESPACE     default streamlit-builds
    ORBITAL_E2E_REGISTRY             namespace/service of the image registry
                                     (default kube-system/registry, minikube's addon)
    ORBITAL_E2E_RECONNECT            a shell command run once the control
                                     plane is back after a restart, e.g. to
                                     restart a `kubectl port-forward`
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager

import pytest
from conftest import Orbital, Result
from test_cli_cluster import (
    DEPLOY_TIMEOUT,
    STATIC_BRANCH,
    STATIC_REPO,
    STREAMLIT_BRANCH,
    STREAMLIT_MAIN,
    STREAMLIT_REPO,
    URL,
)

pytestmark = pytest.mark.skipif(
    not URL or os.environ.get("ORBITAL_E2E_FAULTS") != "1",
    reason="needs a cluster and kubectl (ORBITAL_E2E_URL, ORBITAL_E2E_FAULTS=1)",
)

PLATFORM_NS = os.environ.get("ORBITAL_E2E_PLATFORM_NAMESPACE", "orbital-platform")
BUILDS_NS = os.environ.get("ORBITAL_E2E_BUILDS_NAMESPACE", "streamlit-builds")
REGISTRY_NS, REGISTRY_SVC = os.environ.get("ORBITAL_E2E_REGISTRY", "kube-system/registry").split(
    "/"
)
APP_ID_LABEL = "app.orbital.io/app-id"
CONTROL_PLANE = "app.kubernetes.io/component=control-plane"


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


def kubectl(*args: str, check: bool = True) -> str:
    proc = subprocess.run(["kubectl", *args], capture_output=True, text=True, timeout=600)
    if check and proc.returncode != 0:
        raise AssertionError(f"kubectl {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout


def in_background(orbital: Orbital, *args: str) -> Future[Result]:
    pool = ThreadPoolExecutor(1)
    future = pool.submit(orbital, *args)
    pool.shutdown(wait=False)
    return future


def app_id_of(orbital: Orbital, slug: str, timeout: float = 120) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = orbital("apps", "get", slug)
        if r.code == 0:
            return r.json["id"]
        time.sleep(1)
    pytest.fail(f"{slug} was not created")


def wait_for_build_pod(app_id: str, timeout: float = 600) -> str:
    """The name of the app's build pod, once its containers are running."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pods = json.loads(
            kubectl("-n", BUILDS_NS, "get", "pods", "-l", f"{APP_ID_LABEL}={app_id}", "-o", "json")
        )["items"]
        for pod in pods:
            if pod["status"].get("phase") == "Running":
                return pod["metadata"]["name"]
        time.sleep(2)
    pytest.fail(f"no running build pod for app {app_id} within {timeout:.0f}s")


def settled(orbital: Orbital, slug: str) -> dict:
    """The app as the API reports it, asserting nothing is left pending."""
    app = orbital("apps", "get", slug).json
    assert app["pending_action"] == "none", f"{slug} left with a pending action: {app}"
    assert not app.get("restart_pending"), app
    return app


def create_streamlit(orbital: Orbital, slug: str, *extra: str) -> Future[Result]:
    return in_background(
        orbital,
        "apps", "create", slug, "--repo", STREAMLIT_REPO, "--branch", STREAMLIT_BRANCH,
        "--main-file", STREAMLIT_MAIN, "--no-hibernate", "--wait", "--timeout", DEPLOY_TIMEOUT,
        *extra,
    )  # fmt: skip


def redeploys(orbital: Orbital, slug: str) -> None:
    """After a failure, a plain redeploy works: the failure didn't wedge the app."""
    again = orbital("deploy", slug, "--wait", "--timeout", DEPLOY_TIMEOUT)
    assert again.code == 0, again.stderr[-4000:]
    assert again.json["state"] == "running"


# -- the control plane restarts in the middle of a build ---------------------------


def test_the_control_plane_restarts_mid_build(orbital, slug):
    """The build is a Kubernetes Job: it goes on while the control plane is
    down, the restarted reconciler picks it up, and `--wait` rides out the
    outage instead of failing with exit 1."""
    created = create_streamlit(orbital, slug)
    wait_for_build_pod(app_id_of(orbital, slug))

    kubectl("-n", PLATFORM_NS, "delete", "pod", "-l", CONTROL_PLANE, "--wait=false")
    kubectl("-n", PLATFORM_NS, "rollout", "status", "deploy/orbital-control-plane", "--timeout=5m")
    reconnect = os.environ.get("ORBITAL_E2E_RECONNECT")
    if reconnect:
        subprocess.run(reconnect, shell=True, check=False)  # noqa: S602 - CI-provided

    result = created.result()
    assert result.code == 0, result.stderr[-4000:]
    assert "control plane unreachable" in result.stderr, "the restart didn't happen mid-wait"
    assert result.json["state"] == "running"
    settled(orbital, slug)


# -- the build pod disappears --------------------------------------------------------


def test_the_build_pod_is_deleted_while_it_runs(orbital, slug):
    """Eviction, node drain, or someone's kubectl: the build fails cleanly
    (exit 8, a build_failed app with an error) or completes; it never hangs,
    and the app can be redeployed."""
    created = create_streamlit(orbital, slug)
    app_id = app_id_of(orbital, slug)
    pod = wait_for_build_pod(app_id)

    kubectl("-n", BUILDS_NS, "delete", "pod", pod, "--wait=false")

    result = created.result()
    assert result.code in (0, 8), result.stderr[-4000:]
    app = settled(orbital, slug)
    if result.code == 8:
        assert result.error["code"] == 8
        assert app["state"] == "build_failed" and app["error"], app
        builds = orbital("builds", "list", slug).json
        assert builds[-1]["phase"] == "failed" and builds[-1]["error"], builds
        redeploys(orbital, slug)
    else:
        assert app["state"] == "running"


# -- the image registry goes away ---------------------------------------------------


@contextmanager
def registry_unreachable() -> Iterator[None]:
    """Points the registry's Service at no pods (connections are refused),
    then restores it. Scaling the registry to zero instead would lose its
    storage (minikube's addon keeps images in the pod), base images included."""
    selector = kubectl(
        "-n", REGISTRY_NS, "get", "svc", REGISTRY_SVC, "-o", "jsonpath={.spec.selector}"
    )

    def set_selector(value: dict) -> None:
        patch = json.dumps([{"op": "replace", "path": "/spec/selector", "value": value}])
        kubectl("-n", REGISTRY_NS, "patch", "svc", REGISTRY_SVC, "--type=json", "-p", patch)

    set_selector({"orbital-e2e": "registry-unreachable"})
    try:
        yield
    finally:
        set_selector(json.loads(selector))


def test_the_registry_is_unreachable_during_a_build(orbital, slug):
    """The build can't pull its base image or push the app's image: it fails
    with exit 8 and a build_failed app, and once the registry is back a
    redeploy works."""
    created = create_streamlit(orbital, slug)
    app_id = app_id_of(orbital, slug)
    wait_for_build_pod(app_id)

    with registry_unreachable():
        result = created.result()

    assert result.code == 8, result.stderr[-4000:]
    app = settled(orbital, slug)
    assert app["state"] == "build_failed" and app["error"], app
    redeploys(orbital, slug)


# -- the app crash-loops ------------------------------------------------------------


def test_a_crash_looping_app_is_deploy_failed(orbital, slug):
    """The build succeeds but the container exits at every start
    (e2e/fixtures/crashing-app): the app ends deploy_failed with the reason,
    and the CLI exits 8 instead of waiting out its timeout."""
    result = orbital(
        "apps", "create", slug, "--repo", STATIC_REPO, "--branch", STATIC_BRANCH,
        "--main-file", "e2e/fixtures/crashing-app/README.txt", "--no-hibernate",
        "--wait", "--timeout", "15m",
    )  # fmt: skip
    assert result.code == 8, result.stderr[-4000:]
    assert result.error["code"] == 8
    app = settled(orbital, slug)
    assert app["state"] == "deploy_failed", app
    assert "CrashLoopBackOff" in (app["error"] or ""), app
