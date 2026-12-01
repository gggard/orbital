"""Prometheus metrics: GET /metrics, in the text exposition format
(orbital.telemetry; docs/ADMIN.md, "Monitoring").

No authentication, like /healthz, so Prometheus can scrape it. What keeps it
in the cluster: the console doesn't proxy it, an app's address never serves
it (api/wake.py), and the chart's NetworkPolicy admits only the console, the
ingress controller and `monitoring.scrapeFrom`. It names apps and counts
their image vulnerabilities, so where NetworkPolicies aren't enforced
(orbital_tenant_isolation_enforced 0), any pod in the cluster can read it.
"""

import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse

from .. import telemetry
from ..config import Settings, get_settings
from ..db import DbSession
from ..k8s import netpol
from ..models import NetworkPolicyStatus

router = APIRouter(tags=["metrics"])

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def render(result: netpol.CheckResult) -> str:
    lines = [
        "# HELP orbital_network_policy_status NetworkPolicy self-check "
        '(docs/ADMIN.md, "Network policies"): 1 for the current status.',
        "# TYPE orbital_network_policy_status gauge",
    ]
    lines += [
        f'orbital_network_policy_status{{status="{s.value}"}} {int(s == result.status)}'
        for s in NetworkPolicyStatus
    ]
    lines += [
        "# HELP orbital_tenant_isolation_enforced 1 when the NetworkPolicy self-check "
        "found tenant isolation enforced, 0 when it is not (policies ignored by the "
        "CNI, or disabled); absent while unknown.",
        "# TYPE orbital_tenant_isolation_enforced gauge",
    ]
    if result.isolated is not None:
        lines.append(f"orbital_tenant_isolation_enforced {int(result.isolated)}")
    if result.checked_at is not None:
        lines += [
            "# HELP orbital_network_policy_last_check_timestamp_seconds When the "
            "NetworkPolicy probe last finished.",
            "# TYPE orbital_network_policy_last_check_timestamp_seconds gauge",
            "orbital_network_policy_last_check_timestamp_seconds "
            f"{result.checked_at.timestamp():.0f}",
        ]
    return "\n".join(lines) + "\n"


@router.get("/metrics", response_class=PlainTextResponse)
def prometheus_metrics(
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
):
    """The control plane's metrics (orbital.telemetry, docs/ADMIN.md
    "Monitoring") and the NetworkPolicy check's."""
    body = telemetry.render(db) + render(netpol.current(db, settings)).encode()
    return PlainTextResponse(body, media_type=CONTENT_TYPE)


async def http_metrics_middleware(request: Request, call_next):
    """orbital_http_requests_total / _duration_seconds, by route template (not
    the raw path, which would make a series per app id)."""
    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        template = getattr(route, "path", None) or "unmatched"
        method = request.method
        telemetry.HTTP_REQUESTS.labels(method, template, str(status)).inc()
        telemetry.HTTP_DURATION.labels(method, template).observe(time.perf_counter() - start)
