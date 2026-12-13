import secrets as pysecrets
import tomllib
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import activity, analytics, crypto, gitcred
from ..config import Settings, get_settings
from ..db import DbSession
from ..k8s import inspect, metrics
from ..models import (
    App,
    AppState,
    AppType,
    Build,
    BuildPhase,
    BuildTrigger,
    GitCredential,
    GitCredentialScope,
    PendingAction,
    ScanResult,
    ScanStatus,
)
from ..schemas import (
    TYPE_FIELDS,
    AnalyticsOut,
    AppClone,
    AppCreate,
    AppOut,
    AppUpdate,
    BuildOut,
    DeployIn,
    MetricsLimits,
    MetricsOut,
    MetricsPoint,
    QueryInt,
    RestartInfo,
    RollbackIn,
    ScanOut,
    SecretsIn,
    StorageUsage,
    TagsOut,
    VulnerabilityOut,
    WebhookDeliveryOut,
    WebhookSecretOut,
)
from .credentials import attachable_credential, check_access, credential_apps
from .security import (
    User,
    get_current_user,
    managed_app,
    require_creator,
    require_publish,
    visible_app,
)

router = APIRouter(prefix="/api/v1", tags=["apps"])

MAX_TAGS = 20
MAX_TAG_LENGTH = 40


def _normalize_tags(tags: list[str]) -> list[str]:
    """Trim whitespace, drop empties, and dedupe case-insensitively (first
    casing seen wins) - free-typed tags otherwise accumulate near-duplicates
    like "ml" / "ML" / " ml " with no autocomplete stopping them.
    """
    seen: dict[str, str] = {}
    for raw in tags:
        t = raw.strip()
        if not t:
            continue
        if len(t) > MAX_TAG_LENGTH:
            raise HTTPException(422, f"tag {t!r} exceeds {MAX_TAG_LENGTH} characters")
        seen.setdefault(t.lower(), t)
    if len(seen) > MAX_TAGS:
        raise HTTPException(422, f"at most {MAX_TAGS} tags allowed per app")
    return list(seen.values())


def _get_app(db: Session, app_id: str, *, lock: bool = False) -> App:
    # lock: FOR UPDATE (PostgreSQL), for requests that change the app: they
    # and the reconciler's step on it (which takes the same lock) then run
    # one after the other, each seeing what the other committed
    app = db.get(App, app_id, with_for_update=lock)
    if app is None:
        raise HTTPException(404, "app not found")
    return app


def _visible(db: Session, app_id: str, user: User) -> App:
    return visible_app(user, _get_app(db, app_id))


def _managed(db: Session, app_id: str, user: User) -> App:
    return managed_app(user, _get_app(db, app_id, lock=True))


def _changeable(db: Session, app_id: str, user: User) -> App:
    """A managed app that isn't being deleted. Deleting is final (SPEC §6):
    a deploy or a rebuild-triggering change used to replace the pending
    delete, and the app was rebuilt instead of deleted."""
    app = _managed(db, app_id, user)
    if app.state == AppState.deleting:
        raise HTTPException(409, "app is being deleted")
    return app


def to_app_out(app: App, settings: Settings) -> AppOut:
    latest_scan = app.scan_results[-1] if app.scan_results else None
    webhook = None
    at, outcome = app.last_webhook_at, app.last_webhook_outcome
    # (webhooks.record_delivery sets both or neither: `or` is the same)
    if at is not None and outcome is not None:  # pragma: no mutate
        webhook = WebhookDeliveryOut(at=at, outcome=outcome, commit=app.last_webhook_commit)
    return AppOut(
        id=app.id,
        slug=app.slug,
        repo_url=app.repo_url,
        branch=app.branch,
        app_type=app.app_type,
        main_file=app.main_file,
        python_version=app.python_version,
        build_command=app.build_command,
        output_dir=app.output_dir,
        start_command=app.start_command,
        health_path=app.health_path,
        public=app.public,
        allowed_groups=app.allowed_groups or [],
        owner_groups=app.owner_groups or [],
        tags=app.tags or [],
        state=app.state,
        pending_action=app.pending_action or PendingAction.none,
        restart_pending=app.restart_pending,
        error=app.error,
        current_build_id=app.current_build_id,
        pinned_commit=app.pinned_commit,
        deployed_build_id=app.deployed_build_id,
        current_commit=app.deployed_commit,
        deployed_at=app.deployed_at,
        last_webhook=webhook,
        latest_scan=ScanOut.model_validate(latest_scan) if latest_scan else None,
        url=settings.app_url(app.slug),
        webhook_path=f"/webhooks/apps/{app.id}/{app.webhook_token}",
        webhook_secret_set=app.webhook_secret is not None,
        hibernate_enabled=app.hibernate_enabled,
        hibernate_after_seconds=app.hibernate_after_seconds,
        poll_enabled=app.poll_enabled,
        poll_interval_seconds=app.poll_interval_seconds,
        last_polled_at=app.last_polled_at,
        last_poll_error=app.last_poll_error,
        git_credential_id=app.git_credential_id,
        git_credential_name=app.git_credential.name if app.git_credential else None,
        storage_size=app.storage_size,
        last_active_at=app.last_active_at,
        created_at=app.created_at,
        updated_at=app.updated_at,
    )


def _validate_toml(text: str):
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise HTTPException(422, f"invalid TOML: {e}") from e


def _validate_poll_interval(value: int | None, settings: Settings) -> None:
    if value is not None and value < settings.git_poll_min_interval_seconds:
        raise HTTPException(
            422,
            "poll_interval_seconds must be >= "
            f"{settings.git_poll_min_interval_seconds} (platform minimum)",
        )


def _validate_hibernate_timeout(value: int | None, settings: Settings) -> None:
    if value is not None and value > settings.hibernation_max_timeout_seconds:
        raise HTTPException(
            422,
            "hibernate_after_seconds must be <= "
            f"{settings.hibernation_max_timeout_seconds} (platform maximum)",
        )


def _validate_storage_size(size: str, settings: Settings) -> None:
    """Persistent storage (issue #360): offered by the platform, and no
    larger than its maximum. (The schema checked the format.)"""
    if not settings.app_storage_enabled:
        raise HTTPException(422, "persistent storage is not enabled on this platform")
    if metrics.parse_quantity(size) > metrics.parse_quantity(settings.app_storage_max_size):
        raise HTTPException(
            422,
            f"storage_size must be at most {settings.app_storage_max_size} (platform maximum)",
        )


def _new_app(
    payload: AppCreate,
    db: Session,
    settings: Settings,
    user: User,
    credential: Callable[[], GitCredential | None],
) -> App:
    """An app created from `payload` (POST /apps, or a clone), once the
    request passes the creation checks. `credential` gives the app's git
    credential (checked and its access tested), after the other checks."""
    require_creator(user)
    if payload.public:
        require_publish(user, settings)
    owner_groups = payload.owner_groups if payload.owner_groups is not None else user.groups
    if not user.is_admin and not set(owner_groups) & set(user.groups):
        raise HTTPException(403, "owner_groups must include at least one of your own groups")
    if db.scalar(select(App).where(App.slug == payload.slug)):
        raise HTTPException(409, f"slug {payload.slug!r} already in use")
    python_version = None
    if payload.app_type != AppType.static:
        python_version = payload.python_version or settings.default_python_version
        if python_version not in settings.python_versions:
            raise HTTPException(
                422,
                f"unsupported python version {python_version!r}; "
                f"supported: {sorted(settings.python_versions)}",
            )
    secrets_toml = payload.secrets_toml
    if secrets_toml:
        _validate_toml(secrets_toml)
        secrets_toml = crypto.encrypt(secrets_toml, settings)
    _validate_poll_interval(payload.poll_interval_seconds, settings)
    _validate_hibernate_timeout(payload.hibernate_after_seconds, settings)
    if payload.storage_size is not None:
        _validate_storage_size(payload.storage_size, settings)
    cred = credential()
    app = App(
        slug=payload.slug,
        repo_url=payload.repo_url,
        branch=payload.branch,
        app_type=payload.app_type,
        main_file=payload.main_file,
        python_version=python_version,
        build_command=payload.build_command,
        output_dir=payload.output_dir,
        start_command=payload.start_command,
        health_path=payload.health_path,
        public=payload.public,
        allowed_groups=payload.allowed_groups,
        owner_groups=owner_groups,
        tags=_normalize_tags(payload.tags),
        secrets_toml=secrets_toml,
        state=AppState.created,
        pending_action=PendingAction.deploy,
        deploy_trigger=BuildTrigger.create,
        hibernate_enabled=payload.hibernate_enabled,
        hibernate_after_seconds=payload.hibernate_after_seconds,
        poll_enabled=payload.poll_enabled,
        poll_interval_seconds=payload.poll_interval_seconds,
        git_credential=cred,
        storage_size=payload.storage_size,
        requested_by=user.email,
    )
    db.add(app)
    db.flush()
    return app


def _requested_credential(
    db: Session, credential_id: str | None, payload: AppCreate, user: User, settings: Settings
) -> GitCredential | None:
    """The credential a new app asks for, if the user may attach it and it
    fits the app's repository; its access to the branch is tested."""
    if credential_id is None:
        return None
    cred = attachable_credential(db, credential_id, user, payload.repo_url)
    check_access(cred, payload.repo_url, payload.branch, settings)
    return cred


@router.post("/apps", response_model=AppOut, status_code=201)
def create_app(
    payload: AppCreate,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(get_current_user)],
):
    app = _new_app(
        payload,
        db,
        settings,
        user,
        lambda: _requested_credential(db, payload.git_credential_id, payload, user, settings),
    )
    activity.record(db, app.slug, "created", "info", user.email)
    return to_app_out(app, settings)


# -- clone (issue #385) -----------------------------------------------------------------

# the source's settings a clone starts from (the rest are new: builds,
# pinned_commit, the webhook token and secret, the volume's data...)
_CLONED_FIELDS = (
    "repo_url",
    "branch",
    "app_type",
    "main_file",
    "python_version",
    "build_command",
    "output_dir",
    "start_command",
    "health_path",
    "public",
    "allowed_groups",
    "owner_groups",
    "tags",
    "hibernate_enabled",
    "hibernate_after_seconds",
    "poll_enabled",
    "poll_interval_seconds",
    "storage_size",
)
# what holds the app's data rather than its build settings, the types that
# have it, and what it is: a clone to another type must drop it explicitly
_DATA_FIELDS: dict[str, tuple[tuple[AppType, ...], str]] = {
    "secrets_toml": ((AppType.streamlit, AppType.python), "secrets"),
    "storage_size": (TYPE_FIELDS["storage_size"], "persistent storage"),
}
_CREDENTIAL_HINT = "set git_credential_id to another credential, or to null for none"


def _change_type(source: App, fields: dict[str, Any], overrides: dict[str, Any]) -> None:
    """Drop from a clone's `fields` the source's build settings its new type
    doesn't take; refuse to drop its data (secrets, storage) unless the
    clone's `overrides` say so."""
    app_type = overrides.get("app_type") or source.app_type
    if app_type != source.app_type:
        for field, types in TYPE_FIELDS.items():
            if app_type not in types and field not in _DATA_FIELDS:
                fields.pop(field)
    for field, (types, what) in _DATA_FIELDS.items():
        if fields.get(field) and field not in overrides and app_type not in types:
            raise HTTPException(
                422,
                f"{source.slug} has {what}, which {app_type.value} apps can't have: "
                f"set {field} to null to clone it without",
            )


def _clone_payload(source: App, payload: AppClone, settings: Settings) -> AppCreate:
    """The new app: the source's settings, with the clone's overrides, as an
    AppCreate (validated like a new app). A type change drops the source's
    build settings the new type doesn't take; its secrets and storage only
    go when the clone says so (null), since they hold the app's data."""
    fields: dict[str, Any] = {f: getattr(source, f) for f in _CLONED_FIELDS}
    for field in ("allowed_groups", "owner_groups", "tags"):  # (nullable JSON columns)
        fields[field] = list(getattr(source, field) or [])
    if source.secrets_toml:
        fields["secrets_toml"] = crypto.decrypt(source.secrets_toml, settings)
    overrides = payload.model_dump(exclude_unset=True, exclude={"slug", "git_credential_id"})
    _change_type(source, fields, overrides)
    try:
        return AppCreate.model_validate({**fields, **overrides, "slug": payload.slug})
    except ValidationError as e:
        raise RequestValidationError(e.errors(include_url=False)) from e


def _free_credential_name(db: Session, base: str) -> str:
    """A credential name no credential has: `base`, or `base-2`, `base-3`..."""
    name, n = base, 1
    while db.scalar(select(GitCredential.id).where(GitCredential.name == name)):
        n += 1
        suffix = f"-{n}"
        name = base[: 63 - len(suffix)] + suffix
    return name


def _cloned_credential(
    db: Session, source: App, payload: AppCreate, user: User, settings: Settings
) -> GitCredential | None:
    """The clone's git credential, when the clone doesn't name one: the
    source's, if the user may attach it and it fits the clone's repository;
    an app's own credential (scope "app") is copied as the clone's own."""
    src = source.git_credential
    if src is None:
        return None
    if src.scope == GitCredentialScope.app:
        try:
            gitcred.check_repo(src.kind, src.host, payload.repo_url)
        except gitcred.CredentialError as e:
            raise HTTPException(
                422, f"{source.slug}'s git credential {src.name!r}: {e}; {_CREDENTIAL_HINT}"
            ) from e
        cred = GitCredential(
            name=_free_credential_name(db, payload.slug),
            kind=src.kind,
            scope=GitCredentialScope.app,
            host=src.host,
            username=src.username,
            secret=src.secret,  # encrypted, as it is
            known_hosts=src.known_hosts,
            owner_groups=[],
            created_by=user.email,
        )
    else:
        try:
            cred = attachable_credential(db, src.id, user, payload.repo_url)
        except HTTPException as e:
            raise HTTPException(422, f"{source.slug}'s {e.detail}; {_CREDENTIAL_HINT}") from e
    check_access(cred, payload.repo_url, payload.branch, settings)
    db.add(cred)
    return cred


@router.post(
    "/apps/{app_id}/clone",
    response_model=AppOut,
    status_code=201,
    responses={
        409: {"description": "the slug is already in use"},
        422: {
            "description": "the clone isn't a valid app (e.g. a static clone of an app with "
            "secrets or storage), or the source's git credential doesn't fit it"
        },
    },
)
def clone_app(
    app_id: str,
    payload: AppClone,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(get_current_user)],
):
    """Create an app from another one's settings (issue #385): its
    repository, branch, type and type-specific fields, access, tags,
    hibernation and poll settings, secrets, storage size (an empty volume)
    and git credential, each overridden by the field of the same name. Not
    its builds, pinned commit, webhook token and secret, nor its activity.
    The clone builds like any new app. This is how an app changes type:
    clone it with another `app_type`, then delete the original."""
    source = _managed(db, app_id, user)
    create = _clone_payload(source, payload, settings)

    def credential() -> GitCredential | None:
        if "git_credential_id" in payload.model_fields_set:
            return _requested_credential(db, payload.git_credential_id, create, user, settings)
        return _cloned_credential(db, source, create, user, settings)

    app = _new_app(create, db, settings, user, credential)
    activity.record(db, app.slug, f"cloned from {source.slug}", "info", user.email)
    activity.record(db, source.slug, f"cloned to {app.slug}", "info", user.email)
    return to_app_out(app, settings)


@router.get("/apps", response_model=list[AppOut])
def list_apps(
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(get_current_user)],
):
    from .security import can_see

    apps = db.scalars(select(App).order_by(App.created_at)).all()
    return [to_app_out(a, settings) for a in apps if can_see(user, a)]


@router.get("/tags", response_model=TagsOut)
def list_tags(
    db: DbSession,
    user: Annotated[User, Depends(get_current_user)],
    q: str = "",
    limit: QueryInt = 100,
):
    """Known tags for the console's tag pickers (create/edit forms, filter
    bar), collected from apps visible to the current user. ``q`` filters by
    case-insensitive substring; ``limit`` caps the response. Advisory only -
    free-typed tags are still accepted everywhere.
    """
    from .security import can_see

    apps = db.scalars(select(App)).all()
    names = {t for a in apps if can_see(user, a) for t in (a.tags or [])}
    if q:
        needle = q.lower()
        names = {n for n in names if needle in n.lower()}
    return {"tags": sorted(names)[: max(1, min(limit, 1000))]}


@router.get("/apps/{app_id}", response_model=AppOut)
def get_app(
    app_id: str,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(get_current_user)],
):
    return to_app_out(_visible(db, app_id, user), settings)


def _apply_rebuild_fields(app: App, payload: AppUpdate, settings: Settings) -> bool:
    """Update the fields that require a rebuild when changed; returns whether one is needed."""
    for field, types in TYPE_FIELDS.items():
        if app.app_type not in types and getattr(payload, field) is not None:
            raise HTTPException(422, f"{field} does not apply to {app.app_type.value} apps")

    needs_rebuild = False
    for field in ("branch", *_REBUILD_FIELDS):
        value = getattr(payload, field)
        if value is not None and value != getattr(app, field):
            if field == "python_version" and value not in settings.python_versions:
                raise HTTPException(422, f"unsupported python version {value!r}")
            setattr(app, field, value)
            needs_rebuild = True
            if field == "branch":
                # another branch to track: its head, not the pinned commit
                # (issue #355); the other fields rebuild the pinned commit
                app.pinned_commit = None
    return needs_rebuild


# type-specific fields that go into the image (storage_size and health_path
# restart the app instead)
_REBUILD_FIELDS = ("main_file", "python_version", "build_command", "output_dir", "start_command")


def _apply_health_path(db: Session, app: App, payload: AppUpdate, user: User) -> None:
    """A python app's probes (issue #361): the Deployment changes, not the
    image, so the app restarts with the current image (secrets_dirty), like
    new secrets."""
    if payload.health_path is None or payload.health_path == app.health_path:
        return
    app.health_path = payload.health_path
    app.secrets_dirty = True
    activity.record(db, app.slug, f"health path: {payload.health_path}", "info", user.email)


def _apply_owner_groups(app: App, owner_groups: list[str], user: User) -> None:
    if not user.is_admin:
        # owners may share ownership with other groups, but must keep at
        # least one of their own groups: no self-lockout, and full
        # transfers away require an admin
        if not owner_groups:
            raise HTTPException(
                422, "owner_groups cannot be empty (the app would become admins-only)"
            )
        if not set(owner_groups) & set(user.groups):
            raise HTTPException(
                403,
                "owner_groups must keep at least one of your own groups "
                "(ask an admin to transfer ownership entirely)",
            )
    app.owner_groups = owner_groups


def _apply_access_control(app: App, payload: AppUpdate, user: User, settings: Settings) -> None:
    # access control changes take effect live (authz reads the DB, the
    # reconciler converges the ingress) - no rebuild needed
    if payload.public is not None:
        if payload.public and not app.public:
            require_publish(user, settings)  # private -> public transition
        app.public = payload.public
    if payload.allowed_groups is not None:
        app.allowed_groups = payload.allowed_groups
    if payload.owner_groups is not None:
        _apply_owner_groups(app, payload.owner_groups, user)
    if payload.tags is not None:
        app.tags = _normalize_tags(payload.tags)


def _apply_lifecycle_settings(app: App, payload: AppUpdate, settings: Settings) -> None:
    if payload.hibernate_enabled is not None:
        app.hibernate_enabled = payload.hibernate_enabled
    if payload.hibernate_after_seconds is not None:
        _validate_hibernate_timeout(payload.hibernate_after_seconds, settings)
        app.hibernate_after_seconds = payload.hibernate_after_seconds
    if payload.poll_enabled is not None:
        app.poll_enabled = payload.poll_enabled
    if payload.poll_interval_seconds is not None:
        _validate_poll_interval(payload.poll_interval_seconds, settings)
        app.poll_interval_seconds = payload.poll_interval_seconds


def _apply_repo_url(db: Session, app: App, payload: AppUpdate, user: User) -> bool:
    """Another repository (issue #384): like a branch change, it unpins the
    app (a pinned commit is the old repository's) and rebuilds it. Earlier
    builds can no longer be redeployed (redeployable_builds). The credential
    is checked against it by _apply_git_credential. Returns whether it
    changed."""
    if payload.repo_url is None or payload.repo_url == app.repo_url:
        return False
    app.repo_url = payload.repo_url
    app.pinned_commit = None
    # (a password in the URL isn't recorded: credentials go in git credentials)
    activity.record(
        db, app.slug, f"repository: {gitcred.redact(app.repo_url)}", "info", user.email
    )
    return True


def _apply_git_credential(
    db: Session, app: App, payload: AppUpdate, user: User, settings: Settings, *, moved: bool
) -> None:
    """Attach, replace or (explicit null) detach the app's credential. A new
    one's access is tested first. An app's own credential (scope "app") goes
    with it. No rebuild: the image doesn't change - redeploy to build with it.
    moved: the repository changed in the same request, and a credential that
    stays is tested again against it (issue #384)."""
    changing = (
        "git_credential_id" in payload.model_fields_set
        and payload.git_credential_id != app.git_credential_id
    )
    if not changing:
        if moved and app.git_credential is not None:
            _recheck_credential(app.git_credential, app, settings)
        return
    old = app.git_credential
    cred = None
    if payload.git_credential_id is not None:
        cred = attachable_credential(db, payload.git_credential_id, user, app.repo_url)
        check_access(cred, app.repo_url, app.branch, settings)
    app.git_credential = cred
    db.flush()
    if old is not None and old.scope == GitCredentialScope.app and not credential_apps(db, old.id):
        db.delete(old)
    activity.record(
        db,
        app.slug,
        f"repository access: {cred.name if cred else 'none (public repository)'}",
        "info",
        user.email,
    )


def _recheck_credential(cred: GitCredential, app: App, settings: Settings) -> None:
    """The app's credential, kept for its new repository: it must fit the
    new host (and, for a token restricted to one, the new repository), and
    reach the branch. Refused here rather than at the next build, with
    what to do about it."""
    try:
        gitcred.check_repo(cred.kind, cred.host, app.repo_url)
    except gitcred.CredentialError as e:
        raise HTTPException(
            422,
            f"git credential {cred.name!r} doesn't fit the new repository: {e}; "
            "replace it (git_credential_id) or detach it (null) in the same request",
        ) from e
    check_access(cred, app.repo_url, app.branch, settings)


def _apply_storage(db: Session, app: App, payload: AppUpdate, user: User, settings: Settings):
    """Add a persistent volume, or grow it (issue #360). Never shrink or
    remove it: Kubernetes can't shrink a volume, and removing it would lose
    the app's data (deleting the app removes it). The app restarts with it:
    the reconciler re-applies the Deployment (secrets_dirty), creating or
    growing the volume first."""
    size = payload.storage_size
    if size is None:
        return
    if app.app_type == AppType.static:
        raise HTTPException(422, f"storage_size does not apply to {app.app_type.value} apps")
    current = app.storage_size
    if current is not None and metrics.parse_quantity(size) == metrics.parse_quantity(current):
        return
    _validate_storage_size(size, settings)
    if current is not None and metrics.parse_quantity(size) < metrics.parse_quantity(current):
        raise HTTPException(422, f"storage_size can only grow (the volume has {current})")
    app.storage_size = size
    app.secrets_dirty = True
    verb = "grown" if current else "added"
    activity.record(db, app.slug, f"persistent storage {verb}: {size}", "info", user.email)


@router.patch("/apps/{app_id}", response_model=AppOut)
def update_app(
    app_id: str,
    payload: AppUpdate,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(get_current_user)],
):
    app = _changeable(db, app_id, user)
    branch = app.branch
    needs_rebuild = _apply_rebuild_fields(app, payload, settings)
    moved = _apply_repo_url(db, app, payload, user)
    _apply_access_control(app, payload, user, settings)
    _apply_lifecycle_settings(app, payload, settings)
    # after the repository and branch: a credential is tested against them
    _apply_git_credential(db, app, payload, user, settings, moved=moved)
    _apply_storage(db, app, payload, user, settings)
    _apply_health_path(db, app, payload, user)
    if needs_rebuild or moved:
        # also during a build: the reconciler starts the next one when it
        # ends (as for a push), instead of the change waiting for a deploy
        app.pending_action = PendingAction.deploy
        app.deploy_trigger = (
            BuildTrigger.repo_change if moved or app.branch != branch else BuildTrigger.settings
        )
        app.requested_by = user.email
    return to_app_out(app, settings)


@router.delete("/apps/{app_id}", status_code=202)
def delete_app(
    app_id: str,
    db: DbSession,
    user: Annotated[User, Depends(get_current_user)],
):
    app = _managed(db, app_id, user)
    app.pending_action = PendingAction.delete
    app.state = AppState.deleting
    activity.record(db, app.slug, "delete requested", "warning", user.email)
    return {"status": "deleting"}


@router.post("/apps/{app_id}/deploy", status_code=202)
def deploy_app(
    app_id: str,
    db: DbSession,
    user: Annotated[User, Depends(get_current_user)],
    payload: Annotated[DeployIn | None, Body()] = None,
):
    """Build and deploy the head of the app's branch, or with `commit`, that
    commit: the app is then pinned to it (issue #355). Either way, a pinned
    app is pinned to what this deploy builds."""
    app = _changeable(db, app_id, user)
    if app.state == AppState.building:
        raise HTTPException(409, "a build is already in progress")
    commit = payload.commit if payload else None
    if commit is not None:
        activity.record(
            db, app.slug, f"deploy of commit {commit[:12]} (pinned)", "info", user.email
        )
    elif app.pinned_commit is not None:
        activity.record(db, app.slug, f"unpinned: deploying {app.branch}", "info", user.email)
    app.pinned_commit = commit
    app.pending_action = PendingAction.deploy
    app.deploy_trigger = BuildTrigger.manual
    app.requested_by = user.email
    if commit is not None:
        return {"status": f"deploy of commit {commit[:12]} scheduled"}
    return {"status": "deploy scheduled"}


def redeployable_builds(app: App, settings: Settings) -> set[str]:
    """The ids of the builds a rollback may redeploy: of the app's latest
    `rollback_builds` succeeded builds (SPEC FR-1.5), whose images the
    registry is expected to keep (docs/ADMIN.md, "Registry hygiene"), those
    of the app's current repository (issue #384). A rollback pins the app to
    the build's commit, and the next rebuild builds it: from another
    repository, the commit may not be there."""
    succeeded = [b for b in app.builds if b.phase == BuildPhase.succeeded and b.image]
    return {b.id for b in succeeded[-settings.rollback_builds :] if b.repo_url == app.repo_url}


@router.post(
    "/apps/{app_id}/rollback",
    status_code=202,
    responses={
        404: {"description": "unknown app, or the build isn't one of the app's"},
        409: {
            "description": "a build is in progress, the app is being deleted, or the build "
            "isn't one of the app's latest succeeded builds of its current repository"
        },
    },
)
def rollback_app(
    app_id: str,
    payload: RollbackIn,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(get_current_user)],
):
    """Redeploy one of the app's earlier builds, without rebuilding (issue
    #355): its image, by digest. The app is pinned to the build's commit, so
    that pushes and the git poll don't redeploy the branch head over it; the
    next deploy unpins it."""
    app = _changeable(db, app_id, user)
    if app.state == AppState.building:
        raise HTTPException(409, "a build is in progress: wait for it to finish")
    build = db.get(Build, payload.build_id)
    if build is None or build.app_id != app.id:
        raise HTTPException(404, "build not found")
    if build.repo_url != app.repo_url:
        raise HTTPException(
            409,
            f"build {build.id} can't be redeployed: it was built from another "
            f"repository ({build.repo_url})",
        )
    if build.id not in redeployable_builds(app, settings):
        raise HTTPException(
            409,
            f"build {build.id} can't be redeployed: only the app's latest "
            f"{settings.rollback_builds} succeeded builds can",
        )
    app.current_build_id = build.id
    app.current_image = build.image
    app.pinned_commit = build.commit_sha
    app.pending_action = PendingAction.rollback
    app.requested_by = user.email
    sha = f" ({build.commit_sha[:12]})" if build.commit_sha else ""
    activity.record(db, app.slug, f"rollback to build {build.id}{sha}", "warning", user.email)
    return {"status": f"rollback to build {build.id} scheduled"}


@router.post("/apps/{app_id}/reboot", status_code=202)
def reboot_app(
    app_id: str,
    db: DbSession,
    user: Annotated[User, Depends(get_current_user)],
):
    app = _changeable(db, app_id, user)
    if app.state not in (AppState.running, AppState.deploy_failed):
        raise HTTPException(409, f"cannot reboot app in state {app.state.value}")
    app.pending_action = PendingAction.reboot
    app.requested_by = user.email
    return {"status": "reboot scheduled"}


@router.post("/apps/{app_id}/wake", status_code=202)
def wake_app(
    app_id: str,
    db: DbSession,
    user: Annotated[User, Depends(get_current_user)],
):
    # waking requires no more than the app's normal sharing mode (SPEC FR-8.3)
    app = _visible(db, app_id, user)
    if app.state != AppState.sleeping:
        raise HTTPException(409, f"app is not sleeping (state={app.state.value})")
    app.wake_requested_at = datetime.now(UTC)
    return {"status": "waking"}


@router.get("/apps/{app_id}/builds", response_model=list[BuildOut])
def list_builds(
    app_id: str,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(get_current_user)],
):
    app = _visible(db, app_id, user)
    redeployable = redeployable_builds(app, settings)
    return [
        BuildOut.model_validate(b).model_copy(update={"redeployable": b.id in redeployable})
        for b in app.builds
    ]


@router.get("/apps/{app_id}/builds/{build_id}/logs", response_class=PlainTextResponse)
def build_logs(
    app_id: str,
    build_id: str,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(get_current_user)],
):
    app = _visible(db, app_id, user)
    build = db.get(Build, build_id)
    if build is None or build.app_id != app_id:
        raise HTTPException(404, "build not found")
    live = inspect.build_log_tail(build_id, settings)
    text = live or build.error or "[no logs available]"
    return gitcred.redact_credential(app.git_credential, text, settings)


@router.get("/apps/{app_id}/logs", response_class=PlainTextResponse)
def app_logs(
    app_id: str,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(get_current_user)],
    follow: bool = False,
    tail: QueryInt = 500,
):
    _visible(db, app_id, user)
    if follow:
        return StreamingResponse(
            inspect.app_log_stream(app_id, settings, tail=tail),
            media_type="text/plain",
        )
    return PlainTextResponse(inspect.app_log_tail(app_id, settings, tail=tail))


@router.get("/apps/{app_id}/metrics", response_model=MetricsOut)
def app_metrics(
    app_id: str,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(get_current_user)],
):
    app = _visible(db, app_id, user)
    series = [MetricsPoint(t=s.ts, cpu=s.cpu, mem=s.mem) for s in metrics.store.series(app_id)]
    restarts = metrics.restart_counts.get(app_id)
    storage = None
    if app.storage_size:
        usage = metrics.volume_usage.get(app_id)
        storage = StorageUsage(
            size=app.storage_size,
            used=usage.used if usage else None,
            capacity=usage.capacity if usage else None,
        )
    return MetricsOut(
        available=bool(series),
        limits=MetricsLimits(
            cpu=metrics.parse_quantity(settings.app_cpu_limit),
            mem=metrics.parse_quantity(settings.app_mem_limit),
        ),
        current=series[-1] if series else None,
        series=series,
        restarts=RestartInfo(
            count=restarts.count, last_reason=restarts.last_reason, last_at=restarts.last_at
        )
        if restarts
        else None,
        storage=storage,
    )


@router.get("/apps/{app_id}/analytics", response_model=AnalyticsOut)
def app_analytics(
    app_id: str,
    db: DbSession,
    user: Annotated[User, Depends(get_current_user)],
):
    # same visibility as Metrics/Logs (SPEC FR-7.3: owner(s) and Admins - only
    # owning groups and admins can see the app at all, see security.can_see)
    app = _visible(db, app_id, user)
    return analytics.summary(db, app)


@router.get("/apps/{app_id}/secrets", response_class=PlainTextResponse)
def get_secrets(
    app_id: str,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(get_current_user)],
):
    ciphertext = _managed(db, app_id, user).secrets_toml
    return crypto.decrypt(ciphertext, settings) if ciphertext else ""


@router.put("/apps/{app_id}/secrets", status_code=202)
def put_secrets(
    app_id: str,
    payload: SecretsIn,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(get_current_user)],
):
    app = _changeable(db, app_id, user)
    _validate_toml(payload.secrets_toml)
    app.secrets_toml = (
        crypto.encrypt(payload.secrets_toml, settings) if payload.secrets_toml else None
    )
    app.secrets_dirty = True
    return {"status": "secrets updated; app will restart"}


@router.post("/apps/{app_id}/webhook-secret", response_model=WebhookSecretOut)
def rotate_webhook_secret(
    app_id: str,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(get_current_user)],
):
    """Generate a new webhook secret, replacing any previous one. From now
    on the push webhook requires deliveries signed with it. Returned once:
    only its existence is shown afterwards (`webhook_secret_set`)."""
    app = _changeable(db, app_id, user)
    secret = pysecrets.token_urlsafe(32)
    app.webhook_secret = crypto.encrypt(secret, settings)
    activity.record(db, app.slug, "webhook secret changed", "info", user.email)
    return WebhookSecretOut(secret=secret)


@router.delete("/apps/{app_id}/webhook-secret", status_code=202)
def delete_webhook_secret(
    app_id: str,
    db: DbSession,
    user: Annotated[User, Depends(get_current_user)],
):
    """Remove the webhook secret: deliveries are no longer required to be signed."""
    app = _changeable(db, app_id, user)
    if app.webhook_secret is not None:
        app.webhook_secret = None
        activity.record(db, app.slug, "webhook secret removed", "warning", user.email)
    return {"status": "webhook secret removed"}


@router.get("/apps/{app_id}/scans", response_model=list[ScanOut])
def list_scans(
    app_id: str,
    db: DbSession,
    user: Annotated[User, Depends(get_current_user)],
):
    app = _visible(db, app_id, user)
    return list(reversed(app.scan_results))


def _get_scan(db: Session, app_id: str, scan_id: str) -> ScanResult:
    scan = db.get(ScanResult, scan_id)
    if scan is None or scan.app_id != app_id:
        raise HTTPException(404, "scan not found")
    return scan


@router.get(
    "/apps/{app_id}/scans/{scan_id}/vulnerabilities",
    response_model=list[VulnerabilityOut],
    responses={404: {"description": "scan not found"}},
)
def scan_vulnerabilities(
    app_id: str,
    scan_id: str,
    db: DbSession,
    user: Annotated[User, Depends(get_current_user)],
):
    _visible(db, app_id, user)
    return list(_get_scan(db, app_id, scan_id).vulnerabilities)


@router.post("/apps/{app_id}/scan", status_code=202)
def request_scan(
    app_id: str,
    db: DbSession,
    user: Annotated[User, Depends(get_current_user)],
):
    app = _changeable(db, app_id, user)
    if not app.current_image:
        raise HTTPException(409, "app has no deployed image yet")
    latest = app.scan_results[-1] if app.scan_results else None
    if latest and latest.status in (ScanStatus.pending, ScanStatus.running):
        raise HTTPException(409, "a scan is already in progress")
    app.scan_requested_at = datetime.now(UTC)
    return {"status": "scan scheduled"}
