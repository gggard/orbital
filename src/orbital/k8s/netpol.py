"""NetworkPolicy self-check (issue #336): are the chart's policies enforced?

The chart's default-deny NetworkPolicies are most of the isolation between
tenants (docs/ADMIN.md, "Network policies"), and a CNI that doesn't enforce
NetworkPolicy ignores them silently. So the reconciler periodically runs a
short-lived probe pod in the apps namespace, subject to the same policies as
every app, that tries to reach the control-plane Service. The connection must
be refused or time out; if it gets through, the policies aren't enforced.

The result is stored in the database (models.PlatformCheck), so every
control-plane replica reports the same status: in the admin overview (the
console's banner), on /metrics, and as a WARNING in the reconciler's log.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from kubernetes.client import ApiException, V1Pod
from sqlalchemy.orm import Session

from ..config import Settings
from ..db import session_scope
from ..models import NetworkPolicyStatus, PlatformCheck
from . import client

log = logging.getLogger(__name__)

CHECK_NAME = "network_policy"
PROBE_POD_NAME = "orbital-netpol-probe"
COMPONENT_LABEL = "app.orbital.io/component"

# The probe's own exit codes: "blocked" is the healthy outcome; any other exit
# (no shell, no wget, a crash) is a probe error, never read as either result.
EXIT_BLOCKED = 0
EXIT_REACHABLE = 3
# wget's own timeout, and an outer bound in case it hangs elsewhere (DNS)
CONNECT_TIMEOUT_SECONDS = 5
# "Connection refused" is ambiguous: a CNI that rejects instead of dropping,
# or a Service with no ready endpoint yet (kube-proxy rejects, e.g. while the
# control plane starts - seen in the cluster e2e). So the probe retries a
# refused connection for about a minute: if the control plane comes up, it
# gets through; a policy that rejects keeps refusing.
REFUSED_ATTEMPTS = 7
REFUSED_RETRY_SECONDS = 10
# The pod's activeDeadlineSeconds: time to pull the image, start, and probe.
PROBE_DEADLINE_SECONDS = 180
# On top of the deadline, before the reconciler gives up on the pod itself
# (e.g. it never got scheduled, so the deadline never started).
_GIVE_UP_GRACE_SECONDS = 60
# How soon to try again after a probe error (an image pull failure, RBAC
# missing...) instead of waiting a whole check interval.
ERROR_RETRY_SECONDS = 300
# The first probe waits this long after the reconciler starts, for the
# control plane to be ready behind its Service.
STARTUP_DELAY_SECONDS = 30

# $1: the control plane's /healthz URL. Writes what happened to the
# termination message, which the reconciler reads from the pod status.
PROBE_SCRIPT = f"""\
i=1
while :; do
  if out=$(timeout {CONNECT_TIMEOUT_SECONDS * 2} wget -q -T {CONNECT_TIMEOUT_SECONDS} \
-O /dev/null "$1" 2>&1); then
    echo "reached $1" > /dev/termination-log
    exit {EXIT_REACHABLE}
  fi
  case "$out" in *refused*) ;; *) break ;; esac
  [ "$i" -ge {REFUSED_ATTEMPTS} ] && break
  i=$((i + 1))
  sleep {REFUSED_RETRY_SECONDS}
done
echo "could not reach $1 (attempt $i): $out" | head -c 500 > /dev/termination-log
exit {EXIT_BLOCKED}
"""


MESSAGES = {
    NetworkPolicyStatus.pending: "Checking that NetworkPolicies are enforced.",
    NetworkPolicyStatus.enforced: (
        "NetworkPolicies are enforced: a probe pod in the apps namespace could not "
        "reach the control plane."
    ),
    NetworkPolicyStatus.not_enforced: (
        "Tenant isolation is not enforced: a probe pod in the apps namespace reached "
        "the control plane, so the cluster's network plugin (CNI) ignores "
        "NetworkPolicies. Apps can reach the control plane, each other and the rest "
        "of the cluster. Use a CNI that enforces NetworkPolicy, such as Calico or "
        "Cilium."
    ),
    NetworkPolicyStatus.disabled: (
        "Tenant isolation is not enforced: NetworkPolicies are disabled "
        "(networkPolicy.enabled=false), so apps can reach the control plane, each "
        "other and the rest of the cluster."
    ),
    NetworkPolicyStatus.not_checked: (
        "The NetworkPolicy check is turned off (networkPolicy.check.enabled=false): "
        "tenant isolation is left to the cluster."
    ),
    NetworkPolicyStatus.error: (
        "Could not check whether NetworkPolicies are enforced: the probe pod did not "
        "run to completion."
    ),
}


@dataclass(frozen=True)
class CheckResult:
    status: NetworkPolicyStatus
    detail: str | None = None
    checked_at: datetime | None = None

    @property
    def message(self) -> str:
        return MESSAGES[self.status]

    @property
    def isolated(self) -> bool | None:
        """False when tenant isolation is known not to be enforced."""
        if self.status in (NetworkPolicyStatus.not_enforced, NetworkPolicyStatus.disabled):
            return False
        if self.status == NetworkPolicyStatus.enforced:
            return True
        return None


def configured_status(settings: Settings) -> NetworkPolicyStatus | None:
    """The status settings alone decide, or None when the probe decides."""
    if not settings.network_policy_check_enabled:
        return NetworkPolicyStatus.not_checked
    if not settings.network_policy_enabled:
        return NetworkPolicyStatus.disabled
    return None


def probe_url(settings: Settings) -> str:
    return f"{settings.internal_base_url()}/healthz"


def probe_pod(settings: Settings) -> dict:
    """The probe pod: Pod Security "restricted", no service-account token, no
    Service links, small limits, a hard deadline. It carries no app-id label,
    so the apps namespace's NetworkPolicy (podSelector: {}) applies to it as
    to any app, and the orphan sweep leaves it alone."""
    labels = {
        "app.orbital.io/managed-by": "control-plane",
        COMPONENT_LABEL: "netpol-probe",
    }
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {
            "name": PROBE_POD_NAME,
            "namespace": settings.apps_namespace,
            "labels": labels,
        },
        "spec": {
            "restartPolicy": "Never",
            "activeDeadlineSeconds": PROBE_DEADLINE_SECONDS,
            "automountServiceAccountToken": False,
            "enableServiceLinks": False,
            "terminationGracePeriodSeconds": 0,
            "securityContext": {
                "runAsNonRoot": True,
                "runAsUser": 65534,
                "runAsGroup": 65534,
                "seccompProfile": {"type": "RuntimeDefault"},
            },
            "containers": [
                {
                    "name": "probe",
                    "image": settings.resolved_network_policy_probe_image(),
                    "command": ["sh", "-c", PROBE_SCRIPT, "netpol-probe", probe_url(settings)],
                    "securityContext": {
                        "allowPrivilegeEscalation": False,
                        "readOnlyRootFilesystem": True,
                        "capabilities": {"drop": ["ALL"]},
                    },
                    "resources": {
                        "requests": {"cpu": "10m", "memory": "16Mi"},
                        "limits": {"cpu": "100m", "memory": "32Mi"},
                    },
                }
            ],
        },
    }


def interpret(pod) -> CheckResult | None:
    """The outcome of a probe pod (a V1Pod), or None while it's still running."""
    status = pod.status
    phase = status.phase if status else None
    if phase not in ("Succeeded", "Failed"):
        return None
    terminated = None
    for cs in (status.container_statuses if status else None) or []:
        if cs.name == "probe" and cs.state and cs.state.terminated:
            terminated = cs.state.terminated
    if terminated is None:
        # e.g. DeadlineExceeded before the container ever ran (image pull)
        reason = " ".join(filter(None, [status.reason, status.message])) or phase
        return CheckResult(NetworkPolicyStatus.error, f"probe pod {phase.lower()}: {reason}")
    message = (terminated.message or "").strip() or None
    if terminated.exit_code == EXIT_REACHABLE:
        return CheckResult(NetworkPolicyStatus.not_enforced, message)
    if terminated.exit_code == EXIT_BLOCKED:
        return CheckResult(NetworkPolicyStatus.enforced, message)
    detail = f"probe exited with code {terminated.exit_code}"
    if terminated.reason:
        detail += f" ({terminated.reason})"
    if message:
        detail += f": {message}"
    return CheckResult(NetworkPolicyStatus.error, detail)


# -- stored result ---------------------------------------------------------------------


def record(result: CheckResult) -> None:
    with session_scope(write=True) as session:
        row = session.get(PlatformCheck, CHECK_NAME)
        if row is None:
            row = PlatformCheck(name=CHECK_NAME)
            session.add(row)
        row.status = result.status.value
        row.detail = result.detail
        row.checked_at = result.checked_at or datetime.now(UTC)


# the statuses a probe stores (the others follow from settings)
_PROBE_RESULTS = {
    NetworkPolicyStatus.enforced,
    NetworkPolicyStatus.not_enforced,
    NetworkPolicyStatus.error,
}


def current(session: Session, settings: Settings) -> CheckResult:
    """What the API reports: settings first, then the last stored probe result."""
    fixed = configured_status(settings)
    if fixed is not None:
        return CheckResult(fixed)
    row = session.get(PlatformCheck, CHECK_NAME)
    if row is None:
        return CheckResult(NetworkPolicyStatus.pending)
    try:
        status = NetworkPolicyStatus(row.status)
    except ValueError:  # written by a newer release
        return CheckResult(NetworkPolicyStatus.pending)
    if status not in _PROBE_RESULTS:  # stored before the settings changed
        return CheckResult(NetworkPolicyStatus.pending)
    return CheckResult(status, row.detail, row.checked_at)


# -- the probe's life cycle, driven by the reconciler's tick ---------------------------


class NetworkPolicyProbe:
    """Runs one probe pod at a time, across reconciler ticks, never blocking
    a tick: create the pod, then on later ticks read it until it finishes,
    record the result and delete it. The first probe starts shortly after
    the reconciler (STARTUP_DELAY_SECONDS), the next one a check interval
    after a result."""

    def __init__(self, settings: Settings, clock: Callable[[], float] = time.time):
        self.settings = settings
        self._clock = clock
        self._next_run = clock() + STARTUP_DELAY_SECONDS
        self._started: float | None = None

    def tick(self) -> None:
        if configured_status(self.settings) is not None:
            return
        now = self._clock()
        if self._started is None:
            if now >= self._next_run:
                self._start(now)
            return
        try:
            pod = client.core().read_namespaced_pod(PROBE_POD_NAME, self.settings.apps_namespace)
        except ApiException as e:
            if e.status != 404:
                raise
            # deleted from under us (by hand?): start over on the next tick
            self._started = None
            return
        result = interpret(pod)
        if result is None and now - self._started > (
            PROBE_DEADLINE_SECONDS + _GIVE_UP_GRACE_SECONDS
        ):
            result = CheckResult(
                NetworkPolicyStatus.error,
                f"probe pod did not finish within {PROBE_DEADLINE_SECONDS}s "
                f"(phase {pod.status.phase if pod.status else 'unknown'})",
            )
        if result is None:
            return
        self._finish(result, now)

    def _start(self, now: float) -> None:
        core = client.core()
        try:
            # the client validates this dict and sends it unchanged; the
            # V1Pod hint is stricter than what it accepts
            core.create_namespaced_pod(
                self.settings.apps_namespace, cast(V1Pod, probe_pod(self.settings))
            )
        except ApiException as e:
            if e.status == 409:
                # left over by a previous control plane: its result may be
                # stale (older settings or image), so remove it and probe anew
                self._delete()
                return
            self._report(
                CheckResult(
                    NetworkPolicyStatus.error,
                    f"could not create the probe pod: {e.status} {e.reason}",
                )
            )
            self._next_run = now + ERROR_RETRY_SECONDS
            return
        self._started = now

    def _finish(self, result: CheckResult, now: float) -> None:
        # recorded before the pod goes: if the database write fails, the
        # next tick reads the same pod again
        self._report(result)
        self._started = None
        interval = self.settings.network_policy_check_interval_seconds
        if result.status == NetworkPolicyStatus.error:
            interval = min(ERROR_RETRY_SECONDS, interval)
        self._next_run = now + interval
        self._delete()

    def _delete(self) -> None:
        try:
            client.core().delete_namespaced_pod(PROBE_POD_NAME, self.settings.apps_namespace)
        except ApiException as e:
            if e.status != 404:
                raise

    def _report(self, result: CheckResult) -> None:
        record(result)
        detail = f" ({result.detail})" if result.detail else ""
        if result.status == NetworkPolicyStatus.not_enforced:
            log.warning(
                'SECURITY: %s See docs/ADMIN.md, "Network policies".%s',
                result.message,
                detail,
            )
        elif result.status == NetworkPolicyStatus.error:
            log.warning("%s%s", result.message, detail)
        else:
            log.info("%s%s", result.message, detail)
