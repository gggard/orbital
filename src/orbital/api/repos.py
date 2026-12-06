"""Repository inspection (issue #400): what's in a repository before an app
is made from it, for the console's New app dialog - reachable or not,
public or private, its default branch, the app type it looks like and its
likely main files.

The control plane reads the repository the way the git poll does
(gitutil.inspect_remote: no checkout, nothing kept) and describes it with
the build's own rules (orbital.detection). A credential is used as a build
uses it: only one the caller may give an app, only on its own host
(gitcred.check_repo), through files, and only if the repository asks for
one: an HTTPS repository is tried without it first, so a public one is
reported as such.

Each call makes the control plane contact a git host: it's limited per
user (Settings.repo_inspect_rate_limit_per_minute), in time
(Settings.repo_inspect_timeout_seconds) and in number at once.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from .. import detection, gitcred, gitutil
from ..config import Settings, get_settings
from ..db import DbSession
from ..gitutil import RemoteError, RemoteErrorKind
from ..models import AppType, GitCredential, GitCredentialKind
from ..ratelimit import rate_limit_repo_inspect
from ..schemas import _branch, _repo_url
from .credentials import bound_app, credential_apps
from .security import (
    User,
    can_attach_credential,
    can_manage,
    can_see_credential,
    get_current_user,
    require_creator,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/repos", tags=["repos"])

# inspections running at once, whoever asks (each runs git for seconds)
MAX_CONCURRENT_INSPECTIONS = 4
_slots = threading.BoundedSemaphore(MAX_CONCURRENT_INSPECTIONS)


class RepoInspectIn(BaseModel):
    repo_url: str = Field(min_length=1)
    # the branch to look at; the repository's default branch if not given
    branch: str | None = Field(default=None, min_length=1)
    # a private repository's credential (GET /git-credentials): one you may
    # give an app; only used if the repository asks for one
    git_credential_id: str | None = Field(default=None, max_length=12)

    @field_validator("repo_url")
    @classmethod
    def repo_url_remote(cls, v: str) -> str:
        return _repo_url(v)

    @field_validator("branch")
    @classmethod
    def branch_valid(cls, v: str | None) -> str | None:
        return _branch(v) if v is not None else v


class RepoInspectOut(BaseModel):
    # the repository could be read (with the credential, if one was needed)
    reachable: bool
    # the host wants a credential for it: private (or, to the host, missing)
    needs_credential: bool
    # the repository's default branch (its HEAD), when the host says
    default_branch: str | None = None
    # the branch looked at: the one asked for, or the default branch
    branch: str | None = None
    # the app type it looks like; None if nothing fits
    detected_type: AppType | None = None
    # streamlit: the files that import streamlit, best first; python: the
    # Python files at the root, best first (for a start command); else empty
    main_file_candidates: list[str] = []
    # the dependency file a build would install from (streamlit and python)
    dependency_file: str | None = None
    # notable files found (requirements.txt, package.json, index.html...)
    files_found: list[str] = []
    # what a build would warn about or fail on (e.g. an unsupported Pipfile)
    warnings: list[str] = []
    # why the repository couldn't be (fully) read, for the user; never
    # holds a credential
    error: str | None = None
    # the same, for code: auth, not_found, host, tls, host_key, timeout,
    # branch, empty, other
    error_code: RemoteErrorKind | None = None


def _usable_credential(db: Session, credential_id: str, user: User) -> GitCredential:
    """A credential `user` could give the app being created (as
    POST /apps checks), or their app's own credential."""
    cred = db.get(GitCredential, credential_id)
    bound = bound_app(cred, credential_apps(db, cred.id)) if cred is not None else None
    if cred is None or not can_see_credential(user, cred, bound):
        raise HTTPException(422, f"unknown git credential {credential_id!r}")
    own_app = bound is not None and can_manage(user, bound)
    if not own_app and not can_attach_credential(user, cred, bound):
        raise HTTPException(403, f"you can't use git credential {cred.name!r}")
    return cred


@contextmanager
def _slot() -> Iterator[None]:
    if not _slots.acquire(blocking=False):
        raise HTTPException(
            429,
            "too many repository inspections in progress, please retry in a few seconds",
            headers={"Retry-After": "5"},
        )
    try:
        yield
    finally:
        _slots.release()


def _unreachable(e: RemoteError, needs_credential: bool) -> RepoInspectOut:
    reached = e.kind in (RemoteErrorKind.BRANCH, RemoteErrorKind.EMPTY)
    return RepoInspectOut(
        reachable=reached,
        needs_credential=needs_credential,
        default_branch=e.default_branch,
        error=str(e),
        error_code=e.kind,
    )


def _read(
    repo_url: str,
    branch: str | None,
    timeout: float,
    auth: gitcred.GitAuth | None,
    settings: Settings,
) -> gitutil.RemoteTree:
    return gitutil.inspect_remote(
        repo_url,
        branch,
        read=detection.files_to_read,
        timeout=timeout,
        auth=auth,
        trusted_ca=settings.trusted_ca,
    )


class _ReadFailed(Exception):
    def __init__(self, error: RemoteError, used_credential: bool) -> None:
        super().__init__(str(error))
        self.error, self.used_credential = error, used_credential


def _read_as_needed(
    repo_url: str, branch: str | None, auth: gitcred.GitAuth | None, settings: Settings
) -> tuple[gitutil.RemoteTree, bool]:
    """The repository's tree, and whether the credential was used: an HTTPS
    token is only sent if the repository asks for it (anonymously first).
    Raises _ReadFailed."""
    start = time.monotonic()
    timeout = settings.repo_inspect_timeout_seconds
    anonymous_first = auth is not None and auth.kind is GitCredentialKind.https_token
    try:
        return _read(repo_url, branch, timeout, None if anonymous_first else auth, settings), (
            auth is not None and not anonymous_first
        )
    except RemoteError as e:
        asks = e.kind in (RemoteErrorKind.AUTH, RemoteErrorKind.NOT_FOUND)
        if not (anonymous_first and asks):
            raise _ReadFailed(e, auth is not None and not anonymous_first) from e
        left = timeout - (time.monotonic() - start)
        if left <= 0:
            timed_out = RemoteError(RemoteErrorKind.TIMEOUT, "the git host didn't answer in time")
            raise _ReadFailed(timed_out, False) from e
    try:
        return _read(repo_url, branch, left, auth, settings), True
    except RemoteError as e:
        raise _ReadFailed(e, True) from e


def _worded(e: RemoteError, used_credential: bool, credential_name: str) -> RemoteError:
    """An authentication failure, said for what was tried."""
    if e.kind is not RemoteErrorKind.AUTH:
        return e
    if used_credential:
        return RemoteError(
            e.kind,
            f"git credential {credential_name!r} was refused, or has no access to this repository",
        )
    return RemoteError(
        e.kind, "the repository is private (or doesn't exist): choose a git credential for it"
    )


def inspect(
    repo_url: str,
    branch: str | None,
    auth: gitcred.GitAuth | None,
    credential_name: str,
    settings: Settings,
) -> RepoInspectOut:
    """The inspection itself, once the request is allowed."""
    location = gitcred.repo_location(repo_url)
    if auth is None and location is not None and location[0] == "ssh":
        # never tried: ssh would offer the control plane's own keys
        return RepoInspectOut(
            reachable=False,
            needs_credential=True,
            error="an SSH repository needs a git credential (an SSH deploy key), "
            "or use its https:// URL",
            error_code=RemoteErrorKind.AUTH,
        )
    try:
        tree, used_credential = _read_as_needed(repo_url, branch, auth, settings)
    except _ReadFailed as failed:
        e = _worded(failed.error, failed.used_credential, credential_name)
        return _unreachable(e, failed.used_credential or e.kind is RemoteErrorKind.AUTH)

    found = detection.detect(
        tree.paths, tree.contents, system_packages_allowed=bool(settings.system_packages_allowed)
    )
    warnings = found.warnings
    if tree.truncated:
        warnings = [
            f"the repository has more than {gitutil.MAX_TREE_ENTRIES} files: "
            "only some were looked at",
            *warnings,
        ]
    return RepoInspectOut(
        reachable=True,
        needs_credential=used_credential,
        default_branch=tree.default_branch,
        branch=tree.branch,
        detected_type=AppType(found.app_type) if found.app_type else None,
        main_file_candidates=found.main_file_candidates,
        dependency_file=found.dependency_file,
        files_found=found.files_found,
        warnings=warnings,
    )


@router.post(
    "/inspect",
    responses={
        403: {"description": "your role can't create apps, or can't use that credential"},
        422: {
            "description": "not a remote git URL or branch name, an unknown git credential, "
            "or one that isn't for this repository's host"
        },
        429: {"description": "rate limited (per user), or too many inspections at once"},
    },
)
def inspect_repository(
    payload: RepoInspectIn,
    db: DbSession,
    user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> RepoInspectOut:
    """Reads a repository without a checkout and describes it as a build
    would see it. A repository git can't read is still a 200, with
    `reachable: false` and `error`; refusals of the request itself are 4xx."""
    require_creator(user)
    rate_limit_repo_inspect(user.email, settings)
    auth = None
    credential_name = ""
    if payload.git_credential_id is not None:
        cred = _usable_credential(db, payload.git_credential_id, user)
        credential_name = cred.name
        try:
            gitcred.check_repo(cred.kind, cred.host, payload.repo_url)
            auth = gitcred.auth_for(cred, settings)
        except gitcred.CredentialError as e:
            raise HTTPException(422, f"git credential {cred.name!r}: {e}") from e
    # nothing to write: end the transaction (and SQLite's write lock, taken
    # up front for a POST) before git talks to the host for seconds
    db.commit()
    with _slot():
        result = inspect(payload.repo_url, payload.branch, auth, credential_name, settings)
    host = (gitcred.repo_location(payload.repo_url) or ("", "?"))[1]
    outcome = result.error_code or result.detected_type
    log.info(
        "repository inspection on %s by %s: %s",
        host,
        user.email,
        outcome.value if outcome else "nothing detected",
    )
    return result
