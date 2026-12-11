import json
import re
import shlex
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from . import gitcred
from .models import (
    AppState,
    AppType,
    BuildPhase,
    BuildTrigger,
    GitCredentialKind,
    GitCredentialScope,
    NetworkPolicyStatus,
    PendingAction,
    ScanStatus,
    Severity,
    WebhookOutcome,
)

SLUG_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")

# Hard ceiling for the git poll interval. The platform minimum is checked in
# the handler; without a maximum, an oversized value overflowed the integer
# column and the request crashed with a 500 (found by tests/test_api_fuzz.py).
MAX_POLL_INTERVAL_SECONDS = 30 * 24 * 3600  # 30 days

# Integer request fields are strict=True: in lax mode pydantic turns JSON `true`
# into 1, so {"ttl_days": true} minted a 1-day token and
# {"hibernate_after_seconds": true} meant 1 second (found by test_api_fuzz.py).

_QUERY_INT_RE = re.compile(r"-?[0-9]{1,18}")


def _query_int(v: object) -> object:
    """A query parameter's integer as written: digits, nothing else. In lax
    mode pydantic also takes "0.0" or "1e2" for an integer, which the
    published schema (type: integer) says is invalid (found by
    tests/test_api_fuzz.py: GET /api/v1/admin/logs?tail=0.0 was accepted)."""
    if isinstance(v, str) and not _QUERY_INT_RE.fullmatch(v):
        raise ValueError("must be a whole number, written with digits only")
    return v


# an integer query parameter (strict=True can't be used there: a query
# string's values are all strings)
QueryInt = Annotated[int, BeforeValidator(_query_int)]

# Charset for main_file/output_dir: these get spliced into generated Dockerfile
# instruction lines (see k8s/scripts.py), so they must never contain '"', '`',
# '\' or newlines, which could break out of the intended instruction.
PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")


def _relative_path(v: str, field: str) -> str:
    if v.startswith("/"):
        raise ValueError(f"{field} must be a relative path (no leading '/')")
    if v.startswith("-"):
        # read as an option by the build's shell tools and by `streamlit run`
        # (found by tests/test_build_inputs_properties.py: "-/0")
        raise ValueError(f"{field} must not start with '-'")
    for segment in v.split("/"):
        if segment == "":
            raise ValueError(f"{field} must not contain empty path segments")
        if segment == "..":
            raise ValueError(f"{field} must not contain '..' segments")
        if not PATH_SEGMENT_RE.match(segment):
            raise ValueError(f"{field} may only contain letters, digits, '.', '_', '-' and '/'")
    return v


def _file_path(v: str, field: str) -> str:
    """A relative path naming a file: no '.' segment, which would name a
    directory ("." or "app/.") - accepted before, the build then failed with
    "main file not found" (found by tests/test_build_inputs_properties.py)."""
    v = _relative_path(v, field)
    if "." in v.split("/"):
        raise ValueError(f"{field} must name a file (no '.' path segments)")
    return v


# repo_url and branch are passed to git (gitutil.py, and fetch.sh in build
# pods): only remote URLs (https, http, ssh, scp-like user@host:path) and
# git-valid branch names that can't be read as options or paths. git is also
# called with `--` and a protocol allow-list.
_HOST = r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?"
_USER = r"[A-Za-z0-9_][A-Za-z0-9_.+-]*"
REPO_URL_RE = re.compile(
    rf"^(?:(?:https?|ssh)://(?:{_USER}(?::[^@/\s]*)?@)?{_HOST}(?::[0-9]{{1,5}})?/"
    rf"|{_USER}@{_HOST}:(?!-))[^\s]+$"
)
MAX_REPO_URL_LENGTH = 2048
CREDENTIAL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
MAX_BRANCH_LENGTH = 255
_BRANCH_FORBIDDEN = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]|\.\.|@\{|//")


def _repo_url(v: str) -> str:
    if len(v) > MAX_REPO_URL_LENGTH or not REPO_URL_RE.match(v):
        raise ValueError(
            "repo_url must be a remote git URL: https://host/path, ssh://host/path "
            "or user@host:path"
        )
    return v


# storage_size (issue #360): a whole number of MiB, GiB or TiB, as Kubernetes
# writes them; the platform maximum is checked in the handler
STORAGE_SIZE_RE = re.compile(r"[1-9][0-9]{0,5}(Mi|Gi|Ti)")


def _storage_size(v: str | None) -> str | None:
    if v is not None and not STORAGE_SIZE_RE.fullmatch(v):
        raise ValueError("storage_size must be a whole size in Mi, Gi or Ti, e.g. 1Gi")
    return v


# Python web apps (issue #361). start_command is split with shlex and run
# without a shell, from the repository root: the control plane turns it into
# the image's CMD, a JSON array (k8s/scripts.py, detect.sh), so no character
# of it can reach a shell or start another Dockerfile instruction. Control
# characters are refused all the same (a newline would be a second command
# to a reader, and is never what was meant).
MAX_START_COMMAND_LENGTH = 500
MAX_START_COMMAND_WORDS = 100
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
# $PORT and ${PORT}, not $PORTS: replaced by the port the platform runs the
# app on, as a shell would (there is none)
_PORT_VARIABLE = re.compile(r"\$(?:\{PORT\}|PORT(?![A-Za-z0-9_]))")
# the path the probes request: a URL path, optionally with a query string
MAX_HEALTH_PATH_LENGTH = 200
HEALTH_PATH_RE = re.compile(r"/[A-Za-z0-9._~!$&'()*+,;=:@%/?-]*")


def _start_command(v: str) -> str:
    v = v.strip()
    if not v:
        raise ValueError("start_command must not be empty")
    if len(v) > MAX_START_COMMAND_LENGTH:
        raise ValueError(f"start_command must be at most {MAX_START_COMMAND_LENGTH} characters")
    if _CONTROL_CHARS.search(v):
        raise ValueError("start_command must be a single line, without control characters")
    try:
        words = shlex.split(v)
    except ValueError as e:  # an unclosed quote, a trailing backslash
        raise ValueError(f"start_command can't be split into words: {e}") from e
    if not words or not words[0]:
        raise ValueError("start_command must start with a program name")
    if words[0].startswith("-"):
        raise ValueError("start_command must start with a program name, not an option")
    if len(words) > MAX_START_COMMAND_WORDS:
        raise ValueError(f"start_command must have at most {MAX_START_COMMAND_WORDS} words")
    return v


def start_command_argv(command: str, port: int) -> list[str]:
    """The program and arguments a python app's container runs: the command
    split like a shell would (shlex), each $PORT / ${PORT} replaced by the
    app's port. No other expansion: no shell runs it."""
    return [_PORT_VARIABLE.sub(str(port), word) for word in shlex.split(command)]


def start_command_cmd(command: str, port: int) -> str:
    """start_command_argv as a Dockerfile exec-form CMD argument: a JSON
    array, on one line (json.dumps escapes newlines and quotes)."""
    return json.dumps(start_command_argv(command, port))


def _health_path(v: str) -> str:
    if len(v) > MAX_HEALTH_PATH_LENGTH or not HEALTH_PATH_RE.fullmatch(v):
        raise ValueError(
            "health_path must be a URL path starting with '/' "
            f"(at most {MAX_HEALTH_PATH_LENGTH} characters, no spaces)"
        )
    return v


def _branch(v: str) -> str:
    """A branch name git accepts (git check-ref-format --branch), that can't
    be read as an option or a path."""
    if (
        len(v) > MAX_BRANCH_LENGTH
        or v.startswith(("-", "/"))
        or v.endswith(("/", ".", ".lock"))
        or v == "@"
        or _BRANCH_FORBIDDEN.search(v)
        or any(part.startswith(".") for part in v.split("/"))
    ):
        raise ValueError("branch is not a valid git branch name")
    return v


# The fields that apply to some app types only (app_type can't change).
# output_dir's default "." is accepted for every type.
TYPE_FIELDS: dict[str, tuple[AppType, ...]] = {
    "main_file": (AppType.streamlit,),
    "python_version": (AppType.streamlit, AppType.python),
    "build_command": (AppType.static,),
    "output_dir": (AppType.static,),
    "start_command": (AppType.python,),
    "health_path": (AppType.python,),
    "storage_size": (AppType.streamlit, AppType.python),
}


def _types(types: tuple[AppType, ...]) -> str:
    return " and ".join(t.value for t in types)


class _AppFieldChecks(BaseModel):
    """The validators AppCreate and AppUpdate share (a field left out is None).
    The fields stay declared in each model, which keeps their order in the API
    schema."""

    @field_validator("storage_size", check_fields=False)
    @classmethod
    def storage_size_valid(cls, v: str | None) -> str | None:
        return _storage_size(v)

    @field_validator("start_command", check_fields=False)
    @classmethod
    def start_command_valid(cls, v: str | None) -> str | None:
        return _start_command(v) if v is not None else v

    @field_validator("health_path", check_fields=False)
    @classmethod
    def health_path_valid(cls, v: str | None) -> str | None:
        return _health_path(v) if v is not None else v


class AppCreate(_AppFieldChecks):
    slug: str = Field(min_length=1, max_length=63)
    repo_url: str = Field(min_length=1)
    branch: str = Field(default="main", min_length=1)
    app_type: AppType = AppType.streamlit
    main_file: str | None = None  # streamlit only; defaults to "streamlit_app.py"
    python_version: str | None = None  # streamlit only
    build_command: str | None = None  # static only; None = serve output_dir as-is
    output_dir: str = "."  # static only
    # python only (issue #361): required; run from the repository root
    start_command: str | None = None
    health_path: str | None = None  # python only; defaults to "/"
    public: bool = True
    allowed_groups: list[str] = []
    owner_groups: list[str] | None = None  # default: the creator's groups
    tags: list[str] = []
    secrets_toml: str | None = None
    hibernate_enabled: bool = True
    hibernate_after_seconds: int | None = Field(default=None, gt=0, strict=True)
    poll_enabled: bool = False
    poll_interval_seconds: int | None = Field(
        default=None, gt=0, le=MAX_POLL_INTERVAL_SECONDS, strict=True
    )
    # a private repository's credential (GET /git-credentials); its access
    # to the repository's branch is tested before the app is created
    git_credential_id: str | None = Field(default=None, max_length=12)
    # streamlit and python apps: a persistent volume of this size, mounted at
    # /data (ORBITAL_DATA_DIR), where the platform offers it (GET /me)
    storage_size: str | None = Field(default=None, max_length=10)

    @field_validator("repo_url")
    @classmethod
    def repo_url_remote(cls, v: str) -> str:
        return _repo_url(v)

    @field_validator("branch")
    @classmethod
    def branch_valid(cls, v: str) -> str:
        return _branch(v)

    @field_validator("slug")
    @classmethod
    def slug_dns_safe(cls, v: str) -> str:
        if not SLUG_RE.match(v):
            raise ValueError("slug must be lowercase DNS-safe: [a-z0-9-]")
        return v

    @field_validator("main_file")
    @classmethod
    def main_file_safe_path(cls, v: str | None) -> str | None:
        return _file_path(v, "main_file") if v is not None else v

    @field_validator("output_dir")
    @classmethod
    def output_dir_safe_path(cls, v: str) -> str:
        return _relative_path(v, "output_dir")

    @model_validator(mode="after")
    def _type_specific_fields(self) -> "AppCreate":
        for field in TYPE_FIELDS:
            value = getattr(self, field)
            if self.app_type not in TYPE_FIELDS[field] and value not in (None, "."):
                raise ValueError(f"{field} is only valid for {_types(TYPE_FIELDS[field])} apps")
        if self.app_type == AppType.static and self.secrets_toml:
            raise ValueError("secrets_toml is not supported for static apps")
        if self.app_type == AppType.streamlit and self.main_file is None:
            self.main_file = "streamlit_app.py"
        if self.app_type == AppType.python:
            if self.start_command is None:
                raise ValueError("start_command is required for python apps")
            if self.health_path is None:
                self.health_path = "/"
        return self


class AppClone(BaseModel):
    """A clone of an app (issue #385): the new app's slug, and any AppCreate
    field to set instead of the source app's value. A field left out is the
    source's; an explicit null is AppCreate's default (secrets_toml: none,
    storage_size: no volume, git_credential_id: a public repository). The
    result is validated like a new app (AppCreate)."""

    slug: str = Field(min_length=1, max_length=63)
    repo_url: str | None = None
    branch: str | None = None
    app_type: AppType | None = None
    main_file: str | None = None
    python_version: str | None = None
    build_command: str | None = None
    output_dir: str | None = None
    start_command: str | None = None
    health_path: str | None = None
    public: bool | None = None
    allowed_groups: list[str] | None = None
    owner_groups: list[str] | None = None
    tags: list[str] | None = None
    secrets_toml: str | None = None
    hibernate_enabled: bool | None = None
    hibernate_after_seconds: int | None = Field(default=None, gt=0, strict=True)
    poll_enabled: bool | None = None
    poll_interval_seconds: int | None = Field(
        default=None, gt=0, le=MAX_POLL_INTERVAL_SECONDS, strict=True
    )
    git_credential_id: str | None = Field(default=None, max_length=12)
    storage_size: str | None = Field(default=None, max_length=10)


class AppUpdate(_AppFieldChecks):
    # another repository (issue #384): unpins and rebuilds the app; earlier
    # builds can no longer be redeployed
    repo_url: str | None = Field(default=None, min_length=1)
    branch: str | None = Field(default=None, min_length=1)
    main_file: str | None = None
    python_version: str | None = None
    build_command: str | None = None
    output_dir: str | None = None
    start_command: str | None = None  # rebuilds the app
    health_path: str | None = None  # restarts the app
    public: bool | None = None
    allowed_groups: list[str] | None = None
    owner_groups: list[str] | None = None
    tags: list[str] | None = None
    hibernate_enabled: bool | None = None
    hibernate_after_seconds: int | None = Field(default=None, gt=0, strict=True)
    poll_enabled: bool | None = None
    poll_interval_seconds: int | None = Field(
        default=None, gt=0, le=MAX_POLL_INTERVAL_SECONDS, strict=True
    )
    # unlike the other fields, an explicit null changes something: it detaches
    # the app's credential (a public repository); left out, it's unchanged
    git_credential_id: str | None = Field(default=None, max_length=12)
    # adds a volume, or grows it (never shrinks it; null leaves it as it is):
    # the app restarts with it
    storage_size: str | None = Field(default=None, max_length=10)

    @field_validator("repo_url")
    @classmethod
    def repo_url_remote(cls, v: str | None) -> str | None:
        return _repo_url(v) if v is not None else v

    @field_validator("branch")
    @classmethod
    def branch_valid(cls, v: str | None) -> str | None:
        return _branch(v) if v is not None else v

    @field_validator("main_file", "output_dir")
    @classmethod
    def safe_path(cls, v: str | None, info: ValidationInfo) -> str | None:
        if v is None:
            return v
        assert info.field_name is not None
        if info.field_name == "main_file":
            return _file_path(v, "main_file")
        return _relative_path(v, info.field_name)


class BuildOut(BaseModel):
    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )

    id: str
    app_id: str
    commit_sha: str | None
    image: str | None
    phase: BuildPhase
    error: str | None
    created_at: datetime
    finished_at: datetime | None
    # the repository it fetched (issue #384)
    repo_url: str | None
    # issue #399: the commit's subject line (at most 500 characters) and
    # author name (no email), as the build's fetch step read them; None
    # until the build finishes, when the fetch didn't get that far, and for
    # builds before this field
    commit_message: str | None
    commit_author: str | None
    # what queued the build; None for builds before this field
    trigger: BuildTrigger | None
    # the user who queued it, for triggers a person causes (create, manual,
    # settings, repo_change); None for webhook and poll
    requested_by: str | None
    # one of the app's latest succeeded builds (Settings.rollback_builds), of
    # its current repository: POST /apps/{id}/rollback can redeploy it
    # (issues #355, #384)
    redeployable: bool = False


COMMIT_SHA_RE = re.compile(r"[0-9a-f]{40}")


class DeployIn(BaseModel):
    # a full commit id to build instead of the branch head (issue #355); the
    # app is then pinned to it. Without one, the branch head, and unpinned.
    commit: str | None = Field(default=None, max_length=40)

    @field_validator("commit")
    @classmethod
    def full_sha(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip().lower()
        if not COMMIT_SHA_RE.fullmatch(v):
            raise ValueError("commit must be a full 40-character commit id")
        return v


class RollbackIn(BaseModel):
    # one of the app's builds with `redeployable` set
    build_id: str = Field(max_length=12)


class VulnerabilityOut(BaseModel):
    vuln_id: str
    pkg_name: str
    installed_version: str
    fixed_version: str | None
    severity: Severity
    title: str | None
    target: str | None

    model_config = {"from_attributes": True}


class ScanOut(BaseModel):
    id: str
    app_id: str
    build_id: str | None
    image: str
    status: ScanStatus
    trivy_version: str | None
    critical_count: int
    high_count: int
    medium_count: int
    low_count: int
    unknown_count: int
    error: str | None
    created_at: datetime
    finished_at: datetime | None

    model_config = {"from_attributes": True}


class WebhookDeliveryOut(BaseModel):
    """The last delivery to an app's webhook URL (issue #399)."""

    at: datetime
    outcome: WebhookOutcome
    # the pushed commit, when the payload named one (a git host's push)
    commit: str | None


class AppOut(BaseModel):
    # fields with defaults (pending_action, AdminAppOut's series) are always
    # present in responses: mark them required in the response schema, so
    # generated clients (ui/src/lib/api-schema.ts) don't type them optional
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: str
    slug: str
    repo_url: str
    branch: str
    app_type: AppType
    main_file: str | None
    python_version: str | None
    build_command: str | None
    output_dir: str
    start_command: str | None
    health_path: str | None
    public: bool
    allowed_groups: list[str]
    owner_groups: list[str]
    tags: list[str]
    state: AppState
    # an action requested but not yet picked up by the reconciler (deploy,
    # reboot, delete); lets API clients such as the CLI's --wait tell "not
    # started yet" apart from "finished"
    pending_action: PendingAction = PendingAction.none
    # new secrets saved but not yet rolled out: the reconciler will restart
    # the app on its next tick. Like pending_action, it lets --wait tell
    # "still running the old secrets" apart from "restarted"
    restart_pending: bool = False
    error: str | None
    current_build_id: str | None
    # the commit the app is pinned to (a rollback, or a deploy of a given
    # commit): pushes and the git poll don't redeploy it; a deploy without
    # a commit unpins it (issue #355)
    pinned_commit: str | None
    # issue #399: the build the app's Deployment runs, its commit (a full
    # id), and when the reconciler rolled it out (a build's deploy or a
    # rollback; restarts don't change it). `state` says whether that
    # rollout is done (running) or failed (deploy_failed). Unlike
    # current_build_id (the latest build attempt), a failed or running
    # build leaves them alone: they say what still serves. None before the
    # first deploy.
    deployed_build_id: str | None
    current_commit: str | None
    deployed_at: datetime | None
    # the last delivery to webhook_path, None if none since issue #399
    last_webhook: WebhookDeliveryOut | None
    latest_scan: ScanOut | None
    url: str
    webhook_path: str
    # deliveries to webhook_path must be signed with the app's webhook secret
    webhook_secret_set: bool
    hibernate_enabled: bool
    hibernate_after_seconds: int | None
    poll_enabled: bool
    poll_interval_seconds: int | None
    last_polled_at: datetime | None
    # why the git poll at last_polled_at couldn't read the branch head;
    # None when it could (issue #399)
    last_poll_error: str | None
    # the credential of a private repository, None for a public one
    git_credential_id: str | None
    git_credential_name: str | None
    # the size of the app's persistent volume (mounted at /data), None for none
    storage_size: str | None
    last_active_at: datetime
    created_at: datetime
    updated_at: datetime


class SecretsIn(BaseModel):
    secrets_toml: str


class WebhookSecretOut(BaseModel):
    # shown once, when generated
    secret: str


class MetricsPoint(BaseModel):
    t: float  # unix seconds
    cpu: float  # cores
    mem: float  # bytes


class MetricsLimits(BaseModel):
    cpu: float  # cores
    mem: float  # bytes


class RestartInfo(BaseModel):
    count: int  # total container restarts across the app's pods
    last_reason: str | None  # e.g. "Error", "OOMKilled" (from the container's last termination)
    last_at: datetime | None  # when that last termination happened; None if never restarted


class StorageUsage(BaseModel):
    size: str  # the volume's requested size (the app's storage_size)
    # bytes, from the kubelets' volume stats (via Prometheus, docs/ADMIN.md);
    # None when they aren't available
    used: float | None
    capacity: float | None  # as provisioned: can exceed the requested size


class MetricsOut(BaseModel):
    available: bool  # false when metrics-server is absent or has no data yet
    limits: MetricsLimits
    current: MetricsPoint | None  # latest sample
    series: list[MetricsPoint]
    restarts: RestartInfo | None  # None: no pod data yet
    storage: StorageUsage | None  # None: the app has no persistent volume


class AnalyticsDailyPoint(BaseModel):
    date: str  # YYYY-MM-DD (UTC)
    views: int
    unique_viewers: int


class AnalyticsViewer(BaseModel):
    viewer: str  # authenticated identity (private apps only, FR-7.2)
    views: int
    last_seen: datetime


class AdminAppOut(AppOut):
    cpu: float | None  # cores, latest sample (None: no metrics yet)
    mem: float | None  # bytes, latest sample
    restarts: int | None  # total container restarts across the app's pods
    # short trend for the overview page's mini sparklines - the reconciler's
    # existing in-memory ring buffer (k8s.metrics.store), last ~12 samples;
    # empty until the app has run long enough to collect any
    cpu_series: list[float] = []
    mem_series: list[float] = []


class EventOut(BaseModel):
    id: str
    slug: str
    text: str
    level: str
    actor: str
    created_at: datetime

    model_config = {"from_attributes": True}


class AdminScanOut(ScanOut):
    slug: str


class AdminTotals(BaseModel):
    app_count: int
    running_count: int
    cpu: float  # sum of latest per-app samples (consumption, not a mutualized pool)
    mem: float


class NetworkPolicyCheckOut(BaseModel):
    """The NetworkPolicy self-check (k8s/netpol.py, docs/ADMIN.md "Network
    policies"). `isolated` is false when tenant isolation is known not to be
    enforced (status "not_enforced" or "disabled"), null when unknown."""

    status: NetworkPolicyStatus
    isolated: bool | None
    message: str  # plain-language summary, shown as is by the console
    detail: str | None  # what the probe saw, when it ran
    checked_at: datetime | None  # when the probe last finished


class AdminOverviewOut(BaseModel):
    totals: AdminTotals
    apps: list[AdminAppOut]
    network_policy: NetworkPolicyCheckOut


class AnalyticsOut(BaseModel):
    total_views: int
    unique_viewers_1d: int
    unique_viewers_7d: int
    unique_viewers_30d: int
    last_viewed_at: datetime | None
    daily: list[AnalyticsDailyPoint]  # last 30 days
    viewers: list[AnalyticsViewer]  # named viewers, most recently seen first


class GitCredentialCreate(BaseModel):
    """A credential for private repositories (issue #356). The secret - an
    HTTPS token, or an SSH private key - is write-only: no response ever
    contains it."""

    name: str = Field(min_length=1, max_length=63)
    kind: GitCredentialKind
    # the git host it's for (no scheme, port or path): it's only ever sent there
    host: str = Field(min_length=1, max_length=253)
    # app: for one app (attached once, by you); group: for the apps of
    # owner_groups; platform: for every app (admins only)
    scope: GitCredentialScope = GitCredentialScope.app
    owner_groups: list[str] | None = None  # scope "group"; default: your groups
    username: str | None = None  # https_token; default "x-access-token"
    token: str | None = None  # https_token
    private_key: str | None = None  # ssh_key: unencrypted, OpenSSH or PEM
    known_hosts: str | None = None  # ssh_key: the host's keys (ssh-keyscan HOST)

    @field_validator("name")
    @classmethod
    def name_safe(cls, v: str) -> str:
        if not CREDENTIAL_NAME_RE.match(v):
            raise ValueError(
                "name may only contain letters, digits, '.', '_' and '-' "
                "(starting with a letter or digit)"
            )
        return v

    @field_validator("host")
    @classmethod
    def host_valid(cls, v: str) -> str:
        return gitcred.normalize_host(v)

    # The secret and kind-specific fields are checked by the handler
    # (api/credentials.py), not here: pydantic's 422 errors echo the input -
    # for a model validator, the whole body, secret included.


class GitCredentialOut(BaseModel):
    """A git credential as listed: never its secret."""

    id: str
    name: str
    kind: GitCredentialKind
    scope: GitCredentialScope
    host: str
    username: str | None
    owner_groups: list[str]
    created_by: str
    created_at: datetime
    last_used_at: datetime | None
    # slugs of the apps using it that you can see
    apps: list[str]


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    ttl_days: int | None = Field(default=None, gt=0, strict=True)


class TokenCreated(BaseModel):
    id: str
    name: str
    token: str  # raw secret, shown once, never retrievable again
    created_at: datetime
    expires_at: datetime


class TokenOut(BaseModel):
    id: str
    name: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None

    model_config = {"from_attributes": True}


class MeOut(BaseModel):
    """The signed-in caller and the platform limits the console needs."""

    authenticated: bool
    auth_enabled: bool
    email: str
    groups: list[str]
    role: Literal["admin", "creator", "viewer"]
    can_create: bool
    can_publish: bool
    git_poll_default_interval_seconds: int
    git_poll_min_interval_seconds: int
    hibernation_timeout_seconds: int
    hibernation_max_timeout_seconds: int
    api_token_max_ttl_days: int
    # persistent storage per app (issue #360): offered, and its maximum size
    storage_enabled: bool
    storage_max_size: str


class PlatformStorage(BaseModel):
    enabled: bool
    max_size: str


class PlatformAppResources(BaseModel):
    """Every app's container resources (Kubernetes quantities)."""

    cpu_request: str
    cpu_limit: str
    memory_request: str
    memory_limit: str


class PlatformHibernation(BaseModel):
    default_seconds: int
    max_seconds: int


class PlatformGitPoll(BaseModel):
    default_interval_seconds: int
    min_interval_seconds: int


class PlatformOut(BaseModel):
    """What this platform offers apps: the facts a client (an agent writing
    an orbital.toml, the CLI) needs, and nothing internal (no hostnames of
    the cluster, the registry or the identity provider)."""

    version: str
    app_types: list[str]
    python_versions: list[str]
    default_python_version: str
    # an app's URL, with "{slug}" for its slug
    app_url_template: str
    storage: PlatformStorage
    app_resources: PlatformAppResources
    hibernation: PlatformHibernation
    git_poll: PlatformGitPoll


class GroupsOut(BaseModel):
    groups: list[str]


class TagsOut(BaseModel):
    tags: list[str]
