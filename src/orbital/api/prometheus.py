"""Prometheus metrics: GET /metrics, in the text exposition format.

Served to anything that can reach the control plane's port, like /healthz:
the console doesn't proxy it, and the chart's NetworkPolicy admits only the
console and the ingress controller (allow your Prometheus there to scrape
it). What it reports is no secret from a tenant: an app that could read it
would have already shown, by connecting, that isolation isn't enforced.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse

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
    return PlainTextResponse(render(netpol.current(db, settings)), media_type=CONTENT_TYPE)
