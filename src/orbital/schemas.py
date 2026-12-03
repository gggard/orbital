import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from . import gitcred
from .models import (
    AppState,
    AppType,
    BuildPhase,
    GitCredentialKind,
    GitCredentialScope,
    NetworkPolicyStatus,
    PendingAction,
    ScanStatus,
    Severity,
)

SLUG_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")

# Hard ceiling for the git poll interval. The platform minimum is checked in
# the handler; without a maximum, an oversized value overflowed the integer
# column and the request crashed with a 500 (found by tests/test_api_fuzz.py).
MAX_POLL_INTERVAL_SECONDS = 30 * 24 * 3600  # 30 days

# Integer request fields are strict=True: in lax mode pydantic turns JSON `true`
# into 1, so {"ttl_days": true} minted a 1-day token and
# {"hibernate_after_seconds": true} meant 1 second (found by test_api_fuzz.py).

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


class AppCreate(BaseModel):
    slug: str = Field(min_length=1, max_length=63)
    repo_url: str = Field(min_length=1)
    branch: str = Field(default="main", min_length=1)
    app_type: AppType = AppType.streamlit
    main_file: str | None = None  # streamlit only; defaults to "streamlit_app.py"
    python_version: str | None = None  # streamlit only
    build_command: str | None = None  # static only; None = serve output_dir as-is
    output_dir: str = "."  # static only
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
    # streamlit only: a persistent volume of this size, mounted at /data
    # (ORBITAL_DATA_DIR), where the platform offers it (GET /me)
    storage_size: str | None = Field(default=None, max_length=10)

    @field_validator("storage_size")
    @classmethod
    def storage_size_valid(cls, v: str | None) -> str | None:
        return _storage_size(v)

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
        if self.app_type == AppType.streamlit:
            if self.main_file is None:
                self.main_file = "streamlit_app.py"
            if self.build_command is not None:
                raise ValueError("build_command is only valid for static apps")
            if self.output_dir != ".":
                raise ValueError("output_dir is only valid for static apps")
        else:
            if self.main_file is not None:
                raise ValueError("main_file is only valid for streamlit apps")
            if self.python_version is not None:
                raise ValueError("python_version is only valid for streamlit apps")
            if self.secrets_toml:
                raise ValueError("secrets_toml is not supported for static apps")
            if self.storage_size is not None:
                raise ValueError("storage_size is only valid for streamlit apps")
        return self


class AppUpdate(BaseModel):
    branch: str | None = Field(default=None, min_length=1)
    main_file: str | None = None
    python_version: str | None = None
    build_command: str | None = None
    output_dir: str | None = None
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

    @field_validator("branch")
    @classmethod
    def branch_valid(cls, v: str | None) -> str | None:
        return _branch(v) if v is not None else v

    @field_validator("storage_size")
    @classmethod
    def storage_size_valid(cls, v: str | None) -> str | None:
        return _storage_size(v)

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
    id: str
    app_id: str
    commit_sha: str | None
    image: str | None
    phase: BuildPhase
    error: str | None
    created_at: datetime
    finished_at: datetime | None

    model_config = {"from_attributes": True}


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


class GroupsOut(BaseModel):
    groups: list[str]


class TagsOut(BaseModel):
    tags: list[str]
