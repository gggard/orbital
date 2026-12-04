"""Prometheus metrics of the control plane (issue #350), served by
GET /metrics (api/prometheus.py). docs/ADMIN.md, "Monitoring", lists them.

Two kinds:

- **events this process saw**, kept in memory (`REGISTRY`): builds, rollouts
  and wakes the reconciler finished, its passes, and the API's requests.
  Counters start from zero when the process starts; only the replica that
  runs the reconciler (orbital.leader) records reconciler events, and
  `orbital_reconciler_leader` says which one that is;
- **the platform's current state**, read from the database at each scrape
  (`state_metrics`): apps by state, the latest scan's findings. Every
  replica reports the same values, so dashboards take `max` across them.

(The per-app CPU/memory samples the console charts are a different thing:
orbital.k8s.metrics.)
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    GCCollector,
    Histogram,
    PlatformCollector,
    ProcessCollector,
    generate_latest,
)
from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.registry import Collector
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import __version__
from .models import App, AppState, AppType, Build, BuildPhase, ScanResult, ScanStatus, Severity

REGISTRY = CollectorRegistry(auto_describe=True)

# the process's own CPU, memory, open files and the Python runtime
ProcessCollector(registry=REGISTRY)
PlatformCollector(registry=REGISTRY)
GCCollector(registry=REGISTRY)

# a build takes minutes; a rollout or a wake, seconds to minutes
_BUILD_BUCKETS = (15, 30, 60, 120, 180, 300, 450, 600, 900, 1200, 1800, 3600)
_ROLLOUT_BUCKETS = (1, 2, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300, 600)

BUILD_DURATION = Histogram(
    "orbital_build_duration_seconds",
    "Builds this replica's reconciler finished, from start to image pushed (or failure).",
    ["app_type", "outcome"],
    buckets=_BUILD_BUCKETS,
    registry=REGISTRY,
)
ROLLOUT_DURATION = Histogram(
    "orbital_rollout_duration_seconds",
    "Time until an app runs: after its build (kind=deploy), after a reboot or new "
    "secrets (kind=restart), after a rollback to an earlier build (kind=rollback), or "
    "after a visitor woke it (kind=wake, what that visitor waits). outcome=failed when "
    "it ended in deploy_failed.",
    ["kind", "outcome"],
    buckets=_ROLLOUT_BUCKETS,
    registry=REGISTRY,
)
RECONCILER_LEADER = Gauge(
    "orbital_reconciler_leader",
    "1 when this replica runs the reconciler (one at a time, orbital.leader).",
    registry=REGISTRY,
)
TICK_DURATION = Histogram(
    "orbital_reconciler_tick_duration_seconds",
    "Duration of the reconciler's passes over every app.",
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60),
    registry=REGISTRY,
)
LAST_TICK = Gauge(
    "orbital_reconciler_last_tick_timestamp_seconds",
    "When this replica's reconciler last finished a pass.",
    registry=REGISTRY,
)
STEP_ERRORS = Counter(
    "orbital_reconciler_step_errors_total",
    "Reconciler steps that failed, by app (the app's error says why).",
    ["app"],
    registry=REGISTRY,
)
HTTP_REQUESTS = Counter(
    "orbital_http_requests_total",
    "API requests, by route template, method and status code.",
    ["method", "route", "status"],
    registry=REGISTRY,
)
HTTP_DURATION = Histogram(
    "orbital_http_request_duration_seconds",
    "API request latency, by route template and method.",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
    registry=REGISTRY,
)


def observe_build(build: Build, app_type: AppType) -> None:
    if build.finished_at is None or build.created_at is None:  # not stored yet
        return
    seconds = (_aware(build.finished_at) - _aware(build.created_at)).total_seconds()
    BUILD_DURATION.labels(app_type.value, build.phase.value).observe(max(seconds, 0))


def observe_rollout(kind: str, started: datetime, outcome: str) -> None:
    seconds = (datetime.now(UTC) - _aware(started)).total_seconds()
    ROLLOUT_DURATION.labels(kind, outcome).observe(max(seconds, 0))


class tick_timer:  # noqa: N801 - used as a context manager
    def __enter__(self) -> None:
        self._start = time.monotonic()

    def __exit__(self, *exc) -> None:
        TICK_DURATION.observe(time.monotonic() - self._start)
        if exc[0] is None:
            LAST_TICK.set(time.time())


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


# -- the platform's state, from the database ----------------------------------------


def state_metrics(session: Session) -> Iterator[Metric]:
    info = GaugeMetricFamily("orbital_info", "The control plane's version.", labels=["version"])
    info.add_metric([__version__], 1)
    yield info

    rows = session.execute(select(App.slug, App.app_type, App.state)).all()
    totals = {(s, t): 0 for s in AppState for t in AppType}
    per_app = GaugeMetricFamily(
        "orbital_app_state",
        "1 for each app, labelled with its current state (SPEC §6).",
        labels=["app", "app_type", "state"],
    )
    for slug, app_type, state in rows:
        totals[(state, app_type)] += 1
        per_app.add_metric([slug, app_type.value, state.value], 1)
    apps = GaugeMetricFamily(
        "orbital_apps", "Apps by state and type.", labels=["state", "app_type"]
    )
    for (state, app_type), count in totals.items():
        apps.add_metric([state.value, app_type.value], count)
    yield apps
    yield per_app

    active = session.scalar(
        select(func.count())
        .select_from(Build)
        .where(Build.phase.in_([BuildPhase.pending, BuildPhase.running]))
    )
    builds = GaugeMetricFamily("orbital_builds_in_progress", "Builds pending or running.")
    builds.add_metric([], active or 0)
    yield builds

    # each app's latest finished scan
    latest = (
        select(ScanResult.app_id, func.max(ScanResult.created_at).label("at"))
        .where(ScanResult.status == ScanStatus.succeeded)
        .group_by(ScanResult.app_id)
        .subquery()
    )
    scans = session.execute(
        select(App.slug, ScanResult)
        .join(
            latest,
            (ScanResult.app_id == latest.c.app_id) & (ScanResult.created_at == latest.c.at),
        )
        .join(App, App.id == ScanResult.app_id)
    ).all()
    vulns = GaugeMetricFamily(
        "orbital_app_vulnerabilities",
        "Findings of each app's latest successful image scan, by severity.",
        labels=["app", "severity"],
    )
    for slug, scan in scans:
        for severity in Severity:
            vulns.add_metric([slug, severity.value], getattr(scan, f"{severity.value}_count"))
    yield vulns


def render(session: Session) -> bytes:
    """The text exposition of both kinds of metrics."""

    class _State(Collector):
        def collect(self) -> Iterator[Metric]:
            return state_metrics(session)

    state = CollectorRegistry(auto_describe=False)
    state.register(_State())
    return generate_latest(REGISTRY) + generate_latest(state)
