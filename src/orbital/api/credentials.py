"""Git credentials for private repositories (issue #356): create, list,
delete. Their secret is write-only. Apps reference one by id
(`git_credential_id`, api/apps.py), which tests its access first."""

from collections import defaultdict
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import crypto, gitcred, gitutil
from ..config import Settings, get_settings
from ..db import DbSession
from ..models import App, GitCredential, GitCredentialKind, GitCredentialScope
from ..schemas import GitCredentialCreate, GitCredentialOut
from .security import (
    User,
    can_attach_credential,
    can_manage_credential,
    can_see,
    can_see_credential,
    get_current_user,
    require_admin,
    require_creator,
)

router = APIRouter(prefix="/api/v1/git-credentials", tags=["git-credentials"])

# the access test runs while the request waits: shorter than the poller's
ACCESS_TEST_TIMEOUT_SECONDS = 20


def apps_by_credential(db: Session) -> dict[str, list[App]]:
    """The apps using each credential, by credential id (slug order)."""
    query = select(App).where(App.git_credential_id.is_not(None)).order_by(App.slug)
    using: dict[str, list[App]] = defaultdict(list)
    for app in db.scalars(query):
        assert app.git_credential_id is not None
        using[app.git_credential_id].append(app)
    return using


def credential_apps(db: Session, credential_id: str) -> list[App]:
    """The apps using one credential (slug order)."""
    query = select(App).where(App.git_credential_id == credential_id).order_by(App.slug)
    return list(db.scalars(query))


def bound_app(cred: GitCredential, apps: list[App]) -> App | None:
    """The app an app-scoped credential belongs to (None while unattached)."""
    if cred.scope == GitCredentialScope.app and apps:
        return apps[0]
    return None


def to_credential_out(cred: GitCredential, apps: list[App], user: User) -> GitCredentialOut:
    return GitCredentialOut(
        id=cred.id,
        name=cred.name,
        kind=cred.kind,
        scope=cred.scope,
        host=cred.host,
        username=cred.username,
        owner_groups=cred.owner_groups or [],
        created_by=cred.created_by,
        created_at=cred.created_at,
        last_used_at=cred.last_used_at,
        apps=[a.slug for a in apps if can_see(user, a)],
    )


def _validated_secret(payload: GitCredentialCreate) -> tuple[str, str | None, str | None]:
    """(secret, username, known_hosts) of a new credential, checked here
    rather than by pydantic so that a 422 never echoes the secret."""
    try:
        if payload.kind == GitCredentialKind.https_token:
            return _token_secret(payload)
        return _deploy_key_secret(payload)
    except gitcred.CredentialError as e:
        raise HTTPException(422, str(e)) from e


def _token_secret(payload: GitCredentialCreate) -> tuple[str, str | None, None]:
    for field in ("private_key", "known_hosts"):
        if getattr(payload, field) is not None:
            raise gitcred.CredentialError(f"{field} is only valid for ssh_key credentials")
    if payload.token is None:
        raise gitcred.CredentialError("an https_token credential needs a token")
    username = payload.username
    return (
        gitcred.check_token(payload.token),
        gitcred.check_username(username) if username is not None else None,
        None,
    )


def _deploy_key_secret(payload: GitCredentialCreate) -> tuple[str, None, str]:
    for field in ("token", "username"):
        if getattr(payload, field) is not None:
            raise gitcred.CredentialError(f"{field} is only valid for https_token credentials")
    if payload.private_key is None or payload.known_hosts is None:
        raise gitcred.CredentialError("an ssh_key credential needs a private_key and known_hosts")
    return (
        gitcred.normalize_private_key(payload.private_key),
        None,
        gitcred.normalize_known_hosts(payload.known_hosts),
    )


def _owner_groups(payload: GitCredentialCreate, user: User) -> list[str]:
    if payload.scope == GitCredentialScope.platform:
        require_admin(user)
    if payload.scope != GitCredentialScope.group:
        if payload.owner_groups:
            raise HTTPException(422, "owner_groups is only valid for group credentials")
        return []
    groups = payload.owner_groups if payload.owner_groups is not None else user.groups
    if not groups:
        raise HTTPException(422, "a group credential needs owner_groups")
    if not user.is_admin and not set(groups) & set(user.groups):
        raise HTTPException(403, "owner_groups must include at least one of your own groups")
    return list(dict.fromkeys(groups))


@router.post(
    "",
    response_model=GitCredentialOut,
    status_code=201,
    responses={
        403: {
            "description": "a group credential without one of your groups, or a platform-wide "
            "one by a non-admin"
        },
        409: {"description": "the name is already in use"},
        422: {"description": "an invalid secret, host, name or scope (never echoing the secret)"},
    },
)
def create_credential(
    payload: GitCredentialCreate,
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[User, Depends(get_current_user)],
):
    require_creator(user)
    owner_groups = _owner_groups(payload, user)
    secret, username, known_hosts = _validated_secret(payload)
    if db.scalar(select(GitCredential).where(GitCredential.name == payload.name)):
        raise HTTPException(409, f"git credential name {payload.name!r} already in use")
    cred = GitCredential(
        name=payload.name,
        kind=payload.kind,
        scope=payload.scope,
        host=payload.host,
        username=username,
        secret=crypto.encrypt(secret, settings),
        known_hosts=known_hosts,
        owner_groups=owner_groups,
        created_by=user.email,
    )
    db.add(cred)
    db.flush()
    return to_credential_out(cred, [], user)


@router.get("", response_model=list[GitCredentialOut])
def list_credentials(
    db: DbSession,
    user: Annotated[User, Depends(get_current_user)],
):
    """The credentials you can see (never their secret)."""
    using = apps_by_credential(db)
    creds = db.scalars(select(GitCredential).order_by(GitCredential.name)).all()
    return [
        to_credential_out(c, using[c.id], user)
        for c in creds
        if can_see_credential(user, c, bound_app(c, using[c.id]))
    ]


@router.delete(
    "/{credential_id}",
    responses={
        403: {"description": "your role, or the credential's scope, doesn't let you delete it"},
        404: {"description": "unknown credential, or one you can't see"},
        409: {"description": "apps still use it"},
    },
)
def delete_credential(
    credential_id: str,
    db: DbSession,
    user: Annotated[User, Depends(get_current_user)],
):
    # FOR UPDATE (PostgreSQL): an attach of this credential waits for the
    # delete, and the other way round (SQLite serializes writers anyway)
    cred = db.get(GitCredential, credential_id, with_for_update=True)
    if cred is None:
        raise HTTPException(404, "git credential not found")
    apps = credential_apps(db, cred.id)
    bound = bound_app(cred, apps)
    if not can_see_credential(user, cred, bound):
        raise HTTPException(404, "git credential not found")
    if not can_manage_credential(user, cred, bound):
        raise HTTPException(403, "read-only access: your role cannot delete this credential")
    if apps:
        visible = [a.slug for a in apps if can_see(user, a)]
        names = f": {', '.join(visible)}" if visible else ""
        raise HTTPException(
            409,
            f"git credential {cred.name!r} is used by {len(apps)} app(s){names}; "
            "change their repository access first",
        )
    db.delete(cred)
    return {"status": "deleted"}


# -- used by api/apps.py --------------------------------------------------------------


def attachable_credential(
    db: Session, credential_id: str, user: User, repo_url: str
) -> GitCredential:
    """The credential `user` asked to give an app (one they manage, being
    created or changed to it), if they may and it fits the repository."""
    # FOR UPDATE: two apps can't both take an unattached app credential, nor
    # an app take one being deleted
    cred = db.get(GitCredential, credential_id, with_for_update=True)
    if cred is None:
        raise HTTPException(422, f"unknown git credential {credential_id!r}")
    bound = bound_app(cred, credential_apps(db, cred.id))
    if not can_see_credential(user, cred, bound):
        raise HTTPException(422, f"unknown git credential {credential_id!r}")
    if bound is not None:
        # (an app never asks for its own credential again: an unchanged
        # git_credential_id is no change, api/apps.py)
        raise HTTPException(409, f"git credential {cred.name!r} belongs to another app")
    if not can_attach_credential(user, cred, None):  # nothing bound: see above
        raise HTTPException(
            403, f"you can't use git credential {cred.name!r} (not one of your groups')"
        )
    try:
        gitcred.check_repo(cred.kind, cred.host, repo_url)
    except gitcred.CredentialError as e:
        raise HTTPException(422, f"git credential {cred.name!r}: {e}") from e
    return cred


def check_access(cred: GitCredential, repo_url: str, branch: str, settings: Settings) -> None:
    """Test access on save: `git ls-remote` of the branch with the
    credential, so a wrong token fails when it's entered, not at the first
    build."""
    failed = f"repository access test with git credential {cred.name!r} failed"
    try:
        auth = gitcred.auth_for(cred, settings)
    except gitcred.CredentialError as e:
        raise HTTPException(422, f"{failed}: {e}") from e
    try:
        gitutil.resolve_branch_head(
            repo_url,
            branch,
            timeout=ACCESS_TEST_TIMEOUT_SECONDS,
            auth=auth,
            # trusted CA certificates (orbital.tls), when there are any
            **({"trusted_ca": settings.trusted_ca} if settings.trusted_ca else {}),
        )
    except gitutil.GitError as e:
        raise HTTPException(422, f"{failed}: {gitcred.redact(str(e), auth.secrets)}") from e
    cred.last_used_at = datetime.now(UTC)
