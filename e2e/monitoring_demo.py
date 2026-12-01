"""Orbital's monitoring on a laptop: the local platform in demo mode, the
registry gateway's authorization check, a real Prometheus with the chart's
alerting rules and a real Grafana with the chart's dashboard, plus demo
traffic (apps deployed, redeployed, put to sleep and woken, a broken build,
image scans, registry pulls).

Used for the monitoring screenshots in docs/ADMIN.md (`make
docs-screenshots-monitoring`) and to try dashboard or alert changes without a
cluster. Needs `helm` (to render the alerting rules), Prometheus and Grafana:

    python e2e/monitoring_demo.py --prometheus /path/to/prometheus \\
        --grafana-home /path/to/grafana [--minutes 20] [--check] [--screenshots]

`--check` verifies every alerting rule evaluates and every dashboard query
runs (as e2e/test_cluster_monitoring.py does on a cluster); `--screenshots`
then takes the pictures (ui/screenshots/monitoring.spec.ts). Without either,
it serves until interrupted: Grafana at the printed URL (admin / admin).
"""

from __future__ import annotations

import argparse
import os
import random
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx
import yaml
from local_platform import LocalPlatform, free_port, local_platform

ROOT = Path(__file__).resolve().parent.parent
CHART = ROOT / "deploy" / "chart" / "orbital"
NAMESPACE = "orbital-platform"  # what the chart's ServiceMonitors would label
KEY, ADMIN_PASSWORD = "demo-key-" + "k" * 40, "demo-admin"
PROCESSES: list[subprocess.Popen] = []  # stopped on exit

APPS = [  # slug, kind, repo, branch
    ("sales-dashboard", "streamlit", "https://github.com/acme/sales-dashboard", "main"),
    ("handbook", "static", "https://github.com/acme/handbook", "main"),
    ("churn-model", "streamlit", "https://github.com/acme/churn-model", "main"),
    ("pipeline-health", "streamlit", "https://github.com/acme/pipeline-health", "main"),
    ("forecast", "streamlit", "https://github.com/acme/forecast", "main"),
    ("release-notes", "static", "https://github.com/acme/release-notes", "main"),
    ("pricing-sim", "streamlit", "https://github.com/acme/pricing-sim", "broken"),
    ("ops-runbook", "static", "https://github.com/acme/ops-runbook", "main"),
]  # fmt: skip


def wait_for(url: str, what: str, timeout: float = 60) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=2).status_code < 500:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"{what} didn't start ({url})")


def alerting_rules(workdir: Path) -> Path:
    """The chart's PrometheusRule, as a Prometheus rule file."""
    rendered = subprocess.run(
        ["helm", "template", "orbital", str(CHART), "-n", NAMESPACE,
         "--set", "secrets.encryptionKey=" + "a" * 43 + "=",
         "--set", "registry.internal.enabled=true",
         "--set", "monitoring.prometheusRule.enabled=true",
         "--show-only", "templates/monitoring.yaml"],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    rule = next(d for d in yaml.safe_load_all(rendered) if d and d["kind"] == "PrometheusRule")
    path = workdir / "rules.yml"
    path.write_text(yaml.safe_dump(rule["spec"]))
    return path


def start_prometheus(binary: str, workdir: Path, platform_url: str, gateway_port: int) -> str:
    port = free_port()
    host = platform_url.removeprefix("http://")
    config = {
        "global": {"scrape_interval": "5s", "evaluation_interval": "5s"},
        "rule_files": [str(alerting_rules(workdir))],
        # the labels the Prometheus Operator gives the chart's ServiceMonitors
        "scrape_configs": [
            {"job_name": "orbital-control-plane",
             "static_configs": [{"targets": [host], "labels": {
                 "namespace": NAMESPACE, "service": "orbital-control-plane",
                 "pod": "orbital-control-plane-7c9d5b8f4-x2kqp"}}]},
            {"job_name": "orbital-registry",
             "static_configs": [{"targets": [f"127.0.0.1:{gateway_port}"], "labels": {
                 "namespace": NAMESPACE, "service": "orbital-registry",
                 "pod": "orbital-registry-6b8f7d9c5-m4wzt"}}]},
        ],
    }  # fmt: skip
    (workdir / "prometheus.yml").write_text(yaml.safe_dump(config))
    PROCESSES.append(subprocess.Popen(
        [binary, f"--config.file={workdir / 'prometheus.yml'}",
         f"--storage.tsdb.path={workdir / 'tsdb'}", f"--web.listen-address=127.0.0.1:{port}"],
        stdout=(workdir / "prometheus.log").open("w"), stderr=subprocess.STDOUT,
    ))  # fmt: skip
    url = f"http://127.0.0.1:{port}"
    wait_for(f"{url}/-/ready", "Prometheus")
    return url


def start_grafana(home: str, workdir: Path, prometheus: str) -> str:
    port = free_port()
    provisioning = workdir / "grafana" / "provisioning"
    (provisioning / "datasources").mkdir(parents=True)
    (provisioning / "dashboards").mkdir()
    dashboards = workdir / "grafana" / "dashboards" / "Orbital"
    dashboards.mkdir(parents=True)
    (dashboards / "orbital.json").write_text(
        (CHART / "files" / "grafana-dashboard.json").read_text()
    )
    (provisioning / "datasources" / "prometheus.yaml").write_text(yaml.safe_dump({
        "apiVersion": 1,
        "datasources": [{"name": "Prometheus", "uid": "prometheus", "type": "prometheus",
                         "url": prometheus, "access": "proxy", "isDefault": True,
                         "jsonData": {"timeInterval": "5s"}}],
    }))  # fmt: skip
    (provisioning / "dashboards" / "orbital.yaml").write_text(yaml.safe_dump({
        "apiVersion": 1,
        "providers": [{"name": "orbital", "type": "file", "allowUiUpdates": False,
                       "options": {"path": str(dashboards.parent),
                                   "foldersFromFilesStructure": True}}],
    }))  # fmt: skip
    env = {
        **os.environ,
        "GF_PATHS_DATA": str(workdir / "grafana" / "data"),
        "GF_PATHS_LOGS": str(workdir / "grafana" / "logs"),
        "GF_PATHS_PLUGINS": str(workdir / "grafana" / "plugins"),
        "GF_PATHS_PROVISIONING": str(provisioning),
        "GF_SERVER_HTTP_ADDR": "127.0.0.1",
        "GF_SERVER_HTTP_PORT": str(port),
        "GF_SECURITY_ADMIN_PASSWORD": "admin",
        "GF_ANALYTICS_REPORTING_ENABLED": "false",
        "GF_ANALYTICS_CHECK_FOR_UPDATES": "false",
        "GF_NEWS_NEWS_FEED_ENABLED": "false",
        "GF_USERS_DEFAULT_THEME": "light",
    }
    PROCESSES.append(subprocess.Popen(
        [str(Path(home) / "bin" / "grafana"), "server", f"--homepath={home}"],
        env=env, stdout=(workdir / "grafana.log").open("w"), stderr=subprocess.STDOUT,
    ))  # fmt: skip
    url = f"http://127.0.0.1:{port}"
    wait_for(f"{url}/api/health", "Grafana", timeout=120)
    return url


def start_gateway(workdir: Path) -> tuple[str, int]:
    """The registry gateway's authorization check, with its metrics."""
    port, metrics_port = free_port(), free_port()
    PROCESSES.append(subprocess.Popen(
        [sys.executable, "-m", "orbital.registry_auth", "--port", str(port),
         "--metrics-port", str(metrics_port)],
        env={**os.environ, "ORBITAL_REGISTRY_AUTH_KEY": KEY,
             "ORBITAL_REGISTRY_ADMIN_PASSWORD": ADMIN_PASSWORD},
        stdout=(workdir / "gateway.log").open("w"), stderr=subprocess.STDOUT,
    ))  # fmt: skip
    wait_for(f"http://127.0.0.1:{metrics_port}/metrics", "the gateway's metrics")
    return f"http://127.0.0.1:{port}/authz", metrics_port


def record_isolation_enforced(db_url: str) -> None:
    """The NetworkPolicy check's result on a cluster whose CNI enforces them."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from orbital.k8s.netpol import CHECK_NAME
    from orbital.models import NetworkPolicyStatus, PlatformCheck

    with Session(create_engine(db_url)) as session, session.begin():
        session.merge(PlatformCheck(name=CHECK_NAME, status=NetworkPolicyStatus.enforced.value,
                                    detail="the probe was blocked"))  # fmt: skip


# -- demo traffic ---------------------------------------------------------------------


class Traffic(threading.Thread):
    """What a small team does over a working session."""

    def __init__(self, platform: LocalPlatform, gateway: str):
        super().__init__(daemon=True)
        self.platform, self.gateway = platform, gateway
        self.api = httpx.Client(base_url=platform.url, timeout=30)
        self.stop = threading.Event()
        self.rng = random.Random(350)
        self.ids: dict[str, str] = {}

    def run(self) -> None:
        started = time.monotonic()
        pending = list(APPS)
        while not self.stop.wait(1):
            elapsed = time.monotonic() - started
            # a new app every 45 s or so, then the team's daily work
            if pending and elapsed > 45 * (len(APPS) - len(pending)):
                self.create(*pending.pop(0))
            self.browse()
            self.registry()
            if self.ids and self.rng.random() < 0.05:
                self.redeploy()
            if self.ids and self.rng.random() < 0.04:
                self.sleep_and_wake()

    def create(self, slug: str, kind: str, repo: str, branch: str) -> None:
        body = {"slug": slug, "repo_url": repo, "branch": branch, "app_type": kind}
        body |= {"main_file": "app.py"} if kind == "streamlit" else {"output_dir": "dist"}
        r = self.api.post("/api/v1/apps", json=body)
        if r.status_code == 201:
            self.ids[slug] = r.json()["id"]
            if slug in ("churn-model", "pricing-sim", "sales-dashboard"):
                self.scan(slug)

    def browse(self) -> None:
        for _ in range(self.rng.randint(2, 8)):
            self.api.get("/api/v1/apps")
            if self.ids:
                app_id = self.rng.choice(list(self.ids.values()))
                self.api.get(f"/api/v1/apps/{app_id}")
                self.api.get(f"/api/v1/apps/{app_id}/{self.rng.choice(['builds', 'metrics'])}")
        if self.rng.random() < 0.1:
            self.api.get("/api/v1/apps/000000000000")  # a stale link: 404

    def redeploy(self) -> None:
        slug = self.rng.choice([s for s, *_ in APPS if s in self.ids and s != "pricing-sim"])
        self.api.post(f"/api/v1/apps/{self.ids[slug]}/deploy")

    def sleep_and_wake(self) -> None:
        slug = self.rng.choice(
            [
                s
                for s, kind, *_ in APPS
                if s in self.ids and kind == "streamlit" and s != "pricing-sim"
            ]
        )
        try:
            self.platform.set_state(slug, "sleeping")
        except Exception:  # noqa: BLE001 - mid-deploy; another time
            return
        time.sleep(self.rng.uniform(5, 20))
        self.api.post(f"/api/v1/apps/{self.ids[slug]}/wake")

    def scan(self, slug: str) -> None:
        """A finished image scan, as the reconciler records Trivy's."""
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session

        from orbital.models import ScanResult, ScanStatus

        counts = {"churn-model": (2, 7), "pricing-sim": (0, 3), "sales-dashboard": (0, 1)}[slug]
        with Session(create_engine(self.platform.db_url)) as session, session.begin():
            session.add(ScanResult(app_id=self.ids[slug], image="demo", status=ScanStatus.succeeded,
                                   critical_count=counts[0], high_count=counts[1],
                                   medium_count=4, low_count=11))  # fmt: skip

    def registry(self) -> None:
        """Nodes and builds pulling and pushing, and once a build reaching out."""
        from orbital import registry_auth as ra

        puller = "Basic " + ra.basic_auth(*ra.puller_credential(KEY))
        for slug, app_id in self.ids.items():
            build = "Basic " + ra.basic_auth(*ra.build_credential(KEY, app_id, 3600))
            for method, uri, auth in (
                ("GET", f"/v2/apps/{app_id}/manifests/latest", puller),
                ("HEAD", f"/v2/streamlit-base/blobs/sha256:{'0' * 64}", build),
                ("PATCH", f"/v2/apps/{app_id}/blobs/uploads/u", build),
            ):
                if self.rng.random() < 0.3:
                    self.authz(method, uri, auth)
            if slug == "pricing-sim" and self.rng.random() < 0.01:
                other = self.ids.get("churn-model", "0" * 12)
                self.authz("GET", f"/v2/apps/{other}/manifests/latest", build)
        if self.rng.random() < 0.05:
            self.authz("GET", "/v2/_catalog", None)

    def authz(self, method: str, uri: str, auth: str | None) -> None:
        headers = {"X-Original-Method": method, "X-Original-URI": uri}
        if auth:
            headers["Authorization"] = auth
        httpx.get(self.gateway, headers=headers, timeout=5)


# -- checks ---------------------------------------------------------------------------


def check(prometheus: str, grafana: str) -> list[str]:
    """What's wrong with the rules or the dashboard's queries (empty: nothing)."""
    problems = []
    groups = httpx.get(f"{prometheus}/api/v1/rules").json()["data"]["groups"]
    rules = [r for g in groups if g["name"] == "orbital" for r in g["rules"]]
    if not rules:
        problems.append("no orbital rule group")
    problems += [f"rule {r['name']}: {r.get('lastError')}" for r in rules if r["health"] != "ok"]
    board = httpx.get(f"{grafana}/api/dashboards/uid/orbital", auth=("admin", "admin")).json()
    for panel in board["dashboard"]["panels"]:
        if panel["type"] == "row":
            continue
        queries = [
            {"refId": t["refId"], "datasource": {"type": "prometheus", "uid": "prometheus"},
             "expr": t["expr"].replace("$namespace", NAMESPACE),
             "instant": bool(t.get("instant")), "range": not t.get("instant"),
             "intervalMs": 15000, "maxDataPoints": 200}
            for t in panel["targets"]
        ]  # fmt: skip
        r = httpx.post(f"{grafana}/api/ds/query", auth=("admin", "admin"), timeout=60,
                       json={"from": "now-30m", "to": "now", "queries": queries})  # fmt: skip
        results = r.json().get("results", {})
        errors = [res["error"] for res in results.values() if res.get("error")]
        frames = [f for res in results.values() for f in res.get("frames", [])]
        has_data = any(any(len(v) for v in f["data"]["values"]) for f in frames if f.get("data"))
        if errors or r.status_code >= 400:
            problems.append(f"panel {panel['title']!r}: {errors or r.text[:200]}")
        elif not has_data:
            problems.append(f"panel {panel['title']!r}: no data")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--prometheus", default="prometheus", help="the prometheus binary")
    parser.add_argument("--grafana-home", required=True, help="Grafana's home (has bin/grafana)")
    parser.add_argument("--minutes", type=float, default=20, help="of demo traffic")
    parser.add_argument("--check", action="store_true", help="verify rules and panels, then exit")
    parser.add_argument("--screenshots", action="store_true", help="take the docs screenshots")
    args = parser.parse_args()

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    with tempfile.TemporaryDirectory(prefix="orbital-monitoring-") as tmp:
        workdir = Path(tmp)
        # the NetworkPolicy check reports "enforced", as on a cluster whose CNI enforces them
        extra = {"ORBITAL_NETWORK_POLICY_ENABLED": "true",
                 "ORBITAL_NETWORK_POLICY_CHECK_ENABLED": "true"}  # fmt: skip
        with local_platform(workdir, demo=True, extra_env=extra) as platform:
            record_isolation_enforced(platform.db_url)
            gateway, gateway_metrics = start_gateway(workdir)
            prometheus = start_prometheus(args.prometheus, workdir, platform.url, gateway_metrics)
            grafana = start_grafana(args.grafana_home, workdir, prometheus)
            traffic = Traffic(platform, gateway)
            traffic.start()
            print(
                f"Grafana {grafana}/d/orbital (admin / admin), Prometheus {prometheus}", flush=True
            )
            stop.wait(args.minutes * 60)
            code = 0
            if args.check or args.screenshots:
                problems = check(prometheus, grafana)
                for problem in problems:
                    print("PROBLEM:", problem, file=sys.stderr)
                code = 1 if problems else 0
                print(f"checked: {len(problems)} problem(s)", flush=True)
            if args.screenshots and code == 0:
                code = subprocess.run(
                    ["npx", "playwright", "test", "-c", "playwright.monitoring.config.ts"],
                    cwd=ROOT / "ui",
                    env={**os.environ, "GRAFANA_URL": grafana, "PROMETHEUS_URL": prometheus},
                ).returncode
            if not (args.check or args.screenshots):
                stop.wait()
            traffic.stop.set()
            for process in PROCESSES:
                process.terminate()
                process.wait(10)
    return code


if __name__ == "__main__":
    sys.exit(main())
