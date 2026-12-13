"""The git push webhook (#365): which deliveries deploy, signatures, and the
webhook secret's API. The payloads are trimmed from what GitHub, GitLab and
Gitea send; the fields the endpoint reads are kept as the hosts send them."""

import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from orbital.api.webhooks import (
    MAX_PAYLOAD_BYTES,
    MAX_QUOTED_LENGTH,
    NULL_SHA,
    ignore_reason,
    parse_payload,
    quoted,
    read_payload,
    signature_valid,
)
from orbital.config import get_settings
from orbital.models import App, AppState, Build, BuildPhase, PendingAction

SHA_A = "a" * 40
SHA_B = "b" * 40


def github_push(ref="refs/heads/main", after=SHA_B):
    return {
        "ref": ref,
        "before": SHA_A,
        "after": after,
        "repository": {"full_name": "x/y"},
        "pusher": {"name": "alice"},
        "commits": [{"id": after, "message": "change"}],
    }


def gitlab_push(ref="refs/heads/main", after=SHA_B):
    return {
        "object_kind": "push",
        "ref": ref,
        "before": SHA_A,
        "after": after,
        "checkout_sha": after,
        "project": {"path_with_namespace": "x/y"},
    }


def gitea_push(ref="refs/heads/main", after=SHA_B):
    return {"ref": ref, "before": SHA_A, "after": after, "repository": {"full_name": "x/y"}}


GITHUB = {"X-GitHub-Event": "push", "X-GitHub-Delivery": "1"}
GITLAB = {"X-Gitlab-Event": "Push Hook"}
# Gitea also sends the GitHub and Gogs event headers
GITEA = {"X-Gitea-Event": "push", "X-GitHub-Event": "push", "X-Gogs-Event": "push"}


def sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


# -- unit ----------------------------------------------------------------------------


def test_signature_valid_github_header():
    body = b'{"ref": "refs/heads/main"}'
    good = {"x-hub-signature-256": "sha256=" + sign("s3cret", body)}
    assert signature_valid("s3cret", body, good)
    assert not signature_valid("other", body, good)
    assert not signature_valid("s3cret", body + b" ", good)
    # the prefix is part of GitHub's format
    assert not signature_valid("s3cret", body, {"x-hub-signature-256": sign("s3cret", body)})
    assert not signature_valid("s3cret", body, {"x-hub-signature-256": "sha1=" + "0" * 40})


@pytest.mark.parametrize("header", ["x-gitea-signature", "x-forgejo-signature", "x-gogs-signature"])
def test_signature_valid_gitea_headers(header):
    body = b"{}"
    assert signature_valid("s3cret", body, {header: sign("s3cret", body)})
    assert signature_valid("s3cret", body, {header: sign("s3cret", body).upper()})
    assert not signature_valid("s3cret", body, {header: sign("nope", body)})


def test_signature_valid_gitlab_token():
    assert signature_valid("s3cret", b"{}", {"x-gitlab-token": "s3cret"})
    assert not signature_valid("s3cret", b"{}", {"x-gitlab-token": "s3cret "})
    assert not signature_valid("s3cret", b"{}", {"x-gitlab-token": ""})


def test_signature_missing_or_garbage():
    assert not signature_valid("s3cret", b"{}", {})
    # non-ASCII is a mismatch, not an error
    assert not signature_valid("s3cret", b"{}", {"x-hub-signature-256": "sha256=é"})
    assert not signature_valid("s3cret", b"{}", {"x-gitlab-token": "é"})


def test_one_valid_signature_is_enough():
    body = b"{}"
    headers = {"x-hub-signature-256": "sha256=" + "0" * 64, "x-gitea-signature": sign("k", body)}
    assert signature_valid("k", body, headers)


def test_parse_payload():
    assert parse_payload(b'{"ref": "x"}', "application/json") == {"ref": "x"}
    assert parse_payload(b"", "") is None
    assert parse_payload(b"not json", "text/plain") is None
    assert parse_payload(b"[1, 2]", "application/json") is None
    assert parse_payload(b"\xff\xfe", "application/json") is None
    # GitHub's form-encoded content type
    form = b"payload=%7B%22ref%22%3A+%22refs%2Fheads%2Fmain%22%7D"
    assert parse_payload(form, "application/x-www-form-urlencoded") == {"ref": "refs/heads/main"}
    assert parse_payload(b"other=1", "application/x-www-form-urlencoded") is None
    assert parse_payload(b"payload=%FF", "application/x-www-form-urlencoded") is None


def test_parse_payload_caps_form_fields():
    payload = "payload=%7B%7D"
    ten = "&".join([payload] + [f"f{i}=1" for i in range(9)]).encode()
    eleven = ten + b"&f9=1"
    assert parse_payload(ten, "application/x-www-form-urlencoded") == {}
    assert parse_payload(eleven, "application/x-www-form-urlencoded") is None


class _FakeRequest:
    def __init__(self, chunks, content_length=None):
        self.headers = {} if content_length is None else {"content-length": str(content_length)}
        self._chunks = chunks
        self.read = False

    async def stream(self):
        self.read = True
        for chunk in self._chunks:
            yield chunk


def _read(request):
    import asyncio

    return asyncio.run(read_payload(request))


def test_read_payload_limit():
    from fastapi import HTTPException

    exact = [b"x" * (MAX_PAYLOAD_BYTES - 1), b"x"]
    assert len(_read(_FakeRequest(exact, MAX_PAYLOAD_BYTES))) == MAX_PAYLOAD_BYTES
    assert len(_read(_FakeRequest(exact))) == MAX_PAYLOAD_BYTES

    with pytest.raises(HTTPException) as e:
        _read(_FakeRequest([*exact, b"x"]))
    assert (e.value.status_code, e.value.detail) == (413, "webhook payload too large")


def test_read_payload_refuses_a_declared_oversize_body_without_reading_it():
    from fastapi import HTTPException

    request = _FakeRequest([b"{}"], MAX_PAYLOAD_BYTES + 1)
    with pytest.raises(HTTPException) as e:
        _read(request)
    assert (e.value.status_code, e.value.detail) == (413, "webhook payload too large")
    assert not request.read
    # a declared size at the limit is read
    assert _read(_FakeRequest([b"{}"], MAX_PAYLOAD_BYTES)) == b"{}"


def _app(state=AppState.running, branch="main"):
    return App(slug="s", repo_url="https://github.com/x/y", branch=branch, state=state)


def test_ignore_reason_push_events():
    app = _app()
    assert ignore_reason(app, GITHUB, github_push(), SHA_A) is None
    assert ignore_reason(app, GITLAB, gitlab_push(), SHA_A) is None
    assert ignore_reason(app, GITEA, gitea_push(), SHA_A) is None
    # a generic sender: no event header, no payload
    assert ignore_reason(app, {}, None, SHA_A) is None
    # a generic JSON body that isn't a push payload
    assert ignore_reason(app, {}, {"hello": "world"}, SHA_A) is None


@pytest.mark.parametrize(
    "headers",
    [
        {"x-github-event": "ping"},
        {"x-github-event": "pull_request"},
        {"x-gitlab-event": "Tag Push Hook"},
        {"x-gitlab-event": "Merge Request Hook"},
        {"x-gitea-event": "create"},
    ],
)
def test_ignore_reason_other_events(headers):
    reason = ignore_reason(_app(), headers, {"zen": "..."}, SHA_A)
    assert reason is not None and reason.endswith(" event")


def test_ignore_reason_other_branches_and_tags():
    app = _app()
    assert "tracks main" in ignore_reason(app, GITHUB, github_push("refs/heads/feature"), SHA_A)
    assert "tracks main" in ignore_reason(app, GITLAB, gitlab_push("refs/tags/v1"), SHA_A)
    # a branch named like the tracked one under another prefix is not it
    assert ignore_reason(app, GITHUB, github_push("refs/tags/main"), SHA_A) is not None
    # generic senders may name the branch without refs/heads/
    assert ignore_reason(app, {}, {"ref": "main"}, SHA_A) is None
    release = _app(branch="release/1.x")
    assert ignore_reason(release, {}, github_push("refs/heads/release/1.x"), SHA_A) is None


def test_quoted():
    assert quoted("refs/heads/feature") == "refs/heads/feature"
    assert quoted("a\nINFO forged line\r\x1b[31m") == "a\\nINFO forged line\\r\\x1b[31m"
    assert quoted("é ü") == "é ü"  # printable non-ASCII is kept
    assert quoted("a\\b'\"") == "a\\b'\""  # printable characters stay as they are
    exact = "x" * MAX_QUOTED_LENGTH
    assert quoted(exact) == exact
    assert quoted(exact + "y") == exact + "..."


def test_ignore_reason_quotes_request_values():
    """Request-supplied values reach the log and the response escaped (log
    injection, CWE-117)."""
    reason = ignore_reason(_app(), GITHUB, github_push("refs/heads/x\nERROR forged"), SHA_A)
    assert "\n" not in reason and "x\\nERROR forged" in reason
    reason = ignore_reason(_app(), {"x-github-event": "ping\r\nERROR forged"}, None, SHA_A)
    assert reason == "ping\\r\\nERROR forged event"
    long_ref = "refs/heads/" + "b" * 500
    assert len(ignore_reason(_app(), GITHUB, github_push(long_ref), SHA_A)) < 200


def test_ignore_reason_branch_deleted():
    assert "deleted" in ignore_reason(_app(), GITHUB, github_push(after=NULL_SHA), SHA_A)


@pytest.mark.parametrize(
    ("state", "ignored"),
    [
        (AppState.running, "already deployed"),
        (AppState.sleeping, "already deployed"),
        (AppState.deploying, "already deployed"),
        (AppState.building, "already being built"),
        # a failed attempt at that commit can be retried by a redelivery
        (AppState.build_failed, None),
        (AppState.deploy_failed, None),
        (AppState.created, None),
    ],
)
def test_ignore_reason_current_commit(state, ignored):
    reason = ignore_reason(_app(state), GITHUB, github_push(after=SHA_A), SHA_A)
    if ignored is None:
        assert reason is None
    else:
        assert reason == f"{SHA_A[:12]} is {ignored}"
    # another commit always deploys
    assert ignore_reason(_app(state), GITHUB, github_push(after=SHA_B), SHA_A) is None
    assert ignore_reason(_app(state), GITHUB, github_push(after=SHA_B), None) is None


# -- through the API ------------------------------------------------------------------


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "false")
    get_settings.cache_clear()
    from orbital import db
    from orbital.main import app

    db.init_engine(f"sqlite:///{tmp_path}/test.db")
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def _create(client, slug="demo"):
    r = client.post(
        "/api/v1/apps", json={"slug": slug, "repo_url": "https://github.com/x/y", "branch": "main"}
    )
    assert r.status_code == 201, r.text
    return r.json()


def _set(app_id, state, commit=None):
    """Put the app in `state`, its current build at `commit`, nothing pending."""
    from orbital import db

    with db.session_scope(write=True) as session:
        app = session.get(App, app_id)
        app.state = state
        app.pending_action = PendingAction.none
        if commit:
            build = Build(app_id=app_id, commit_sha=commit, phase=BuildPhase.succeeded)
            session.add(build)
            session.flush()
            app.current_build_id = build.id


def _pending(app_id):
    from orbital import db

    with db.session_scope() as session:
        return session.get(App, app_id).pending_action


def _post(client, app, payload=None, headers=None, raw=None):
    body = raw if raw is not None else json.dumps(payload).encode() if payload else b""
    return client.post(
        app["webhook_path"],
        content=body,
        headers={"Content-Type": "application/json", **(headers or {})},
    )


@pytest.mark.parametrize(
    ("headers", "make"), [(GITHUB, github_push), (GITLAB, gitlab_push), (GITEA, gitea_push)]
)
def test_push_to_another_branch_does_not_deploy(client, headers, make):
    app = _create(client)
    _set(app["id"], AppState.running, SHA_A)

    r = _post(client, app, make("refs/heads/feature"), headers)
    assert r.status_code == 202
    assert r.json()["status"] == "ignored (push to refs/heads/feature, the app tracks main)"
    assert _pending(app["id"]) == PendingAction.none

    r = _post(client, app, make("refs/heads/main", after=SHA_B), headers)
    assert r.json()["status"] == "deploy scheduled"
    assert _pending(app["id"]) == PendingAction.deploy


def test_push_of_the_running_commit_does_not_deploy(client):
    app = _create(client)
    _set(app["id"], AppState.running, SHA_A)
    r = _post(client, app, github_push(after=SHA_A), GITHUB)
    assert r.json()["status"] == f"ignored ({SHA_A[:12]} is already deployed)"
    assert _pending(app["id"]) == PendingAction.none


def test_ping_does_not_deploy(client):
    app = _create(client)
    _set(app["id"], AppState.running, SHA_A)
    r = _post(client, app, {"zen": "Keep it simple.", "hook_id": 1}, {"X-GitHub-Event": "ping"})
    assert r.json()["status"] == "ignored (ping event)"
    assert _pending(app["id"]) == PendingAction.none


def test_github_form_encoded_payload(client):
    from urllib.parse import urlencode

    app = _create(client)
    _set(app["id"], AppState.running, SHA_A)
    body = urlencode({"payload": json.dumps(github_push("refs/heads/feature"))}).encode()
    r = client.post(
        app["webhook_path"],
        content=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", **GITHUB},
    )
    assert r.json()["status"].startswith("ignored (push to refs/heads/feature")


def test_generic_sender_still_deploys(client):
    app = _create(client)
    _set(app["id"], AppState.running, SHA_A)
    assert client.post(app["webhook_path"]).json()["status"] == "deploy scheduled"
    _set(app["id"], AppState.running)
    r = _post(client, app, raw=b"redeploy please", headers={"Content-Type": "text/plain"})
    assert r.json()["status"] == "deploy scheduled"


def test_push_during_a_build_runs_after_it(client):
    app = _create(client)
    _set(app["id"], AppState.building, SHA_A)
    # the commit being built: nothing to add
    r = _post(client, app, github_push(after=SHA_A), GITHUB)
    assert r.json()["status"] == f"ignored ({SHA_A[:12]} is already being built)"
    assert _pending(app["id"]) == PendingAction.none
    # a newer one: built when this build ends
    r = _post(client, app, github_push(after=SHA_B), GITHUB)
    assert r.json()["status"] == "deploy scheduled after the current build"
    assert _pending(app["id"]) == PendingAction.deploy


def test_wrong_token(client):
    app = _create(client)
    assert client.post(f"/webhooks/apps/{app['id']}/wrong").status_code == 404
    # non-ASCII in the path compared as bytes: a 404, not a 500
    assert client.post(f"/webhooks/apps/{app['id']}/%C3%A9").status_code == 404
    token = app["webhook_path"].rsplit("/", 1)[1]
    assert client.post(f"/webhooks/apps/nope/{token}").status_code == 404


def test_payload_too_large(client):
    app = _create(client)
    r = _post(client, app, raw=b"x" * (MAX_PAYLOAD_BYTES + 1))
    assert r.status_code == 413
    assert _pending(app["id"]) == PendingAction.deploy  # still the creation's, untouched


def test_payload_too_large_without_content_length(client):
    app = _create(client)

    def chunks():
        for _ in range(6):
            yield b"x" * (1024 * 1024)

    r = client.post(app["webhook_path"], content=chunks())
    assert r.status_code == 413


# -- the webhook secret ----------------------------------------------------------------


def test_webhook_secret_lifecycle(client):
    app = _create(client)
    assert app["webhook_secret_set"] is False

    r = client.post(f"/api/v1/apps/{app['id']}/webhook-secret")
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    assert len(secret) >= 40
    assert client.get(f"/api/v1/apps/{app['id']}").json()["webhook_secret_set"] is True
    # encrypted at rest
    from orbital import db

    with db.session_scope() as session:
        stored = session.get(App, app["id"]).webhook_secret
    assert stored and secret not in stored

    # rotating replaces it
    rotated = client.post(f"/api/v1/apps/{app['id']}/webhook-secret").json()["secret"]
    assert rotated != secret

    assert client.delete(f"/api/v1/apps/{app['id']}/webhook-secret").status_code == 202
    assert client.get(f"/api/v1/apps/{app['id']}").json()["webhook_secret_set"] is False
    # removing twice is fine
    assert client.delete(f"/api/v1/apps/{app['id']}/webhook-secret").status_code == 202

    events = [e["text"] for e in client.get("/api/v1/admin/activity").json()]
    assert events.count("webhook secret changed") == 2
    assert events.count("webhook secret removed") == 1


def test_webhook_secret_unknown_app_and_deleting_app(client):
    assert client.post("/api/v1/apps/nope/webhook-secret").status_code == 404
    app = _create(client)
    client.delete(f"/api/v1/apps/{app['id']}")
    assert client.post(f"/api/v1/apps/{app['id']}/webhook-secret").status_code == 409


def test_secret_requires_a_signature(client):
    app = _create(client)
    _set(app["id"], AppState.running, SHA_A)
    secret = client.post(f"/api/v1/apps/{app['id']}/webhook-secret").json()["secret"]
    body = json.dumps(github_push()).encode()

    # unsigned, or signed with something else: refused before anything else
    assert _post(client, app, raw=body, headers=GITHUB).status_code == 401
    bad = {"X-Hub-Signature-256": "sha256=" + sign("guess", body), **GITHUB}
    assert _post(client, app, raw=body, headers=bad).status_code == 401
    assert _pending(app["id"]) == PendingAction.none

    good = {"X-Hub-Signature-256": "sha256=" + sign(secret, body), **GITHUB}
    r = _post(client, app, raw=body, headers=good)
    assert r.status_code == 202 and r.json()["status"] == "deploy scheduled"


def test_secret_with_gitlab_and_gitea(client):
    app = _create(client)
    secret = client.post(f"/api/v1/apps/{app['id']}/webhook-secret").json()["secret"]

    _set(app["id"], AppState.running, SHA_A)
    r = _post(client, app, gitlab_push(), {"X-Gitlab-Token": secret, **GITLAB})
    assert r.json()["status"] == "deploy scheduled"

    _set(app["id"], AppState.running, SHA_A)
    body = json.dumps(gitea_push()).encode()
    r = _post(client, app, raw=body, headers={"X-Gitea-Signature": sign(secret, body), **GITEA})
    assert r.json()["status"] == "deploy scheduled"


def test_removing_the_secret_accepts_unsigned_deliveries_again(client):
    app = _create(client)
    client.post(f"/api/v1/apps/{app['id']}/webhook-secret")
    assert client.post(app["webhook_path"]).status_code == 401
    client.delete(f"/api/v1/apps/{app['id']}/webhook-secret")
    assert client.post(app["webhook_path"]).status_code == 202


def test_secret_that_does_not_decrypt(client, monkeypatch):
    from cryptography.fernet import Fernet

    app = _create(client)
    client.post(f"/api/v1/apps/{app['id']}/webhook-secret")
    monkeypatch.setenv("ORBITAL_SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    assert client.post(app["webhook_path"]).status_code == 503


# -- the last delivery, on the app (issue #399) ----------------------------------------


def _last(client, app):
    return client.get(f"/api/v1/apps/{app['id']}").json()["last_webhook"]


def _trigger(app_id):
    from orbital import db

    with db.session_scope() as session:
        return session.get(App, app_id).deploy_trigger


def test_no_delivery_yet(client):
    app = _create(client)
    assert app["last_webhook"] is None
    assert _last(client, app) is None


@pytest.mark.parametrize(
    ("state", "payload", "headers", "outcome", "commit"),
    [
        (AppState.running, github_push(after=SHA_B), GITHUB, "accepted", SHA_B),
        (AppState.running, gitlab_push(after=SHA_B), GITLAB, "accepted", SHA_B),
        (AppState.building, github_push(after=SHA_B), GITHUB, "accepted", SHA_B),
        (AppState.running, None, {}, "accepted", None),  # a generic sender
        # a payload's "after" that isn't a commit id isn't recorded as one
        (AppState.running, {"after": "x" * 40}, {}, "accepted", None),
        (AppState.running, {"after": SHA_B.upper()}, {}, "accepted", None),
        (AppState.running, {"after": SHA_B + "0"}, {}, "accepted", None),
        (AppState.running, {"after": 40}, {}, "accepted", None),
        (AppState.running, {"zen": "..."}, {"X-GitHub-Event": "ping"}, "ignored_event", None),
        (AppState.running, github_push("refs/heads/dev"), GITHUB, "ignored_branch", SHA_B),
        (AppState.running, github_push("refs/tags/v1"), GITHUB, "ignored_branch", SHA_B),
        (AppState.running, github_push(after=NULL_SHA), GITHUB, "branch_deleted", None),
        (AppState.running, github_push(after=SHA_A), GITHUB, "already_current", SHA_A),
        (AppState.building, github_push(after=SHA_A), GITHUB, "already_current", SHA_A),
    ],
)
def test_each_delivery_is_recorded(client, state, payload, headers, outcome, commit):
    from datetime import UTC, datetime, timedelta

    app = _create(client)
    _set(app["id"], state, SHA_A)
    r = _post(client, app, payload, headers)
    assert r.status_code == 202, r.text
    last = _last(client, app)
    assert (last["outcome"], last["commit"]) == (outcome, commit)
    at = datetime.fromisoformat(last["at"])
    assert datetime.now(UTC) - timedelta(minutes=1) < at <= datetime.now(UTC)
    deploys = outcome == "accepted"
    assert _pending(app["id"]) == (PendingAction.deploy if deploys else PendingAction.none)
    # the creation's trigger is replaced by the webhook's only on a deploy
    assert _trigger(app["id"]) == ("webhook" if deploys else "create")


def test_a_later_delivery_replaces_the_record(client):
    app = _create(client)
    _set(app["id"], AppState.running, SHA_A)
    _post(client, app, github_push(after=SHA_B), GITHUB)
    first = _last(client, app)
    _post(client, app, github_push("refs/heads/dev", after=SHA_A), GITHUB)
    second = _last(client, app)
    assert (second["outcome"], second["commit"]) == ("ignored_branch", SHA_A)
    assert second["at"] >= first["at"]
    _post(client, app)  # a generic sender: no commit kept from before
    assert (_last(client, app)["outcome"], _last(client, app)["commit"]) == ("accepted", None)


def test_a_pinned_app_records_the_delivery_and_stays_put(client):
    app = _create(client)
    _set(app["id"], AppState.running, SHA_A)
    r = client.post(f"/api/v1/apps/{app['id']}/deploy", json={"commit": SHA_A})
    assert r.status_code == 202
    _set(app["id"], AppState.running)
    r = _post(client, app, github_push(after=SHA_B), GITHUB)
    assert r.json()["status"].startswith("ignored (the app is pinned to")
    assert (_last(client, app)["outcome"], _last(client, app)["commit"]) == ("pinned", SHA_B)
    assert _pending(app["id"]) == PendingAction.none
    # still the deploy's trigger, not the webhook's
    assert _trigger(app["id"]) == "manual"


def test_a_deleting_app_records_the_delivery(client):
    app = _create(client)
    _set(app["id"], AppState.running, SHA_A)
    assert client.delete(f"/api/v1/apps/{app['id']}").status_code == 202
    r = _post(client, app, github_push(after=SHA_B), GITHUB)
    assert r.json()["status"] == "ignored (app deleting)"
    last = _last(client, app)
    assert (last["outcome"], last["commit"]) == ("app_deleting", SHA_B)
    assert _pending(app["id"]) == PendingAction.delete


def test_a_refused_signature_is_recorded_and_still_refused(client):
    app = _create(client)
    _set(app["id"], AppState.running, SHA_A)
    secret = client.post(f"/api/v1/apps/{app['id']}/webhook-secret").json()["secret"]
    body = json.dumps(github_push(after=SHA_B)).encode()
    r = _post(client, app, raw=body, headers=GITHUB)
    assert r.status_code == 401
    assert r.json() == {"detail": "missing or invalid webhook signature"}
    # the body isn't trusted: no commit from it
    assert (_last(client, app)["outcome"], _last(client, app)["commit"]) == ("bad_signature", None)
    assert _pending(app["id"]) == PendingAction.none

    good = {"X-Hub-Signature-256": "sha256=" + sign(secret, body), **GITHUB}
    assert _post(client, app, raw=body, headers=good).status_code == 202
    assert (_last(client, app)["outcome"], _last(client, app)["commit"]) == ("accepted", SHA_B)


def test_an_unreadable_secret_is_recorded(client, monkeypatch):
    from cryptography.fernet import Fernet

    app = _create(client)
    _set(app["id"], AppState.running, SHA_A)
    client.post(f"/api/v1/apps/{app['id']}/webhook-secret")
    monkeypatch.setenv("ORBITAL_SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    r = _post(client, app, github_push(after=SHA_B), GITHUB)
    assert r.status_code == 503
    assert r.json() == {"detail": "the webhook secret can't be read; ask an admin"}
    assert (_last(client, app)["outcome"], _last(client, app)["commit"]) == (
        "secret_unreadable",
        None,
    )
    assert _pending(app["id"]) == PendingAction.none


def test_a_wrong_token_records_nothing(client):
    app = _create(client)
    assert client.post(f"/webhooks/apps/{app['id']}/wrong").status_code == 404
    assert _last(client, app) is None


def test_ignored_names_the_outcome():
    from orbital.api.webhooks import ignored

    app = _app()
    assert ignored(app, {"x-github-event": "ping"}, None, SHA_A)[0] == "ignored_event"
    assert ignored(app, GITHUB, github_push("refs/heads/x"), SHA_A)[0] == "ignored_branch"
    assert ignored(app, GITHUB, github_push(after=NULL_SHA), SHA_A)[0] == "branch_deleted"
    assert ignored(app, GITHUB, github_push(after=SHA_A), SHA_A)[0] == "already_current"
    assert ignored(app, GITHUB, github_push(after=SHA_B), SHA_A) is None
    app.pinned_commit = SHA_A
    assert ignored(app, GITHUB, github_push(after=SHA_B), SHA_A)[0] == "pinned"
