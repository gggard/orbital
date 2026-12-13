import enum
import secrets as pysecrets
import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Enum, ForeignKey, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


def _uuid() -> str:
    return uuid.uuid4().hex[:12]


def _now() -> datetime:
    return datetime.now(UTC)


def ensure_aware(dt: datetime) -> datetime:
    """sqlite drops the UTC offset on DateTime(timezone=True) round-trips
    (postgres doesn't). Every write in this app is UTC via `_now()`/
    `datetime.now(UTC)`, so a naive read is always UTC too - attach it back
    rather than let it blow up a comparison against an aware `datetime.now()`.
    """
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


class UTCDateTime(TypeDecorator):
    """A timezone-aware UTC datetime column on every backend.

    sqlite has no timezone storage, so DateTime(timezone=True) values came
    back naive and the API serialized them without an offset
    ("2026-11-28T23:17:50"): not RFC 3339, and browsers parse such strings as
    *local* time, so the console showed shifted timestamps outside UTC
    (found by tests/test_api_fuzz.py). Values are normalized to UTC on the way
    in and get the UTC offset back on the way out. Same SQL type as before,
    so no migration.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return ensure_aware(value).astimezone(UTC)

    def process_result_value(self, value, dialect):
        return None if value is None else ensure_aware(value)


class AppType(str, enum.Enum):
    streamlit = "streamlit"
    static = "static"
    python = "python"  # a Python web app started by its own command (issue #361)


class AppState(str, enum.Enum):
    created = "created"
    building = "building"
    deploying = "deploying"
    running = "running"
    sleeping = "sleeping"
    build_failed = "build_failed"
    deploy_failed = "deploy_failed"
    deleting = "deleting"


class PendingAction(str, enum.Enum):
    none = "none"
    deploy = "deploy"
    reboot = "reboot"
    # redeploy current_image, an earlier build's (issue #355): no rebuild
    rollback = "rollback"
    delete = "delete"


# states in which the reconciler applies a reboot or new secrets (a restart
# of the current image); in other states they wait
RESTARTABLE_STATES = frozenset({AppState.running, AppState.deploying, AppState.deploy_failed})


class BuildTrigger(str, enum.Enum):
    """What queued a build (Build.trigger, issue #399). Rollbacks build
    nothing (they redeploy an earlier build's image), so none is listed."""

    create = "create"  # the app was created (or cloned)
    manual = "manual"  # a deploy requested through the API (console, CLI, orbital apply)
    webhook = "webhook"  # a push webhook delivery
    poll = "poll"  # the git poll found a new commit on the branch
    settings = "settings"  # a settings change that needs a rebuild (main file, Python...)
    repo_change = "repo_change"  # the repository or the branch changed (issue #384)


class WebhookOutcome(str, enum.Enum):
    """What the app's last push webhook delivery did (issue #399)."""

    accepted = "accepted"  # a deploy was scheduled
    ignored_event = "ignored_event"  # not a push event (a ping, an issue...)
    ignored_branch = "ignored_branch"  # a push to another branch, or a tag
    branch_deleted = "branch_deleted"  # the push deleted the tracked branch
    already_current = "already_current"  # the pushed commit is already built or deployed
    pinned = "pinned"  # the app is pinned to a commit (issue #355)
    app_deleting = "app_deleting"
    bad_signature = "bad_signature"  # missing or invalid signature (401)
    secret_unreadable = "secret_unreadable"  # the webhook secret doesn't decrypt (503)


class BuildPhase(str, enum.Enum):
    pending = "pending"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"


class ScanStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"


class NetworkPolicyStatus(str, enum.Enum):
    """Outcome of the NetworkPolicy self-check (k8s/netpol.py)."""

    pending = "pending"  # policies on, no probe has finished yet
    enforced = "enforced"  # the probe was blocked
    not_enforced = "not_enforced"  # the probe reached the control plane
    disabled = "disabled"  # networkPolicy.enabled=false: no policies to check
    not_checked = "not_checked"  # the operator opted out of the check
    error = "error"  # the probe couldn't run; status unknown


class Severity(str, enum.Enum):
    critical = "critical"
    high = "high"
    medium = "medium"
    low = "low"
    unknown = "unknown"


class GitCredentialKind(str, enum.Enum):
    """How a private repository is reached (issue #356)."""

    https_token = "https_token"  # a token sent as the HTTPS password
    ssh_key = "ssh_key"  # an SSH deploy key, with the host's known_hosts entry


class GitCredentialScope(str, enum.Enum):
    """Who may use a git credential (orbital.api.security)."""

    app = "app"  # one app: its creator attaches it once, then it's that app's
    group = "group"  # apps of its owner_groups (attached by their creators)
    platform = "platform"  # any app (created by admins)


class Base(DeclarativeBase):
    pass


_CASCADE_DELETE_ORPHAN = "all, delete-orphan"
_APPS_FK = "apps.id"


class App(Base):
    __tablename__ = "apps"

    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=_uuid)
    slug: Mapped[str] = mapped_column(String(63), unique=True, index=True)
    # changeable (issue #384): a change unpins and rebuilds the app
    repo_url: Mapped[str] = mapped_column(String(500))
    branch: Mapped[str] = mapped_column(String(200), default="main")
    # Immutable after creation: a clone can have another type (issue #385).
    app_type: Mapped[AppType] = mapped_column(Enum(AppType), default=AppType.streamlit)
    main_file: Mapped[str | None] = mapped_column(String(500), default=None)
    python_version: Mapped[str | None] = mapped_column(String(10), default=None)
    # static apps only: shell command run in an npm build stage; None means
    # no build step, serve output_dir from the repo as-is
    build_command: Mapped[str | None] = mapped_column(String(500), default=None)
    # static apps only: directory served (repo-relative, or build-stage
    # output-relative when build_command is set)
    output_dir: Mapped[str] = mapped_column(String(500), default=".")
    # python apps only (issue #361): the command that starts the app, run
    # from the repository root without a shell (split with shlex, baked into
    # the image as its CMD), and the path its probes request
    start_command: Mapped[str | None] = mapped_column(String(500), default=None)
    health_path: Mapped[str | None] = mapped_column(String(200), default=None)
    public: Mapped[bool] = mapped_column(default=True)
    # OIDC groups allowed to open a private app; empty = any authenticated user
    allowed_groups: Mapped[list | None] = mapped_column(JSON, default=list)
    # management RBAC: groups whose members can see (and, with the creator
    # role, manage) this app; admins always see everything
    owner_groups: Mapped[list | None] = mapped_column(JSON, default=list)
    # free-form labels for organizing/filtering the app list (SPEC-adjacent
    # feature, not RBAC - any value is accepted, see apps._normalize_tags)
    tags: Mapped[list] = mapped_column(JSON, default=list)

    state: Mapped[AppState] = mapped_column(Enum(AppState), default=AppState.created)
    pending_action: Mapped[PendingAction] = mapped_column(
        Enum(PendingAction), default=PendingAction.deploy
    )
    error: Mapped[str | None] = mapped_column(Text, default=None)

    secrets_toml: Mapped[str | None] = mapped_column(Text, default=None)
    # the Deployment must be re-applied with the current image (a restart, no
    # rebuild): new secrets, or new or grown storage (issue #360)
    secrets_dirty: Mapped[bool] = mapped_column(default=False)

    webhook_token: Mapped[str] = mapped_column(
        String(64), default=lambda: pysecrets.token_urlsafe(24)
    )
    # Optional; when set, webhook deliveries must be signed with it (HMAC-SHA256,
    # or GitLab's X-Gitlab-Token). Encrypted at rest like secrets_toml.
    webhook_secret: Mapped[str | None] = mapped_column(Text, default=None)
    # The last delivery to the app's webhook URL with its token (issue #399):
    # when, what it did, and the pushed commit when the payload names one
    last_webhook_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), default=None)
    last_webhook_outcome: Mapped[WebhookOutcome | None] = mapped_column(
        Enum(WebhookOutcome), default=None
    )
    last_webhook_commit: Mapped[str | None] = mapped_column(String(40), default=None)

    current_build_id: Mapped[str | None] = mapped_column(String(12), default=None)
    current_image: Mapped[str | None] = mapped_column(String(500), default=None)
    # Pinned (issue #355): the commit the app stays on, set by a rollback or
    # a deploy of a given commit. While set, pushes and the git poll don't
    # redeploy the app, and a rebuild (a settings change) builds this commit
    # rather than the branch head; a deploy without a commit clears it.
    pinned_commit: Mapped[str | None] = mapped_column(String(40), default=None)
    # What queued the pending deploy (issue #399): set with
    # pending_action=deploy, copied to the build the reconciler starts for
    # it (Build.trigger), then cleared. A later request overwrites it.
    deploy_trigger: Mapped[BuildTrigger | None] = mapped_column(Enum(BuildTrigger), default=None)
    # The build whose image the app's Deployment runs, and when the
    # reconciler rolled it out (issue #399): set when a build's image is
    # deployed or a rollback is applied, not by a restart (a reboot, new
    # secrets, a wake), which runs the same image. The app's state tells
    # whether that rollout is done (running) or failed (deploy_failed).
    # Unlike current_build_id (the latest build attempt), a failed build
    # doesn't change them. Not foreign keys, like current_build_id.
    deployed_build_id: Mapped[str | None] = mapped_column(String(12), default=None)
    deployed_commit: Mapped[str | None] = mapped_column(String(40), default=None)
    deployed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), default=None)

    # Email of the user who most recently requested a deploy/reboot, consumed
    # by the reconciler to attribute the resulting activity-log events (SPEC
    # §4.8-adjacent "recent activity" feed) to a person instead of
    # "reconciler"; cleared once that action reaches a terminal outcome. None
    # for actions the reconciler itself initiates (hibernate, wake, git poll).
    requested_by: Mapped[str | None] = mapped_column(String(255), default=None)

    # Vulnerability scanning: pointer to the most recent scan *attempt*
    # (mirrors current_build_id); scan_requested_at is an on-demand-rescan
    # trigger flag (mirrors wake_requested_at), consumed by the reconciler.
    last_scan_id: Mapped[str | None] = mapped_column(String(12), default=None)
    scan_requested_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), default=None)

    # Hibernation (SPEC §4.8): per-app opt-out and timeout override. None
    # timeout means "use the platform default" (Settings.hibernation_timeout_seconds).
    hibernate_enabled: Mapped[bool] = mapped_column(default=True)
    hibernate_after_seconds: Mapped[int | None] = mapped_column(default=None)
    # bumped on every request while running; the reconciler compares this
    # against the timeout to decide when to scale to zero
    last_active_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    # set by the wake path (ingress-facing interstitial) while sleeping; the
    # reconciler clears it once it has scaled the app back up
    wake_requested_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), default=None)

    # Git polling fallback (SPEC §4.2/FR-2.2): opt-in, for git hosts that
    # can't reach the cluster with a push webhook. None interval means "use
    # the platform default" (Settings.git_poll_default_interval_seconds).
    poll_enabled: Mapped[bool] = mapped_column(default=False)
    poll_interval_seconds: Mapped[int | None] = mapped_column(default=None)
    # bumped every time the reconciler checks the remote branch head, so it
    # only calls `git ls-remote` once per interval rather than every tick
    last_polled_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), default=None)
    # why the last poll couldn't read the branch head (redacted), None when
    # it could (issue #399)
    last_poll_error: Mapped[str | None] = mapped_column(Text, default=None)

    # Private repositories (issue #356): the credential the build's clone and
    # the poller's `git ls-remote` use; None for a public repository
    git_credential_id: Mapped[str | None] = mapped_column(
        ForeignKey("git_credentials.id"), default=None
    )

    # Persistent storage (issue #360): the size of the app's volume, a
    # Kubernetes quantity ("1Gi"); None for none. It only grows: the volume
    # goes when the app is deleted.
    storage_size: Mapped[str | None] = mapped_column(String(20), default=None)

    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, onupdate=_now)

    git_credential: Mapped["GitCredential | None"] = relationship()
    builds: Mapped[list["Build"]] = relationship(
        back_populates="app", cascade=_CASCADE_DELETE_ORPHAN, order_by="Build.created_at"
    )
    views: Mapped[list["ViewEvent"]] = relationship(
        back_populates="app", cascade=_CASCADE_DELETE_ORPHAN
    )
    scan_results: Mapped[list["ScanResult"]] = relationship(
        back_populates="app", cascade=_CASCADE_DELETE_ORPHAN, order_by="ScanResult.created_at"
    )

    @property
    def restart_pending(self) -> bool:
        """New secrets (or new storage: secrets_dirty re-applies the whole
        Deployment) are saved and the reconciler will restart the app with
        them on its next tick (it does so only in RESTARTABLE_STATES and once
        an image exists; otherwise the next rollout picks them up anyway)."""
        return bool(self.secrets_dirty and self.current_image and self.state in RESTARTABLE_STATES)


class Build(Base):
    __tablename__ = "builds"

    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=_uuid)
    app_id: Mapped[str] = mapped_column(ForeignKey(_APPS_FK), index=True)
    commit_sha: Mapped[str | None] = mapped_column(String(40), default=None)
    image: Mapped[str | None] = mapped_column(String(500), default=None)
    phase: Mapped[BuildPhase] = mapped_column(Enum(BuildPhase), default=BuildPhase.pending)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), default=None)
    # the repository the build fetched (issue #384: an app's repository can
    # change): only a build of the app's current repository can be redeployed
    repo_url: Mapped[str | None] = mapped_column(String(500), default=None)
    # issue #399: the commit's subject line and author name (never the
    # email), as the fetch step reported them (scripts.FETCH_SH), redacted
    # and cut to length; None for builds that didn't get that far, or before
    commit_message: Mapped[str | None] = mapped_column(String(500), default=None)
    commit_author: Mapped[str | None] = mapped_column(String(255), default=None)
    # what queued it (App.deploy_trigger); None for builds before issue #399
    trigger: Mapped[BuildTrigger | None] = mapped_column(Enum(BuildTrigger), default=None)
    # who asked, for a build a person queued (create, manual, settings,
    # repo_change); None for webhooks and the git poll
    requested_by: Mapped[str | None] = mapped_column(String(255), default=None)

    app: Mapped[App] = relationship(back_populates="builds")


class ScanResult(Base):
    """One Trivy image-vulnerability scan attempt against an app's image."""

    __tablename__ = "scan_results"

    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=_uuid)
    app_id: Mapped[str] = mapped_column(ForeignKey(_APPS_FK), index=True)
    build_id: Mapped[str | None] = mapped_column(ForeignKey("builds.id"), default=None)
    image: Mapped[str] = mapped_column(String(500))
    status: Mapped[ScanStatus] = mapped_column(Enum(ScanStatus), default=ScanStatus.pending)
    trivy_version: Mapped[str | None] = mapped_column(String(50), default=None)
    # denormalized severity counts, so dashboards don't need to aggregate raw
    # Vulnerability rows on every request (same reasoning as AdminTotals)
    critical_count: Mapped[int] = mapped_column(default=0)
    high_count: Mapped[int] = mapped_column(default=0)
    medium_count: Mapped[int] = mapped_column(default=0)
    low_count: Mapped[int] = mapped_column(default=0)
    unknown_count: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), default=None)

    app: Mapped[App] = relationship(back_populates="scan_results")
    vulnerabilities: Mapped[list["Vulnerability"]] = relationship(
        back_populates="scan_result", cascade=_CASCADE_DELETE_ORPHAN
    )


class Vulnerability(Base):
    """A single CVE/GHSA finding within a ScanResult."""

    __tablename__ = "vulnerabilities"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    scan_result_id: Mapped[str] = mapped_column(ForeignKey("scan_results.id"), index=True)
    vuln_id: Mapped[str] = mapped_column(String(50))
    pkg_name: Mapped[str] = mapped_column(String(255))
    installed_version: Mapped[str] = mapped_column(String(100))
    fixed_version: Mapped[str | None] = mapped_column(String(100), default=None)
    severity: Mapped[Severity] = mapped_column(Enum(Severity), default=Severity.unknown)
    title: Mapped[str | None] = mapped_column(Text, default=None)
    # Trivy's "Target" - which layer/component this came from (OS package
    # list vs a Python site-packages scan), useful context in the UI
    target: Mapped[str | None] = mapped_column(String(500), default=None)

    scan_result: Mapped[ScanResult] = relationship(back_populates="vulnerabilities")


class ApiToken(Base):
    """Personal API token (SPEC: "dashboard session or personal API token").

    ``groups`` is a snapshot of the issuing user's OIDC groups at creation
    time; role is re-derived from it against the *current* role mapping at
    verification time rather than stored, so admin changes to the group->role
    mapping take effect immediately without reissuing tokens.
    """

    __tablename__ = "api_tokens"

    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), index=True)
    name: Mapped[str] = mapped_column(String(100))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    groups: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), default=None)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), default=None)


class ViewEvent(Base):
    """A recorded view of a running app (SPEC §4.7). One row per deduped visit."""

    __tablename__ = "view_events"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    app_id: Mapped[str] = mapped_column(ForeignKey(_APPS_FK), index=True)
    # authenticated viewer email for private apps; None for anonymous public
    # views (SPEC FR-7.2 - public viewers are counted, not identified)
    viewer: Mapped[str | None] = mapped_column(String(255), default=None)
    # dedup/uniqueness key: the viewer's email if known, else a client IP -
    # never returned by the API, only used to bucket "unique viewers"
    viewer_key: Mapped[str] = mapped_column(String(255), index=True)
    viewed_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, index=True)

    app: Mapped[App] = relationship(back_populates="views")


class Event(Base):
    """One entry in the fleet-wide recent-activity feed (console home page).

    Deliberately not FK'd to `apps`: an app can be deleted, but its history
    of "created"/"deployed"/"deleted" events should still read back rather
    than vanish or dangle a foreign key, so the slug is stored as a plain
    denormalized string instead.
    """

    __tablename__ = "events"

    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=_uuid)
    slug: Mapped[str] = mapped_column(String(63), index=True)
    text: Mapped[str] = mapped_column(String(500))
    # success/warning/error/info/default - purely a display hint (dot color
    # in the activity rail), not a validated enum of event types
    level: Mapped[str] = mapped_column(String(20), default="default")
    actor: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now, index=True)


class PlatformCheck(Base):
    """The latest result of a platform self-check, one row per check
    (`name`), written by the reconciler and read by any replica's API - so
    with several control-plane replicas they all report the same result.

    Today the only check is "network_policy" (k8s/netpol.py, issue #336).
    """

    __tablename__ = "platform_checks"

    name: Mapped[str] = mapped_column(String(63), primary_key=True)
    status: Mapped[str] = mapped_column(String(20))
    detail: Mapped[str | None] = mapped_column(Text, default=None)
    checked_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)


class GitCredential(Base):
    """Access to a private git repository (issue #356): an HTTPS token or an
    SSH deploy key, used by builds (a build-scoped Kubernetes Secret,
    k8s/builder.py) and by the poller (gitutil.py).

    The secret (token or private key) is encrypted with crypto.py, like app
    secrets, and never returned by the API. It is only sent to `host`: an
    app can use the credential only if its repository is on that host.
    """

    __tablename__ = "git_credentials"

    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=_uuid)
    # unique, like app slugs: `--git-credential NAME` and orbital.toml name it
    name: Mapped[str] = mapped_column(String(63), unique=True, index=True)
    kind: Mapped[GitCredentialKind] = mapped_column(Enum(GitCredentialKind))
    scope: Mapped[GitCredentialScope] = mapped_column(Enum(GitCredentialScope))
    # the git host's name (no scheme or port), lowercase
    host: Mapped[str] = mapped_column(String(253))
    # https_token: the user name sent with the token (None: gitcred.DEFAULT_USERNAME)
    username: Mapped[str | None] = mapped_column(String(100), default=None)
    # encrypted (crypto.encrypt): the token, or the SSH private key
    secret: Mapped[str] = mapped_column(Text)
    # ssh_key: the host's public keys (known_hosts lines) - not secret
    known_hosts: Mapped[str | None] = mapped_column(Text, default=None)
    # scope "group": the groups whose creators may use and delete it
    owner_groups: Mapped[list] = mapped_column(JSON, default=list)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_now)
    # the last build, poll or access test that used it
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), default=None)
