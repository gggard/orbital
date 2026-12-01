"""Cluster tier: monitoring with the Prometheus Operator and Grafana (issue #350).

The CI cluster job runs a trimmed kube-prometheus-stack
(e2e/monitoring-values.yaml) and installs Orbital with its monitoring objects
(e2e/minikube-monitoring-values.yaml). This deploys an app, then checks the
whole chain: Prometheus scrapes the control plane and the registry gateway,
the metrics tell the app's story (built, deployed, running), the alerting
rules load and evaluate, and Grafana has the dashboard, whose every panel
query runs and whose main panels show data.

    ORBITAL_E2E_MONITORING=1      enables this module (needs kubectl)
    ORBITAL_E2E_MONITORING_NS     kube-prometheus-stack's namespace (monitoring)
"""

from __future__ import annotations

import os
import socket
import subprocess
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import httpx
import pytest
from conftest import Orbital
from test_cli_cluster import STATIC_BRANCH, STATIC_OUTPUT_DIR, STATIC_REPO, URL

pytestmark = pytest.mark.skipif(
    not URL or os.environ.get("ORBITAL_E2E_MONITORING") != "1",
    reason="needs a cluster with kube-prometheus-stack (ORBITAL_E2E_MONITORING=1)",
)

MONITORING_NS = os.environ.get("ORBITAL_E2E_MONITORING_NS", "monitoring")
ORBITAL_NS = os.environ.get("ORBITAL_E2E_NAMESPACE", "orbital-platform")
GRAFANA_AUTH = ("admin", "e2e-admin")  # e2e/monitoring-values.yaml
DASHBOARD_UID = "orbital"
# panels that must show data once an app has been built and deployed
PANELS_WITH_DATA = {
    "Apps running", "Builds in progress", "Last reconciler pass", "Apps by state",
    "Builds per 5 minutes", "Build duration", "Deploy time", "API requests",
    "Memory per replica", "Registry gateway",
}  # fmt: skip


@contextmanager
def port_forward(namespace: str, target: str, port: int) -> Iterator[str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        local = s.getsockname()[1]
    forward = subprocess.Popen(
        ["kubectl", "-n", namespace, "port-forward", target, f"{local}:{port}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{local}"
    try:
        for _ in range(60):
            try:
                httpx.get(url, timeout=2)
                break
            except httpx.TransportError:
                time.sleep(1)
        yield url
    finally:
        forward.terminate()
        forward.wait(10)


@pytest.fixture(scope="module")
def prometheus() -> Iterator[str]:
    with port_forward(MONITORING_NS, "svc/kps-prometheus", 9090) as url:
        yield url


@pytest.fixture(scope="module")
def grafana() -> Iterator[str]:
    with port_forward(MONITORING_NS, "svc/kps-grafana", 80) as url:
        yield url


@pytest.fixture(scope="module")
def app(tmp_path_factory) -> Iterator[str]:
    """A static app built and deployed by this run, deleted afterwards."""
    assert URL
    token = os.environ.get("ORBITAL_E2E_TOKEN")
    orbital = Orbital(URL, tmp_path_factory.mktemp("cli"), token=token)
    slug = f"e2e-mon-{uuid.uuid4().hex[:6]}"
    created = orbital(
        "apps", "create", slug, "--type", "static", "--repo", STATIC_REPO,
        "--branch", STATIC_BRANCH, "--output-dir", STATIC_OUTPUT_DIR,
        "--wait", "--timeout", "15m",
    )  # fmt: skip
    assert created.code == 0, created.stderr[-4000:]
    try:
        yield slug
    finally:
        orbital("apps", "delete", slug, "--yes", "--wait", "--timeout", "5m")


def query(prometheus: str, expr: str) -> list[dict]:
    r = httpx.get(f"{prometheus}/api/v1/query", params={"query": expr}, timeout=30)
    r.raise_for_status()
    return r.json()["data"]["result"]


def value(prometheus: str, expr: str) -> float | None:
    result = query(prometheus, expr)
    return float(result[0]["value"][1]) if result else None


def eventually(check: Callable[[], object], what: str, timeout: float = 240) -> object:
    """Polls until `check` returns something truthy (Prometheus scrapes every
    10 s and evaluates rules every 10 s, e2e/monitoring-values.yaml)."""
    deadline = time.monotonic() + timeout
    last: object = None
    while time.monotonic() < deadline:
        try:
            last = check()
        except (httpx.HTTPError, KeyError, IndexError) as e:
            last = e
        if last and not isinstance(last, Exception):
            return last
        time.sleep(5)
    pytest.fail(f"{what}: still {last!r} after {timeout}s")


def test_prometheus_scrapes_orbital_and_the_metrics_tell_the_apps_story(prometheus, app):
    sel = f'namespace="{ORBITAL_NS}"'
    for job in ("orbital-control-plane", "orbital-registry"):
        eventually(lambda job=job: value(prometheus, f'min(up{{{sel}, job="{job}"}})') == 1,
                   f"{job} scraped")  # fmt: skip
    eventually(
        lambda: (
            value(prometheus, f'max(orbital_app_state{{{sel}, app="{app}", state="running"}})') == 1
        ),
        f"{app} reported running",
    )
    builds, rollouts = "orbital_build_duration_seconds", "orbital_rollout_duration_seconds"
    checks = {
        "a build succeeded": f'sum({builds}_count{{{sel}, outcome="succeeded"}})',
        "a deploy was timed": f'sum({rollouts}_count{{{sel}, kind="deploy"}})',
        "the API is measured": f"sum(orbital_http_requests_total{{{sel}}})",
        "one reconciler": f"sum(orbital_reconciler_leader{{{sel}}})",
        "the gateway let builds in": (
            f'sum(orbital_registry_requests_total{{{sel}, principal="build", verdict="allowed"}})'
        ),
    }
    for what, expr in checks.items():
        eventually(lambda expr=expr: (value(prometheus, expr) or 0) >= 1, what)
    assert value(prometheus, f"sum(orbital_reconciler_leader{{{sel}}})") == 1
    # the reconciler's passes keep coming
    last_pass = f"max(orbital_reconciler_last_tick_timestamp_seconds{{{sel}}})"
    age = value(prometheus, f"time() - {last_pass}")
    assert age is not None and age < 120


def test_the_alerting_rules_load_and_evaluate(prometheus, app):
    def orbital_rules():
        groups = httpx.get(f"{prometheus}/api/v1/rules", timeout=30).json()["data"]["groups"]
        return [r for g in groups if g["name"] == "orbital" for r in g["rules"]]

    rules = eventually(orbital_rules, "the orbital rule group loaded")
    assert {r["name"] for r in rules} >= {
        "OrbitalControlPlaneDown", "OrbitalReconcilerStalled", "OrbitalTenantIsolationNotEnforced",
        "OrbitalAppDeployFailed", "OrbitalBuildDeniedByRegistry",
    }  # fmt: skip
    # every rule evaluates (a typo'd function or label matcher shows as an error)
    eventually(lambda: all(r.get("health") == "ok" for r in orbital_rules()),
               "every orbital rule healthy")  # fmt: skip
    healthy = {r["name"]: r for r in orbital_rules()}
    # a running platform raises none of the platform-down alerts
    platform_down = ("OrbitalControlPlaneDown", "OrbitalReconcilerStalled",
                     "OrbitalNoReconcilerLeader")  # fmt: skip
    for name in platform_down:
        assert healthy[name]["state"] == "inactive", (name, healthy[name])
    # minikube's CNI doesn't enforce NetworkPolicies (test_cli_cluster.py):
    # the isolation alert sees it (pending for its first 5 minutes)
    eventually(
        lambda: (
            orbital_rules()
            and {r["name"]: r["state"] for r in orbital_rules()}[
                "OrbitalTenantIsolationNotEnforced"
            ]
            in ("pending", "firing")
        ),
        "the tenant-isolation alert raised",
    )


def test_grafana_shows_the_dashboard_with_data(grafana, prometheus, app):
    def dashboard():
        url = f"{grafana}/api/dashboards/uid/{DASHBOARD_UID}"
        r = httpx.get(url, auth=GRAFANA_AUTH, timeout=30)
        return r.json()["dashboard"] if r.status_code == 200 else None

    board = eventually(dashboard, "Grafana's sidecar loaded the Orbital dashboard")
    datasource = next(
        d
        for d in httpx.get(f"{grafana}/api/datasources", auth=GRAFANA_AUTH, timeout=30).json()
        if d["type"] == "prometheus"
    )
    # let Prometheus collect a few minutes of the app's story first
    eventually(
        lambda: value(
            prometheus, f'sum(orbital_build_duration_seconds_count{{namespace="{ORBITAL_NS}"}})'
        ),
        "a build in Prometheus",
    )

    def run(panel: dict) -> tuple[list[str], bool]:
        """(errors, has data) of the panel's queries, as Grafana runs them."""
        queries = [
            {
                "refId": t["refId"],
                "datasource": {"type": "prometheus", "uid": datasource["uid"]},
                "expr": t["expr"].replace("$namespace", ORBITAL_NS),
                "instant": bool(t.get("instant")),
                "range": not t.get("instant"),
                "intervalMs": 15000,
                "maxDataPoints": 200,
            }
            for t in panel["targets"]
        ]
        r = httpx.post(f"{grafana}/api/ds/query", auth=GRAFANA_AUTH, timeout=60,
                       json={"from": "now-30m", "to": "now", "queries": queries})  # fmt: skip
        results = r.json().get("results", {})
        errors = [f"{ref}: {res['error']}" for ref, res in results.items() if res.get("error")]
        if r.status_code >= 400 and not errors:
            errors = [f"HTTP {r.status_code}: {r.text[:300]}"]
        data = any(
            any(len(v) for v in frame["data"]["values"])
            for res in results.values()
            for frame in res.get("frames", [])
            if frame.get("data", {}).get("values")
        )
        return errors, data

    panels = [p for p in board["panels"] if p["type"] != "row"]
    assert {p["title"] for p in panels} >= PANELS_WITH_DATA
    failures = {}
    for panel in panels:
        errors, _ = run(panel)
        if errors:
            failures[panel["title"]] = errors
    assert not failures, failures
    for title in PANELS_WITH_DATA:
        panel = next(p for p in panels if p["title"] == title)
        try:
            eventually(lambda panel=panel: run(panel)[1], f"panel {title!r} shows data")
        except pytest.fail.Exception:
            # what Prometheus itself has, to tell a dashboard problem from a scrape one
            for t in panel["targets"]:
                expr = t["expr"].replace("$namespace", ORBITAL_NS)
                for raw in (expr.replace("$__rate_interval", "2m"), _series_of(expr)):
                    r = httpx.get(f"{prometheus}/api/v1/query_range", timeout=30, params={
                        "query": raw, "start": time.time() - 1800, "end": time.time(),
                        "step": 15})  # fmt: skip
                    print(f"prometheus {raw!r}: {r.text[:1500]}")
            raise


def _series_of(expr: str) -> str:
    """The raw series a panel's expression reads (its first metric selector)."""
    import re

    match = re.search(r"([a-z_:]+)\{[^}]*\}", expr)
    return match.group(0) if match else expr
