"""Control loop driving apps from desired state (DB) to actual state (cluster).

The reconciler is the only component that writes to Kubernetes (SPEC §5.1).
"""

import json
import logging
import threading
import time
from datetime import UTC, datetime
from typing import cast

from kubernetes.client import (
    ApiException,
    V1Job,
    V1ObjectMeta,
    V1PersistentVolumeClaim,
    V1Secret,
    V1Service,
)
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.orm import object_session

from .. import activity, db, gitcred, telemetry
from ..config import get_settings
from ..db import session_scope
from ..gitutil import GitError, resolve_branch_head
from ..leader import LeaderLock
from ..models import (
    RESTARTABLE_STATES,
    App,
    AppState,
    AppType,
    Build,
    BuildPhase,
    BuildTrigger,
    GitCredentialScope,
    PendingAction,
    ScanResult,
    ScanStatus,
    Severity,
    ensure_aware,
)
from . import builder, client, digests, metrics, netpol, resources, scanner
from .inspect import build_log_tail, scan_log

log = logging.getLogger(__name__)

# the order a pass steps through the apps: no app's outcome depends on it, but
# a fixed one keeps runs reproducible (tests/test_reconciler_model.py replays)
_STEP_ORDER = (App.created_at, App.id)

# Grace period on top of build_timeout_seconds before the reconciler's own
# stuck-build fallback kicks in - gives the Job's activeDeadlineSeconds (set
# to build_timeout_seconds, see builder.build_job) a chance to surface its
# own "Failed"/DeadlineExceeded condition normally before we step in.
_BUILD_TIMEOUT_GRACE_SECONDS = 120

# Marker prefix so a synthetic error from an unhandled step() exception can
# be told apart from an explicit build_failed/deploy_failed message and
# cleared automatically once the app reconciles cleanly again.
_RECONCILER_ERROR_PREFIX = "reconciler error:"

# Recent-activity event text for a build that ended in build_failed, however
# it got there (commit resolution error, missing build record, Job failure).
_BUILD_FAILED_EVENT = "build failed"

# How often to sweep apps_namespace for orphaned Deployment/Service/Ingress/
# Secret/PersistentVolumeClaim objects whose app-id label has no matching row in the DB (#23) -
# a namespace-wide list on every 3s tick would be wasteful, and this is a
# slow-drift safety net rather than something that needs tight latency.
_GC_INTERVAL_SECONDS = 60.0

# Same grace-period reasoning as _BUILD_TIMEOUT_GRACE_SECONDS, applied to
# scan jobs' own activeDeadlineSeconds.
_SCAN_TIMEOUT_GRACE_SECONDS = 60

_APP_ID_LABEL = "app.orbital.io/app-id"

# An app's Ingress is rewritten when one of these differs (_ensure_ingress)
_CONTROL_PLANE_ANNOTATIONS = (resources.AUTH_URL, resources.MIRROR_TARGET)

# The build pod's init container that clones the repository: its
# termination message is the commit's author and subject (scripts.FETCH_SH)
_FETCH_CONTAINER = "fetch"
# Build.commit_message and Build.commit_author's column lengths
_COMMIT_MESSAGE_LENGTH = 500
_COMMIT_AUTHOR_LENGTH = 255
# the builds a person queues: Build.requested_by names them (issue #399)
_PERSON_TRIGGERS = frozenset(
    {BuildTrigger.create, BuildTrigger.manual, BuildTrigger.settings, BuildTrigger.repo_change}
)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _not_found_ok(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ApiException as e:
        if e.status != 404:
            raise
        return None


def _apply(create_fn, replace_fn, name: str, namespace: str, body: dict):
    try:
        create_fn(namespace, body)
    except ApiException as e:
        if e.status != 409:
            raise
        replace_fn(name, namespace, body)


def _api_message(e: ApiException) -> str:
    """The message of a Kubernetes API error (its Status body), else its reason."""
    try:
        message = json.loads(e.body or "")["message"]
    except (ValueError, KeyError, TypeError):
        message = None
    return str(message or e.reason or e.status)


def _one_line(text: str, limit: int) -> str | None:
    """`text` (repository content) as one line of printable characters, at
    most `limit` long; None when nothing is left."""
    printable = "".join(c if c.isprintable() else " " for c in text)
    return " ".join(printable.split())[:limit] or None


def _fetch_report(build_id: str, settings) -> str | None:
    """The termination message of the build's fetch container: the commit's
    author and subject (scripts.FETCH_SH). None when the build's pod is
    gone, or the fetch didn't get that far."""
    pods = client.core().list_namespaced_pod(
        settings.builds_namespace, label_selector=f"app.orbital.io/build-id={build_id}"
    )
    for pod in pods.items:
        for status in (pod.status and pod.status.init_container_statuses) or []:
            terminated = status.state and status.state.terminated
            if status.name == _FETCH_CONTAINER and terminated and terminated.message:
                return terminated.message
    return None


def _job_outcome(job) -> tuple[str, str | None]:
    """Classify a build Job's status as "running", "succeeded", or "failed".

    Job conditions are set on a separate controller reconcile from the one
    that observes the pod's terminal state, and can lag behind it.
    status.succeeded/status.failed are bumped as soon as the pod itself
    finishes, so they're checked as a more timely fallback rather than
    waiting on "Complete"/"Failed" conditions to show up.
    """
    for cond in job.status.conditions or []:
        if cond.type == "Complete" and cond.status == "True":
            return "succeeded", None
        if cond.type == "Failed" and cond.status == "True":
            return "failed", cond.message or _BUILD_FAILED_EVENT
    if (job.status.succeeded or 0) >= 1:
        return "succeeded", None
    if (job.status.failed or 0) >= 1:
        return "failed", "build job failed"
    return "running", None  # pragma: no mutate (callers act on "succeeded"/"failed" only)


def _mounts_git_credential(job) -> bool:
    """Whether a build Job's pod mounts a git credential Secret."""
    template = getattr(getattr(job, "spec", None), "template", None)
    volumes = getattr(getattr(template, "spec", None), "volumes", None)
    return any(v.name == "git-credential" for v in volumes or [])


class Reconciler:
    def __init__(self):
        self.settings = get_settings()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None  # pragma: no mutate ("" is as falsy)
        # (any time long past: the first pass samples and sweeps)
        self._last_sample = 0.0  # pragma: no mutate
        self._last_gc = 0.0  # pragma: no mutate
        self._leader: LeaderLock | None = None
        self._netpol_probe = netpol.NetworkPolicyProbe(self.settings)
        # app id -> (kind, start) of each rollout under way, for
        # orbital_rollout_duration_seconds; in memory, so a rollout under way
        # when the reconciler moves to another replica isn't measured
        self._rollouts: dict[str, tuple[str, datetime]] = {}

    # -- lifecycle ---------------------------------------------------------

    def start(self):
        self.ensure_setup()
        self._thread = threading.Thread(target=self._run, daemon=True, name="reconciler")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)
        if self._leader is not None:
            self._leader.release()

    def _run(self):
        log.info("reconciler started (interval=%ss)", self.settings.reconcile_interval)
        # with several replicas (PostgreSQL), only the lock holder reconciles
        # (orbital.leader); the others keep sampling metrics for their API
        self._leader = LeaderLock(db.get_engine())
        # standby_logged only keeps the "standing by" line to one per stint
        standby_logged = False  # pragma: no mutate
        while not self._stop.is_set():
            try:
                if self._leader.acquire():
                    standby_logged = False  # pragma: no mutate
                    telemetry.RECONCILER_LEADER.set(1)
                    with telemetry.tick_timer():
                        self.tick()
                else:
                    telemetry.RECONCILER_LEADER.set(0)
                    if not standby_logged:  # pragma: no mutate
                        log.info("another replica runs the reconciler; standing by")
                        standby_logged = True  # pragma: no mutate
                    self.sample_only()
            except Exception:
                log.exception("reconcile tick failed")
            self._stop.wait(self.settings.reconcile_interval)

    def sample_only(self):
        """A standby replica's tick: no changes, just this replica's metrics
        (served by its own API, see docs/ADMIN.md)."""
        with session_scope() as session:
            self._sample_metrics(session.scalars(select(App)).all())

    def ensure_setup(self):
        client.ensure_namespace(self.settings.apps_namespace)
        client.ensure_namespace(self.settings.builds_namespace)
        if self.settings.scan_enabled:
            client.ensure_namespace(self.settings.scans_namespace)
        if self.settings.registry_auth_key:  # the nodes' credential for app images
            pull_secret = resources.registry_pull_secret(self.settings)
            _apply(
                client.core().create_namespaced_secret,
                client.core().replace_namespaced_secret,
                pull_secret["metadata"]["name"],
                self.settings.apps_namespace,
                pull_secret,
            )
        cm = builder.build_support_configmap(self.settings)
        _apply(
            client.core().create_namespaced_config_map,
            client.core().replace_namespaced_config_map,
            cm["metadata"]["name"],
            self.settings.builds_namespace,
            cm,
        )
        # trusted CA certificates (issue #386, orbital.tls), for scan pods
        # and, when the admin extends them to apps, app pods. Kept when the
        # setting goes: apps deployed with it still mount it.
        trust: list[tuple[str, str]] = []
        if self.settings.scan_enabled:
            trust.append((self.settings.scans_namespace, scanner.scan_trust(self.settings)))
        if self.settings.trusted_ca_apps:
            trust.append((self.settings.apps_namespace, self.settings.trusted_ca))
        for namespace, extra in trust:
            if extra:
                cm = resources.trusted_ca_configmap(namespace, extra)
                _apply(
                    client.core().create_namespaced_config_map,
                    client.core().replace_namespaced_config_map,
                    cm["metadata"]["name"],
                    namespace,
                    cm,
                )
        if self.settings.hibernation_enabled and self.settings.control_plane_service_host:
            svc = resources.wake_service(self.settings)
            _apply(
                client.core().create_namespaced_service,
                client.core().replace_namespaced_service,
                svc["metadata"]["name"],
                self.settings.apps_namespace,
                svc,
            )
            endpoints = resources.wake_endpoints(self.settings)
            if endpoints is not None:
                _apply(
                    client.core().create_namespaced_endpoints,
                    client.core().replace_namespaced_endpoints,
                    endpoints["metadata"]["name"],
                    self.settings.apps_namespace,
                    endpoints,
                )

    # -- reconcile ---------------------------------------------------------

    def tick(self):
        """One short transaction per app, each re-reading its app under a row
        lock. The tick used to load every app up front and commit once at the
        end, writing decisions made on a snapshot that could be seconds old:
        a delete committed mid-tick was overwritten (PostgreSQL) or failed the
        tick with `database is locked` (SQLite) - tests/test_concurrency.py."""
        with session_scope() as session:
            app_ids = session.scalars(select(App.id).order_by(*_STEP_ORDER)).all()
        apps: list[App] = []
        for app_id in app_ids:
            with session_scope(write=True) as session:
                # FOR UPDATE: an API change to this app waits for this step,
                # and this step sees any change committed before it
                app = session.get(App, app_id, with_for_update=True)
                if app is None:  # deleted since the list was read
                    continue
                self._reconcile(session, app)
                session.flush()
                if sa_inspect(app).persistent:  # not deleted by its step
                    apps.append(app)
        # after the steps are committed: a failure here used to roll back the
        # whole tick, orphaning build Jobs it had already created (found by
        # tests/test_reconciler_model.py)
        try:
            self._sample_metrics(apps)
            self._gc_orphaned_resources(apps)
        except Exception:
            log.exception("metrics sampling / orphan sweep failed; retrying next tick")
        # the NetworkPolicy self-check's probe pod (issue #336): starts on the
        # first tick, then every network_policy_check_interval_seconds
        try:
            self._netpol_probe.tick()
        except Exception:
            log.exception("NetworkPolicy check failed; retrying next tick")

    def _reconcile(self, session, app: App) -> None:
        try:
            # a savepoint: a step that fails halfway rolls back its own
            # writes (e.g. a Build whose Job couldn't be created) and nothing else
            with session.begin_nested():
                self.step(session, app)
        except Exception as e:
            log.exception("reconcile failed for app %s (%s)", app.slug, app.id)
            telemetry.STEP_ERRORS.labels(app.slug).inc()
            # surface it instead of silently leaving the app's state
            # (and updated_at) frozen with no visible explanation.
            # str(e), not repr(e): ApiException overrides __str__ with the
            # HTTP status/reason/body but not __repr__, which would otherwise
            # collapse to a useless "ApiException()".
            detail = self._redact(app, str(e).strip() or repr(e))
            app.error = f"{_RECONCILER_ERROR_PREFIX} {type(e).__name__}: {detail}"
        else:
            if app.error and app.error.startswith(_RECONCILER_ERROR_PREFIX):
                app.error = None

    def _sample_metrics(self, apps: list[App]):
        now = time.time()
        if now - self._last_sample < metrics.SAMPLE_INTERVAL:
            return
        self._last_sample = now
        for app in apps:
            if app.state != AppState.running:
                continue
            try:
                sample = metrics.fetch_app_usage(app.id, self.settings)
            except Exception:
                log.exception("metrics sampling failed for app %s", app.slug)
            else:
                if sample is not None:
                    metrics.store.add(app.id, sample)
            # independent of the metrics-server-backed usage sample above, so
            # a missing metrics-server doesn't also hide restart counts
            try:
                restarts = metrics.fetch_pod_restarts(app.id, self.settings)
            except Exception:
                log.exception("restart-count sampling failed for app %s", app.slug)
            else:
                if restarts is not None:
                    metrics.restart_counts.set(app.id, restarts)
        self._sample_volumes(apps)

    def _sample_volumes(self, apps: list[App]) -> None:
        """Running apps' volume usage (issue #360), one Prometheus query for
        them all; a sleeping app keeps its last known usage."""
        claims = {
            resources.name_for(app): app.id
            for app in apps
            if app.state == AppState.running and app.storage_size
        }
        if not claims:
            return
        for claim, usage in (metrics.fetch_volume_usage(self.settings) or {}).items():
            if claim in claims:
                metrics.volume_usage.set(claims[claim], usage)

    def _gc_orphaned_resources(self, apps: list[App]):
        """Delete apps_namespace Deployment/Service/Ingress/Secret/
        PersistentVolumeClaim objects whose app-id label has no matching row
        in the DB (#23). A volume goes too, with its data (issue #360): it
        belongs to an app that no longer exists.

        These become permanently orphaned when the DB and cluster state
        drift apart (e.g. the DB is reset without the cluster following, or
        _delete_app raises after deleting some but not all of an app's
        resources) - nothing else ever revisits them, and a leftover
        Ingress in particular can permanently block a new app from ever
        claiming the same slug/host again.

        Safe by construction: an app's DB row is created before any of its
        cluster resources (see _start_build/_deploy), so a resource is only
        ever a GC candidate once its owning app is truly gone from the DB,
        never while it's mid-creation.
        """
        now = time.time()
        if now - self._last_gc < _GC_INTERVAL_SECONDS:  # pragma: no mutate (float clock: < or <=)
            return
        self._last_gc = now

        live_ids = {app.id for app in apps}
        ns = self.settings.apps_namespace
        resource_kinds = (
            (
                "Deployment",  # pragma: no mutate (only names the kind in the log line)
                client.apps_v1().list_namespaced_deployment,
                client.apps_v1().delete_namespaced_deployment,
            ),
            (
                "Service",  # pragma: no mutate (only names the kind in the log line)
                client.core().list_namespaced_service,
                client.core().delete_namespaced_service,
            ),
            (
                "Ingress",  # pragma: no mutate (only names the kind in the log line)
                client.networking().list_namespaced_ingress,
                client.networking().delete_namespaced_ingress,
            ),
            (
                "Secret",  # pragma: no mutate (only names the kind in the log line)
                client.core().list_namespaced_secret,
                client.core().delete_namespaced_secret,
            ),
            (
                "PersistentVolumeClaim",  # pragma: no mutate (only names the kind in the log line)
                client.core().list_namespaced_persistent_volume_claim,
                client.core().delete_namespaced_persistent_volume_claim,
            ),
        )
        for kind, list_fn, delete_fn in resource_kinds:
            # (the selector only spares listing objects without the label, which the
            # loop skips anyway)
            for item in list_fn(ns, label_selector=_APP_ID_LABEL).items:  # pragma: no mutate
                if item.metadata is None:
                    continue
                app_id = (item.metadata.labels or {}).get(_APP_ID_LABEL)
                if app_id and app_id not in live_ids:
                    _not_found_ok(delete_fn, item.metadata.name, ns)
                    log.warning(
                        "gc: deleted orphaned %s %s (app-id=%s has no matching app)",
                        kind,
                        item.metadata.name,
                        app_id,
                    )

    def step(self, session, app: App):
        # deleting is final (SPEC §6), whatever else was requested since
        if app.pending_action == PendingAction.delete or app.state == AppState.deleting:
            self._delete_app(session, app)
            return

        if app.pending_action == PendingAction.deploy and app.state != AppState.building:
            self._start_build(session, app)
            return

        if app.pending_action == PendingAction.rollback and app.state != AppState.building:
            self._rollback(session, app)
            return

        if app.state == AppState.building:
            self._check_build(session, app)
            return

        if app.state == AppState.deploying:
            self._check_rollout(session, app)

        if app.state == AppState.running:
            self._ensure_ingress(app)
            self._ensure_base_path(app)
            self._maybe_hibernate(session, app)

        if app.state == AppState.sleeping:
            self._ensure_ingress(app)
            self._maybe_wake(session, app)

        if app.state in RESTARTABLE_STATES:
            self._maybe_restart(app)

        if app.pending_action == PendingAction.none and app.state not in (
            AppState.created,
            AppState.building,
            AppState.deploying,
            AppState.deleting,
        ):
            self._maybe_poll_git(session, app)
            self._maybe_scan(session, app)

    def _maybe_restart(self, app: App):
        """A requested reboot, or new secrets to roll out."""
        if app.pending_action == PendingAction.reboot:
            app.pending_action = PendingAction.none
            self._restart(app)
            app.state = AppState.deploying
            self._rollout_started(app, "restart")
        elif app.secrets_dirty and app.current_image:
            # re-apply the whole deployment: the secret volume mount may not
            # exist yet if the app was first deployed without secrets
            self._deploy(app)
            app.secrets_dirty = False
            app.state = AppState.deploying
            self._rollout_started(app, "restart")

    # -- git credentials (issue #356) -----------------------------------------

    def _git_auth(self, app: App) -> gitcred.GitAuth | None:
        """The app's git credential, decrypted, after checking (again: the
        API did on attach) that its repository is on the credential's host."""
        cred = app.git_credential
        if cred is None:
            return None
        gitcred.check_repo(cred.kind, cred.host, app.repo_url)
        auth = gitcred.auth_for(cred, self.settings)
        cred.last_used_at = datetime.now(UTC)
        return auth

    def _resolve_head(self, app: App, auth: gitcred.GitAuth | None) -> str:
        options: dict = {}
        if auth is not None:
            options["auth"] = auth
        if self.settings.trusted_ca:  # trusted CA certificates (orbital.tls)
            options["trusted_ca"] = self.settings.trusted_ca
        return resolve_branch_head(app.repo_url, app.branch, **options)

    def _redact(self, app: App, text: str) -> str:
        """`text` (an error, a build log) without the app's git credential."""
        return gitcred.redact_credential(app.git_credential, text, self.settings)

    def _delete_git_secret(self, build_id: str) -> None:
        _not_found_ok(
            client.core().delete_namespaced_secret,
            builder.git_secret_name(build_id),
            self.settings.builds_namespace,
        )

    def _create_build_job(
        self, app: App, build: Build, base_image: str, auth: gitcred.GitAuth | None
    ) -> None:
        """The build Job and, for a private repository, its credential
        Secret: created first (so the pod doesn't wait for it), then owned
        by the Job, so that it goes with the Job whatever happens."""
        ns = self.settings.builds_namespace
        job = builder.build_job(app, build, self.settings, base_image, auth)
        body = cast(V1Job, job)  # pragma: no mutate (cast is typing only)
        if auth is None:
            client.batch().create_namespaced_job(ns, body)
            return
        secret = builder.git_credential_secret(app, build, auth, self.settings)
        secret_body = cast(V1Secret, secret)  # pragma: no mutate (cast is typing only)
        client.core().create_namespaced_secret(ns, secret_body)
        try:
            created = client.batch().create_namespaced_job(ns, body)
        except Exception:
            self._delete_git_secret(build.id)
            raise
        # the API returns the Job it created, metadata included; the uid is
        # None only from the tests' in-memory cluster (no owner then)
        uid = cast(V1ObjectMeta, created.metadata).uid  # pragma: no mutate (cast is typing only)
        if uid:
            owner = {"apiVersion": "batch/v1", "kind": "Job", "name": job["metadata"]["name"],
                     "uid": uid, "blockOwnerDeletion": False}  # fmt: skip
            client.core().patch_namespaced_secret(
                secret["metadata"]["name"], ns, {"metadata": {"ownerReferences": [owner]}}
            )

    # -- build -------------------------------------------------------------

    def _start_build(self, session, app: App):
        try:
            auth = self._git_auth(app)
            # a pinned app builds its commit (issue #355), else the branch head
            sha = app.pinned_commit or self._resolve_head(app, auth)
        except (GitError, gitcred.CredentialError) as e:
            app.state = AppState.build_failed
            app.pending_action = PendingAction.none
            app.error = self._redact(app, str(e))
            log.warning("commit resolution failed for %s: %s", app.slug, app.error)
            activity.record(
                session, app.slug, _BUILD_FAILED_EVENT, "error", app.requested_by or "reconciler"
            )
            app.requested_by = None
            app.deploy_trigger = None
            return

        # (static apps have no python_version: the test only says so)
        kind = digests.base_image_kind(
            None if app.app_type == AppType.static else app.python_version  # pragma: no mutate
        )
        try:
            base_image = digests.base_image(
                kind, builder.configured_base_image(app, self.settings), self.settings
            )
        except digests.BaseImageNotReady as e:
            app.state = AppState.build_failed
            app.pending_action = PendingAction.none
            app.error = str(e)
            log.warning("build not started for %s: %s", app.slug, e)
            activity.record(
                session, app.slug, _BUILD_FAILED_EVENT, "error", app.requested_by or "reconciler"
            )
            app.requested_by = None
            app.deploy_trigger = None
            return

        trigger = app.deploy_trigger
        build = Build(
            app_id=app.id,
            commit_sha=sha,
            phase=BuildPhase.running,
            repo_url=app.repo_url,
            trigger=trigger,
            requested_by=app.requested_by if trigger in _PERSON_TRIGGERS else None,
        )
        session.add(build)
        session.flush()
        # by tag until the build reports what it pushed (_succeed_build)
        build.image = self.settings.app_image(app.id, build.id, pull=True)

        self._create_build_job(app, build, base_image, auth)

        app.state = AppState.building
        app.pending_action = PendingAction.none
        app.deploy_trigger = None
        app.current_build_id = build.id
        app.error = None
        log.info("build %s started for app %s at %s", build.id, app.slug, sha[:10])
        activity.record(
            session, app.slug, "build started", "warning", app.requested_by or "reconciler"
        )

    def _check_build(self, session, app: App):
        build = session.get(Build, app.current_build_id)
        if build is None:
            app.state = AppState.build_failed
            app.error = "build record missing"
            activity.record(
                session, app.slug, _BUILD_FAILED_EVENT, "error", app.requested_by or "reconciler"
            )
            app.requested_by = None
            return

        job = _not_found_ok(
            client.batch().read_namespaced_job,
            f"build-{build.id}",
            self.settings.builds_namespace,
        )
        if job is None:
            self._fail_build(session, build, app, "build job not found (expired or deleted)")
            return

        outcome, message = _job_outcome(job)
        if outcome != "running" and _mounts_git_credential(job):
            # the clone is long done: the credential needn't wait for the
            # Job's TTL (build_ttl_seconds keeps it for its logs)
            self._delete_git_secret(build.id)
        if outcome == "succeeded":
            self._succeed_build(build, app)
            return
        if outcome == "failed":
            assert message is not None
            tail = build_log_tail(build.id, self.settings)
            self._fail_build(session, build, app, message, tail)
            return

        # Last-resort safety net: if the Job has reported no terminal signal
        # at all well past its own activeDeadlineSeconds, don't leave the app
        # stuck in "building" forever - fail it so it's visible and can be
        # retried.
        elapsed = (datetime.now(UTC) - ensure_aware(build.created_at)).total_seconds()
        timeout = self.settings.build_timeout_seconds + _BUILD_TIMEOUT_GRACE_SECONDS
        if elapsed > timeout:
            if _mounts_git_credential(job):
                self._delete_git_secret(build.id)
            self._fail_build(
                session,
                build,
                app,
                f"build timed out after {int(elapsed)}s with no terminal status from the build job",
            )

    def _read_commit(self, build: Build, app: App) -> None:
        """The commit's subject and author, as the build's fetch step
        reported them (issue #399): repository content, so redacted (a
        message can quote a URL with a password) and made one short line."""
        report = _fetch_report(build.id, self.settings)
        if report is None:
            return
        author, _, rest = self._redact(app, report).partition("\n")
        build.commit_author = _one_line(author, _COMMIT_AUTHOR_LENGTH)
        build.commit_message = _one_line(rest.partition("\n")[0], _COMMIT_MESSAGE_LENGTH)

    def _succeed_build(self, build: Build, app: App):
        build.phase = BuildPhase.succeeded
        build.finished_at = datetime.now(UTC)
        self._read_commit(build, app)
        # deploy what this build pushed, by digest (digests.py)
        digest = digests.build_digest(build.id, self.settings)
        if digest:
            # (a build's image is set when it starts: the default never applies)
            build.image = digests.pinned(build.image or "", digest)  # pragma: no mutate
        else:
            log.warning(
                "build %s reported no image digest (started before this version?); "
                "deploying %s by tag",
                build.id,
                build.image,
            )
        app.current_image = build.image
        self._deployed(app, build, build.finished_at)
        app.error = None
        log.info("build %s succeeded; deploying %s", build.id, app.slug)
        telemetry.observe_build(build, app.app_type)
        self._deploy(app)
        app.state = AppState.deploying
        self._rollout_started(app, "deploy", build.finished_at)

    def _fail_build(self, session, build: Build, app: App, message: str, log_tail: str = ""):
        build.phase = BuildPhase.failed
        build.finished_at = datetime.now(UTC)
        self._read_commit(build, app)
        build.error = self._redact(app, f"{message}\n{log_tail}".strip())
        telemetry.observe_build(build, app.app_type)
        app.state = AppState.build_failed
        app.error = self._redact(app, message)
        activity.record(
            session, app.slug, _BUILD_FAILED_EVENT, "error", app.requested_by or "reconciler"
        )
        app.requested_by = None
        log.warning("build %s failed for %s: %s", build.id, app.slug, message)

    @staticmethod
    def _deployed(app: App, build: Build, at: datetime) -> None:
        """The app now runs `build`'s image (issue #399: AppOut.deployed_*)."""
        app.deployed_build_id = build.id
        app.deployed_commit = build.commit_sha
        app.deployed_at = at

    # -- rollback (issue #355) -----------------------------------------------

    def _rollback(self, session, app: App):
        """Deploy current_image, the earlier build's image the API set,
        without rebuilding: the whole Deployment, as for new secrets (which
        it picks up too). From any state but building: a sleeping app wakes
        up on it."""
        assert app.current_image is not None
        # the build the API set to redeploy: builds go only with their app
        build = session.get(Build, app.current_build_id)
        assert build is not None
        # deploying first: the Ingress of an app that slept points at the
        # wake proxy until then (a failed step rolls it all back)
        app.state = AppState.deploying
        # just deployed: not idle (an app woken by its rollback would
        # otherwise go straight back to sleep)
        now = datetime.now(UTC)
        app.last_active_at = now
        self._deploy(app)
        self._deployed(app, build, now)
        app.pending_action = PendingAction.none
        app.secrets_dirty = False
        app.wake_requested_at = None
        app.error = None
        self._rollout_started(app, "rollback")
        log.info("rolling %s back to build %s", app.slug, app.current_build_id)

    def _image_gone_hint(self, session, app: App) -> str:
        """For a pull error: an earlier build's image (a rollback) may have
        been removed from the registry since (docs/ADMIN.md, "Registry
        hygiene")."""
        latest = session.scalar(
            select(Build.id)
            .where(Build.app_id == app.id)
            .order_by(Build.created_at.desc())
            .limit(1)  # pragma: no mutate (scalar() takes the first row anyway)
        )
        if latest is None or latest == app.current_build_id:
            return ""
        return (
            f" (build {app.current_build_id} is an earlier build: its image may have been "
            "removed from the registry; deploy to rebuild)"
        )

    # -- deploy ------------------------------------------------------------

    def _deploy(self, app: App):
        assert app.current_image is not None
        s = self.settings
        if app.storage_size:
            self._ensure_volume(app)
        if app.secrets_toml:
            sec = resources.secret(app, s)
            _apply(
                client.core().create_namespaced_secret,
                client.core().replace_namespaced_secret,
                sec["metadata"]["name"],
                s.apps_namespace,
                sec,
            )
        dep = resources.deployment(app, app.current_image, s, _now_iso())
        _apply(
            client.apps_v1().create_namespaced_deployment,
            client.apps_v1().replace_namespaced_deployment,
            dep["metadata"]["name"],
            s.apps_namespace,
            dep,
        )
        svc = resources.service(app, s)
        try:
            service = cast(V1Service, svc)  # pragma: no mutate (cast is typing only)
            client.core().create_namespaced_service(s.apps_namespace, service)
        except ApiException as e:
            if e.status != 409:
                raise  # Service replace requires resourceVersion; existing one is fine
        ing = resources.ingress(app, s)
        _apply(
            client.networking().create_namespaced_ingress,
            client.networking().replace_namespaced_ingress,
            ing["metadata"]["name"],
            s.apps_namespace,
            ing,
        )

    def _ensure_volume(self, app: App) -> None:
        """The app's persistent volume (issue #360), before the Deployment
        that mounts it: created on the first deploy with storage, grown when
        storage_size has grown. Never shrunk (Kubernetes refuses): a claim
        larger than asked stays as it is."""
        assert app.storage_size is not None
        s = self.settings
        name = resources.name_for(app)
        claim = _not_found_ok(
            client.core().read_namespaced_persistent_volume_claim, name, s.apps_namespace
        )
        if claim is None:
            pvc = resources.persistent_volume_claim(app, s)
            body = cast(V1PersistentVolumeClaim, pvc)  # pragma: no mutate (cast is typing only)
            client.core().create_namespaced_persistent_volume_claim(s.apps_namespace, body)
            log.info("created the volume of %s (%s)", app.slug, app.storage_size)
            return
        requests = (claim.spec.resources.requests if claim.spec.resources else None) or {}
        current = requests.get("storage", "0")
        if metrics.parse_quantity(current) >= metrics.parse_quantity(app.storage_size):
            return
        patch = {"spec": {"resources": {"requests": {"storage": app.storage_size}}}}
        try:
            client.core().patch_namespaced_persistent_volume_claim(name, s.apps_namespace, patch)
        except ApiException as e:
            if e.status not in (403, 422):
                raise
            # the StorageClass doesn't allow expansion (or this volume can't
            # grow): say so, and keep deploying with the volume as it is - its
            # size is what the app has
            reason = _api_message(e)
            log.warning("the volume of %s can't grow to %s: %s", app.slug, app.storage_size, reason)
            session = object_session(app)
            assert session is not None  # (the reconciler's apps are its session's)
            activity.record(
                session,
                app.slug,
                f"persistent storage not grown to {app.storage_size}: {reason}",
                "warning",
                "reconciler",
            )
            app.storage_size = current
            return
        log.info("growing the volume of %s: %s -> %s", app.slug, current, app.storage_size)

    def _ensure_ingress(self, app: App):
        """Converge ingress host and auth annotations (domain or public/private changes)."""
        desired = resources.ingress(app, self.settings)
        current = _not_found_ok(
            client.networking().read_namespaced_ingress,
            resources.name_for(app),
            self.settings.apps_namespace,
        )
        desired_rule = desired["spec"]["rules"][0]
        desired_host = desired_rule["host"]
        desired_path = desired_rule["http"]["paths"][0]["path"]
        # where the ingress sends requests to the control plane: the
        # private-app authz check, or the public-app activity mirror (which
        # replaced an auth-url beacon: an Ingress from before is rewritten)
        desired_annotations = desired["metadata"]["annotations"]
        current_annotations = (current.metadata.annotations or {}) if current else {}
        desired_auth = [desired_annotations.get(k) for k in _CONTROL_PLANE_ANNOTATIONS]
        current_auth = [current_annotations.get(k) for k in _CONTROL_PLANE_ANNOTATIONS]
        desired_backend = desired_rule["http"]["paths"][0]["backend"]["service"]["name"]
        current_backend = (
            current.spec.rules[0].http.paths[0].backend.service.name if current else None
        )
        if (
            current is None
            or current.spec.rules[0].host != desired_host
            or current.spec.rules[0].http.paths[0].path != desired_path
            or current_auth != desired_auth
            or current_backend != desired_backend
        ):
            log.info(
                "updating ingress for %s (host=%s path=%s auth=%s backend=%s)",
                app.slug,
                desired_host,
                desired_path,
                any(desired_auth),
                desired_backend,
            )
            _apply(
                client.networking().create_namespaced_ingress,
                client.networking().replace_namespaced_ingress,
                desired["metadata"]["name"],
                self.settings.apps_namespace,
                desired,
            )

    def _ensure_base_path(self, app: App):
        """Converge the pod's base path when routing_mode changes: Streamlit's
        baseUrlPath, a python app's ORBITAL_BASE_PATH (issue #361).

        Static apps have no equivalent env var (see resources.deployment),
        so there's nothing to converge - and without this guard they'd look
        like a permanent mismatch (env absent vs. desired path set) and get
        redeployed on every tick in path-routing mode.
        """
        if app.app_type == AppType.static:
            return
        variable = (
            "STREAMLIT_SERVER_BASE_URL_PATH"
            if app.app_type == AppType.streamlit
            else resources.BASE_PATH_ENV
        )
        dep = _not_found_ok(
            client.apps_v1().read_namespaced_deployment,
            resources.name_for(app),
            self.settings.apps_namespace,
        )
        if dep is None or not app.current_image:
            return
        env = dep.spec.template.spec.containers[0].env or []
        current = next((e.value for e in env if e.name == variable), "")
        desired = self.settings.base_url_path(app.slug)
        if current != desired:
            log.info(
                "routing mode change: redeploying %s (baseUrlPath %r -> %r)",
                app.slug,
                current,
                desired,
            )
            self._deploy(app)
            app.state = AppState.deploying
            self._rollout_started(app, "restart")

    # -- hibernation (SPEC §4.8/§5.6) --------------------------------------

    def _scale(self, app: App, replicas: int):
        patch = {"spec": {"replicas": replicas}}
        _not_found_ok(
            client.apps_v1().patch_namespaced_deployment,
            resources.name_for(app),
            self.settings.apps_namespace,
            patch,
        )

    def _maybe_hibernate(self, session, app: App):
        s = self.settings
        if app.state != AppState.running:
            # _ensure_base_path may have just kicked off a redeploy
            return
        if not (s.hibernation_enabled and s.control_plane_service_host and app.hibernate_enabled):
            return
        timeout = app.hibernate_after_seconds or s.hibernation_timeout_seconds
        if timeout <= 0:
            return
        timeout = min(timeout, s.hibernation_max_timeout_seconds)
        idle_for = (datetime.now(UTC) - ensure_aware(app.last_active_at)).total_seconds()
        if idle_for < timeout:
            return
        self._scale(app, replicas=0)
        app.state = AppState.sleeping
        if app.pending_action == PendingAction.reboot:
            # waking starts fresh pods, so a reboot has nothing left to do;
            # kept pending, it would only stop the sleeping app's git polling
            # and scans, which run when nothing is pending
            app.pending_action = PendingAction.none
        # repoint the ingress at the wake proxy immediately rather than
        # waiting for the next tick's sleeping-state convergence
        self._ensure_ingress(app)
        log.info("hibernated %s after %ds idle", app.slug, int(idle_for))
        activity.record(
            session, app.slug, f"went to sleep (idle {int(idle_for)}s)", "default", "reconciler"
        )

    def _maybe_wake(self, session, app: App):
        if app.wake_requested_at is None:
            return
        # from the visitor's request: what they wait
        self._rollout_started(app, "wake", app.wake_requested_at)
        app.wake_requested_at = None
        app.last_active_at = datetime.now(UTC)
        self._scale(app, replicas=1)
        app.state = AppState.deploying
        log.info("waking %s", app.slug)
        activity.record(session, app.slug, "woke up", "info", "reconciler")

    def _maybe_poll_git(self, session, app: App):
        """Fallback redeploy trigger for git hosts that can't reach the
        cluster with a push webhook (SPEC §4.2/FR-2.2). Opt-in per app.
        """
        if not app.poll_enabled or app.pinned_commit:
            return
        interval = app.poll_interval_seconds or self.settings.git_poll_default_interval_seconds
        interval = max(interval, self.settings.git_poll_min_interval_seconds)
        now = datetime.now(UTC)
        if (
            app.last_polled_at
            and (now - ensure_aware(app.last_polled_at)).total_seconds() < interval
        ):
            return
        app.last_polled_at = now
        try:
            head = self._resolve_head(app, self._git_auth(app))
        except (GitError, gitcred.CredentialError) as e:
            app.last_poll_error = self._redact(app, str(e))
            log.warning(
                "git poll failed for app %s (%s): %s", app.slug, app.id, app.last_poll_error
            )
            return
        app.last_poll_error = None
        # (get(Build, None) is None too: the condition only saves a query)
        build_id = app.current_build_id
        build = session.get(Build, build_id) if build_id else None  # pragma: no mutate
        deployed_sha = build.commit_sha if build else None
        if deployed_sha and head != deployed_sha:
            log.info("git poll found new commit for %s: %s -> %s", app.slug, deployed_sha, head)
            app.pending_action = PendingAction.deploy
            app.deploy_trigger = BuildTrigger.poll

    # -- vulnerability scanning ---------------------------------------------

    def _maybe_scan(self, session, app: App):
        if not (self.settings.scan_enabled and app.current_image):
            return
        # (get(ScanResult, None) is None too: the condition only saves a query)
        scan_id = app.last_scan_id
        last_scan = session.get(ScanResult, scan_id) if scan_id else None  # pragma: no mutate
        if last_scan and last_scan.status in (ScanStatus.pending, ScanStatus.running):
            self._check_scan(session, last_scan)
        else:
            on_demand = app.scan_requested_at is not None
            due = (
                last_scan is None
                or last_scan.image != app.current_image
                or (
                    last_scan.finished_at is not None
                    and (datetime.now(UTC) - ensure_aware(last_scan.finished_at)).total_seconds()
                    >= self.settings.scan_interval_seconds
                )
            )
            if on_demand or due:
                self._start_scan(session, app)
        self._prune_old_scans(session, app.id)

    def _start_scan(self, session, app: App):
        scan = ScanResult(
            app_id=app.id,
            build_id=app.current_build_id,
            image=app.current_image,
            status=ScanStatus.running,
        )
        session.add(scan)
        session.flush()

        job = scanner.scan_job(app, scan, self.settings)
        body = cast(V1Job, job)  # pragma: no mutate (cast is typing only)
        client.batch().create_namespaced_job(self.settings.scans_namespace, body)

        app.last_scan_id = scan.id
        app.scan_requested_at = None
        log.info("scan %s started for app %s (image=%s)", scan.id, app.slug, scan.image)

    def _check_scan(self, session, scan: ScanResult):
        job = _not_found_ok(
            client.batch().read_namespaced_job,
            f"scan-{scan.id}",
            self.settings.scans_namespace,
        )
        if job is None:
            self._fail_scan(scan, "scan job not found (expired or deleted)")
            return

        for cond in job.status.conditions or []:
            if cond.type == "Complete" and cond.status == "True":
                self._finish_scan(session, scan)
                return
            if cond.type == "Failed" and cond.status == "True":
                self._fail_scan(scan, cond.message or "scan failed")
                return

        # same rationale as _check_build: status.succeeded/failed lag less
        # than the Job conditions do.
        if (job.status.succeeded or 0) >= 1:
            self._finish_scan(session, scan)
            return
        if (job.status.failed or 0) >= 1:
            self._fail_scan(scan, "scan job failed")
            return

        elapsed = (datetime.now(UTC) - ensure_aware(scan.created_at)).total_seconds()
        timeout = self.settings.scan_timeout_seconds + _SCAN_TIMEOUT_GRACE_SECONDS
        if elapsed > timeout:
            self._fail_scan(
                scan,
                f"scan timed out after {int(elapsed)}s with no terminal status from the scan job",
            )

    def _finish_scan(self, session, scan: ScanResult):
        raw = scan_log(scan.id, self.settings)
        counts, vulnerabilities = scanner.parse_report(raw)
        for vuln in vulnerabilities:
            vuln.scan_result_id = scan.id
            session.add(vuln)

        scan.critical_count = counts[Severity.critical]
        scan.high_count = counts[Severity.high]
        scan.medium_count = counts[Severity.medium]
        scan.low_count = counts[Severity.low]
        scan.unknown_count = counts[Severity.unknown]
        # (the tag after the last ':': any split of a tagged image gives it)
        scan.trivy_version = self.settings.trivy_image.rsplit(":", 1)[-1]  # pragma: no mutate
        scan.status = ScanStatus.succeeded
        scan.finished_at = datetime.now(UTC)
        log.info(
            "scan %s finished for app %s: %d critical, %d high, %d medium, %d low",
            scan.id,
            scan.app_id,
            scan.critical_count,
            scan.high_count,
            scan.medium_count,
            scan.low_count,
        )

    def _fail_scan(self, scan: ScanResult, message: str):
        scan.status = ScanStatus.failed
        scan.error = message
        scan.finished_at = datetime.now(UTC)
        log.warning("scan %s failed for app %s: %s", scan.id, scan.app_id, message)

    def _prune_old_scans(self, session, app_id: str):
        """Keep only the most recent scan_retention_per_app completed scans
        for an app; cascade-deletes their Vulnerability rows.
        """
        limit = self.settings.scan_retention_per_app
        stale = session.scalars(
            select(ScanResult)
            .where(
                ScanResult.app_id == app_id,
                ScanResult.status.in_((ScanStatus.succeeded, ScanStatus.failed)),
            )
            .order_by(ScanResult.created_at.desc())
            .offset(limit)
        ).all()
        for scan in stale:
            session.delete(scan)

    def _restart(self, app: App):
        patch = {
            "spec": {
                "template": {
                    "metadata": {"annotations": {"app.orbital.io/restarted-at": _now_iso()}}
                }
            }
        }
        _not_found_ok(
            client.apps_v1().patch_namespaced_deployment,
            resources.name_for(app),
            self.settings.apps_namespace,
            patch,
        )

    def _rollout_started(self, app: App, kind: str, at: datetime | None = None) -> None:
        self._rollouts[app.id] = (kind, at or datetime.now(UTC))

    def _rollout_finished(self, app: App, outcome: str) -> None:
        started = self._rollouts.pop(app.id, None)
        if started is not None:
            telemetry.observe_rollout(started[0], started[1], outcome)

    def _check_rollout(self, session, app: App):
        dep = _not_found_ok(
            client.apps_v1().read_namespaced_deployment,
            resources.name_for(app),
            self.settings.apps_namespace,
        )
        if dep is None:
            return
        if (dep.status.ready_replicas or 0) >= 1 and (dep.status.updated_replicas or 0) >= 1:
            app.state = AppState.running
            app.error = None
            self._rollout_finished(app, "running")
            activity.record(
                session,
                app.slug,
                "redeployed successfully",
                "success",
                app.requested_by or "reconciler",
            )
            app.requested_by = None
            return
        # surface crash loops / pull errors instead of waiting forever
        pods = client.core().list_namespaced_pod(
            self.settings.apps_namespace,
            label_selector=f"app.orbital.io/app-id={app.id}",
        )
        for pod in pods.items:
            if pod.status is None:
                continue
            for cs in pod.status.container_statuses or []:
                waiting = cs.state.waiting if cs.state else None
                if waiting and waiting.reason in (
                    "CrashLoopBackOff",
                    "ErrImagePull",
                    "ImagePullBackOff",
                ):
                    app.state = AppState.deploy_failed
                    app.error = f"{waiting.reason}: {waiting.message or ''}".strip()
                    if waiting.reason != "CrashLoopBackOff":
                        app.error += self._image_gone_hint(session, app)
                    self._rollout_finished(app, "failed")
                    activity.record(
                        session,
                        app.slug,
                        "deploy failed",
                        "error",
                        app.requested_by or "reconciler",
                    )
                    app.requested_by = None
                    return

    # -- delete ------------------------------------------------------------

    def _delete_app(self, session, app: App):
        self._rollouts.pop(app.id, None)
        s = self.settings
        name = resources.name_for(app)
        _not_found_ok(client.networking().delete_namespaced_ingress, name, s.apps_namespace)
        _not_found_ok(client.apps_v1().delete_namespaced_deployment, name, s.apps_namespace)
        _not_found_ok(client.core().delete_namespaced_service, name, s.apps_namespace)
        _not_found_ok(
            client.core().delete_namespaced_secret, resources.secret_name(app), s.apps_namespace
        )
        # the app's persistent volume, with its data (issue #360): looked for
        # whether or not the app has storage, like its other objects
        _not_found_ok(
            client.core().delete_namespaced_persistent_volume_claim, name, s.apps_namespace
        )
        # build Jobs own their credential Secrets, but don't wait for the
        # garbage collector to remove them
        for secret in (
            client.core()
            .list_namespaced_secret(
                s.builds_namespace, label_selector=f"app.orbital.io/app-id={app.id}"
            )
            .items
        ):
            if secret.metadata is not None:
                _not_found_ok(
                    client.core().delete_namespaced_secret, secret.metadata.name, s.builds_namespace
                )
        for jobs_namespace in (s.builds_namespace, s.scans_namespace):
            jobs = client.batch().list_namespaced_job(
                jobs_namespace,
                label_selector=f"app.orbital.io/app-id={app.id}",
            )
            for job in jobs.items:
                if job.metadata is None:
                    continue
                _not_found_ok(
                    client.batch().delete_namespaced_job,
                    job.metadata.name,
                    jobs_namespace,
                    propagation_policy="Background",
                )
        metrics.store.drop(app.id)
        metrics.restart_counts.drop(app.id)
        metrics.volume_usage.drop(app.id)
        log.info("deleted app %s (%s)", app.slug, app.id)
        # scan results reference the builds they scanned, and no relationship
        # tells the ORM to delete them first: PostgreSQL rejected the cascade
        # with a foreign-key violation and the app was stuck deleting (SQLite
        # doesn't enforce foreign keys, so only the PostgreSQL e2e showed it)
        for scan in app.scan_results:
            session.delete(scan)
        session.flush()
        cred = app.git_credential
        session.delete(app)
        # an app's own git credential (scope "app") goes with it
        if cred is not None and cred.scope == GitCredentialScope.app:
            session.flush()
            if not session.scalar(select(App.id).where(App.git_credential_id == cred.id)):
                session.delete(cred)


_reconciler: Reconciler | None = None


def start_reconciler() -> Reconciler:
    global _reconciler
    if _reconciler is None:
        _reconciler = Reconciler()
        _reconciler.start()
    return _reconciler


def stop_reconciler():
    global _reconciler
    if _reconciler is not None:
        _reconciler.stop()
        _reconciler = None
