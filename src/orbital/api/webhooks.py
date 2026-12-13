"""Git push webhook (SPEC §4.2, FR-2.1).

`POST /webhooks/apps/{app_id}/{token}` redeploys the app. The token in the
path authenticates the sender. When the app has a webhook secret, the git
host's signature is required too: GitHub, Gitea and Forgejo sign the body
with HMAC-SHA256, and GitLab echoes the secret in `X-Gitlab-Token`.

The payload, when it's one a git host sends, decides whether to deploy:
only a push to the tracked branch does, and not when that commit is already
the app's current build. Any other body (a generic sender, a `curl` from a
CI job) redeploys, as before (#365).

Every delivery with the app's token is recorded on the app (issue #399):
when, what it did (models.WebhookOutcome) and the pushed commit, so the
console can show whether the git host reaches the platform and why a push
didn't deploy. A refused signature or an unreadable secret is recorded too
(with no commit: the body isn't trusted), then answered 401 or 503.
"""

import hashlib
import hmac
import json
import logging
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import parse_qs

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from .. import crypto
from ..config import Settings, get_settings
from ..db import DbSession
from ..models import App, AppState, Build, BuildTrigger, PendingAction, WebhookOutcome
from ..ratelimit import rate_limit_webhook

log = logging.getLogger(__name__)

router = APIRouter(tags=["webhooks"])

# Push payloads are small (GitHub and GitLab list at most 20 commits), and
# the endpoint reads the body before it knows the sender: a cap keeps an
# unauthenticated request from making the control plane buffer much.
MAX_PAYLOAD_BYTES = 5 * 1024 * 1024

# the event header each git host sends, and its value for a branch push.
# Gitea and Forgejo also send X-GitHub-Event (and X-Gogs-Event) for
# compatibility, with the same event names.
PUSH_EVENTS = {
    "x-github-event": "push",
    "x-gitea-event": "push",
    "x-forgejo-event": "push",
    "x-gogs-event": "push",
    "x-gitlab-event": "Push Hook",
}

# HMAC-SHA256 of the body, hex: GitHub (and Gitea, Forgejo) as "sha256=<hex>"
# in X-Hub-Signature-256, Gitea, Forgejo and Gogs as bare hex in their own
# header
SIGNATURE_HEADERS = {
    "x-hub-signature-256": "sha256=",
    "x-gitea-signature": "",
    "x-forgejo-signature": "",
    "x-gogs-signature": "",
}

# what git hosts send as the new commit when a branch is deleted
NULL_SHA = "0" * 40
# a commit id as recorded (App.last_webhook_commit): anything else in a
# payload's "after" isn't one
COMMIT_RE = re.compile(r"[0-9a-f]{40}")


async def read_payload(request: Request) -> bytes:
    """The request body, refused (413) beyond MAX_PAYLOAD_BYTES."""
    # pragma below: Starlette's header lookup ignores case, and any default
    # that isn't all digits skips the check alike
    declared = request.headers.get("content-length", "")  # pragma: no mutate
    if declared.isdigit() and int(declared) > MAX_PAYLOAD_BYTES:
        raise HTTPException(413, "webhook payload too large")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_PAYLOAD_BYTES:
            raise HTTPException(413, "webhook payload too large")
    return bytes(body)


def signature_valid(secret: str, body: bytes, headers: Mapping[str, str]) -> bool:
    """True when one of the git hosts' signature headers matches `secret`.

    Compared in constant time, as bytes: a header with non-ASCII characters
    is just a mismatch, not an error."""
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest().encode()
    for name, prefix in SIGNATURE_HEADERS.items():
        value = headers.get(name)
        if value is None or not value.startswith(prefix):
            continue
        if hmac.compare_digest(value[len(prefix) :].strip().lower().encode(), expected):
            return True
    token = headers.get("x-gitlab-token")
    return token is not None and hmac.compare_digest(token.encode(), secret.encode())


def parse_payload(body: bytes, content_type: str) -> dict[str, Any] | None:
    """The JSON object a git host sent, or None for any other body.

    GitHub can also send it form-encoded, as the `payload` field."""
    try:
        if content_type.startswith("application/x-www-form-urlencoded"):
            fields = parse_qs(body.decode(), max_num_fields=10)
            if "payload" not in fields:
                return None
            data = json.loads(fields["payload"][0])
        else:
            data = json.loads(body)
    except ValueError:  # includes UnicodeDecodeError and JSONDecodeError
        return None
    return data if isinstance(data, dict) else None


# how much of a request-supplied value (event name, ref) a reason quotes
MAX_QUOTED_LENGTH = 100


def quoted(value: str) -> str:
    """A request-supplied value made safe to log and echo back: control and
    other non-printable characters escaped (a newline can't start a forged
    log line) and long values cut."""
    cut = value[:MAX_QUOTED_LENGTH]
    safe = "".join(c if c.isprintable() else repr(c)[1:-1] for c in cut)
    return safe + ("..." if len(value) > MAX_QUOTED_LENGTH else "")


def ignored(
    app: App,
    headers: Mapping[str, str],
    payload: dict[str, Any] | None,
    current_sha: str | None,
) -> tuple[WebhookOutcome, str] | None:
    """Why this delivery doesn't redeploy the app, as an outcome and a
    reason, or None if it does.

    `current_sha` is the commit of the app's current build."""
    for header, push in PUSH_EVENTS.items():
        event = headers.get(header)
        if event is not None and event != push:
            return WebhookOutcome.ignored_event, f"{quoted(event)} event"
    if app.pinned_commit:
        # a rollback, or a deploy of a given commit (issue #355)
        return (
            WebhookOutcome.pinned,
            f"the app is pinned to {app.pinned_commit[:12]}; deploy it to unpin it",
        )
    if payload is None:
        return None  # a generic sender: any POST redeploys
    ref = payload.get("ref")
    if isinstance(ref, str) and ref not in (f"refs/heads/{app.branch}", app.branch):
        return WebhookOutcome.ignored_branch, f"push to {quoted(ref)}, the app tracks {app.branch}"
    after = payload.get("after")
    if not isinstance(after, str):
        return None
    if after == NULL_SHA:
        return WebhookOutcome.branch_deleted, f"{app.branch} was deleted"
    if after == current_sha:
        if app.state == AppState.building:
            return WebhookOutcome.already_current, f"{after[:12]} is already being built"
        if app.state in (AppState.deploying, AppState.running, AppState.sleeping):
            return WebhookOutcome.already_current, f"{after[:12]} is already deployed"
    return None


def ignore_reason(
    app: App,
    headers: Mapping[str, str],
    payload: dict[str, Any] | None,
    current_sha: str | None,
) -> str | None:
    """Why this delivery doesn't redeploy the app, or None if it does."""
    outcome = ignored(app, headers, payload, current_sha)
    return outcome[1] if outcome else None


def pushed_commit(payload: dict[str, Any] | None) -> str | None:
    """The commit a git host's push payload names ("after"), if it's a
    commit id; None for any other body, and for a deleted branch."""
    after = payload.get("after") if payload else None
    if isinstance(after, str) and COMMIT_RE.fullmatch(after) and after != NULL_SHA:
        return after
    return None


def record_delivery(app: App, outcome: WebhookOutcome, commit: str | None = None) -> None:
    """The app's last webhook delivery (issue #399)."""
    app.last_webhook_at = datetime.now(UTC)
    app.last_webhook_outcome = outcome
    app.last_webhook_commit = commit


@router.post(
    "/webhooks/apps/{app_id}/{token}",
    status_code=202,
    responses={
        401: {"description": "the app has a webhook secret and the delivery isn't signed with it"},
        404: {"description": "unknown app, or wrong token"},
        413: {"description": "payload larger than 5 MiB"},
        429: {"description": "the app's webhook rate limit"},
        503: {"description": "the app's webhook secret doesn't decrypt with the platform's key"},
    },
)
def git_push_webhook(
    app_id: str,
    token: str,
    request: Request,
    _rate_limit: Annotated[None, Depends(rate_limit_webhook)],
    # read before the database is touched: no transaction (or, on SQLite,
    # write lock) stays open while a client sends its body
    body: Annotated[bytes, Depends(read_payload)],
    db: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
):
    """Push webhook for GitHub, GitLab, Gitea, Forgejo, or any sender: see
    the module docstring for what deploys."""
    # locked like the API's changes, so the reconciler can't write over the
    # deploy requested here with a stale read (docs/DEVELOPMENT.md,
    # "Concurrency tests")
    app = db.get(App, app_id, with_for_update=True)
    if app is None or not hmac.compare_digest(app.webhook_token.encode(), token.encode()):
        raise HTTPException(404, "not found")
    if app.webhook_secret:
        try:
            secret = crypto.decrypt(app.webhook_secret, settings)
        except InvalidToken:
            log.error("app %s: webhook secret doesn't decrypt with the configured key", app.slug)
            # answered rather than raised, so that the delivery's record
            # is committed (an HTTPException rolls the session back)
            record_delivery(app, WebhookOutcome.secret_unreadable)
            return JSONResponse(
                {"detail": "the webhook secret can't be read; ask an admin"}, status_code=503
            )
        if not signature_valid(secret, body, request.headers):
            log.warning("webhook for app %s refused: missing or invalid signature", app.slug)
            record_delivery(app, WebhookOutcome.bad_signature)
            return JSONResponse({"detail": "missing or invalid webhook signature"}, status_code=401)
    payload = parse_payload(body, request.headers.get("content-type", ""))
    commit = pushed_commit(payload)
    if app.state == AppState.deleting or app.pending_action == PendingAction.delete:
        record_delivery(app, WebhookOutcome.app_deleting, commit)
        return {"status": "ignored (app deleting)"}

    build = db.get(Build, app.current_build_id) if app.current_build_id else None
    outcome = ignored(app, request.headers, payload, build.commit_sha if build else None)
    if outcome:
        record_delivery(app, outcome[0], commit)
        # the reason quotes request values: it goes back to the sender (git
        # hosts show it in the webhook's delivery log), not into ours
        log.info("webhook for app %s ignored", app.slug)
        return {"status": f"ignored ({outcome[1]})"}

    # during a build, the reconciler starts the next one when this one ends:
    # the running build cloned the branch before this push
    record_delivery(app, WebhookOutcome.accepted, commit)
    app.pending_action = PendingAction.deploy
    app.deploy_trigger = BuildTrigger.webhook
    log.info("webhook triggered redeploy for app %s", app.slug)
    if app.state == AppState.building:
        return {"status": "deploy scheduled after the current build"}
    return {"status": "deploy scheduled"}
