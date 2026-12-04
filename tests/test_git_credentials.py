"""Private repositories (issue #356): git credentials through the API, and
what the reconciler does with them.

API: create (validation, scopes), list (who sees what - never the secret),
attach to an app (who may, which repositories, the access test), detach,
delete (409 while used; an app's own credential goes with its app). The
delete paths run on PostgreSQL too, which enforces the foreign keys.

Reconciler (tests/fake_k8s.py): a build of a private repository gets a
build-scoped Secret, mounted into the clone step, deleted when the build
ends and with the app; the poller and the commit lookup use the credential;
errors and build logs are redacted.

Who may call each endpoint is checked by tests/test_authz_matrix.py; the
credential plumbing (askpass, ssh options, real git) by tests/test_gitcred.py.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from fake_k8s import FakeCluster
from fastapi.testclient import TestClient

from orbital import gitutil
from orbital.api.security import User, get_current_user
from orbital.config import get_settings
from orbital.gitcred import REDACTED

ADMIN = User(email="carol@example.com", groups=["admins"], role="admin")
ALICE = User(email="alice@example.com", groups=["data-team"], role="creator")
ALBERT = User(email="albert@example.com", groups=["data-team"], role="creator")
OTTO = User(email="otto@example.com", groups=["other-team"], role="creator")
VERA = User(email="vera@example.com", groups=["data-team"], role="viewer")

TOKEN = "ghp_" + "S3cr3t" * 6
REPO = "https://github.com/acme/private"
KNOWN_HOSTS = (
    "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
)
API = "/api/v1"


def _key() -> str:
    return (
        ed25519.Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.OpenSSH,
            serialization.NoEncryption(),
        )
        .decode()
    )


class Git:
    """Stands in for `git ls-remote` (gitutil.resolve_branch_head)."""

    def __init__(self):
        self.calls: list[tuple[str, str, object]] = []
        self.timeouts: list[int] = []
        self.error: str | None = None

    def __call__(self, repo_url, branch, timeout=30, auth=None):
        self.calls.append((repo_url, branch, auth))
        self.timeouts.append(timeout)
        if self.error:
            raise gitutil.GitError(self.error)
        return "a" * 40


@pytest.fixture(params=["sqlite", "postgres"])
def backend(request, tmp_path):
    if request.param == "postgres":
        return request.getfixturevalue("postgres_databases")()
    return f"sqlite:///{tmp_path}/test.db"


def _client(url, monkeypatch):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", url)
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "true")
    monkeypatch.setenv("ORBITAL_SESSION_SECRET", "x" * 32)
    monkeypatch.setenv("ORBITAL_ADMIN_GROUPS", '["admins"]')
    monkeypatch.setenv("ORBITAL_CREATOR_GROUPS", '["data-team", "other-team"]')
    monkeypatch.setenv("ORBITAL_VIEWER_GROUPS", '["data-team"]')
    get_settings.cache_clear()
    from orbital import db
    from orbital.main import app

    db.init_engine(url)
    return app


@pytest.fixture
def git(monkeypatch) -> Git:
    fake = Git()
    monkeypatch.setattr(gitutil, "resolve_branch_head", fake)
    return fake


@pytest.fixture
def client(tmp_path, monkeypatch, git):
    app = _client(f"sqlite:///{tmp_path}/test.db", monkeypatch)
    with TestClient(app) as c:
        c.app = app
        yield c
    app.dependency_overrides.clear()
    get_settings.cache_clear()


@pytest.fixture
def any_db_client(backend, monkeypatch, git):
    app = _client(backend, monkeypatch)
    with TestClient(app) as c:
        c.app = app
        yield c
    app.dependency_overrides.clear()
    get_settings.cache_clear()


def as_user(client, user: User):
    client.app.dependency_overrides[get_current_user] = lambda: user


def token_cred(client, name="gh", **extra):
    body = {"name": name, "kind": "https_token", "host": "github.com", "token": TOKEN, **extra}
    return client.post(f"{API}/git-credentials", json=body)


def ssh_cred(client, name="deploy", **extra):
    body = {"name": name, "kind": "ssh_key", "host": "github.com", "private_key": _key(),
            "known_hosts": KNOWN_HOSTS, **extra}  # fmt: skip
    return client.post(f"{API}/git-credentials", json=body)


def create_app(client, slug="private", repo=REPO, **extra):
    return client.post(f"{API}/apps", json={"slug": slug, "repo_url": repo, **extra})


def listed(client) -> dict[str, dict]:
    r = client.get(f"{API}/git-credentials")
    assert r.status_code == 200, r.text
    return {c["name"]: c for c in r.json()}


def stored_secret(name: str) -> str:
    from sqlalchemy import select

    from orbital import db
    from orbital.models import GitCredential

    with db.session_scope() as s:
        return s.scalar(select(GitCredential.secret).where(GitCredential.name == name))


# -- creating -----------------------------------------------------------------------


def test_create_a_token_credential_write_only(client):
    as_user(client, ALICE)
    r = token_cred(client, username="oauth2")
    assert r.status_code == 201, r.text
    body = r.json()
    assert {k: body[k] for k in ("name", "kind", "scope", "host", "username", "created_by")} == {
        "name": "gh", "kind": "https_token", "scope": "app", "host": "github.com",
        "username": "oauth2", "created_by": "alice@example.com",
    }  # fmt: skip
    assert body["apps"] == [] and body["last_used_at"] is None and body["owner_groups"] == []
    assert TOKEN not in r.text and TOKEN not in client.get(f"{API}/git-credentials").text
    # encrypted at rest, with the platform's secrets key (crypto.py)
    from orbital import crypto

    assert TOKEN not in stored_secret("gh")
    assert crypto.decrypt(stored_secret("gh"), get_settings()) == TOKEN


def test_create_a_deploy_key(client):
    as_user(client, ALICE)
    r = ssh_cred(client)
    assert r.status_code == 201, r.text
    assert r.json()["kind"] == "ssh_key" and r.json()["username"] is None
    assert "PRIVATE KEY" not in r.text and "PRIVATE KEY" not in stored_secret("deploy")


@pytest.mark.parametrize(  # fmt: skip
    ("body", "message"),
    [
        ({"kind": "https_token"}, "an https_token credential needs a token"),
        ({"kind": "https_token", "token": "short"}, "token must be 8 to 4096 characters long"),
        (
            {"kind": "https_token", "token": TOKEN + " x"},
            "token must not contain spaces, line breaks or non-ASCII characters",
        ),
        (
            {"kind": "https_token", "token": TOKEN, "username": "a b"},
            "username may only contain letters, digits and . _ @ + - (at most 100)",
        ),
        (
            {"kind": "https_token", "token": TOKEN, "private_key": "k"},
            "private_key is only valid for ssh_key credentials",
        ),
        (
            {"kind": "https_token", "token": TOKEN, "known_hosts": KNOWN_HOSTS},
            "known_hosts is only valid for ssh_key credentials",
        ),
        (
            {"kind": "ssh_key", "known_hosts": KNOWN_HOSTS},
            "an ssh_key credential needs a private_key and known_hosts",
        ),
        (
            {
                "kind": "ssh_key",
                "private_key": "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\n",
                "known_hosts": KNOWN_HOSTS,
            },
            "private_key must be an SSH private key (OpenSSH or PEM format, "
            "-----BEGIN ... PRIVATE KEY-----)",
        ),
        (
            {"kind": "ssh_key", "private_key": "KEY", "known_hosts": "github.com"},
            "known_hosts line is not 'HOSTS KEYTYPE KEY': 'github.com' "
            "(get the lines with: ssh-keyscan HOST)",
        ),
        ({"kind": "ssh_key", "token": TOKEN}, "token is only valid for https_token credentials"),
        (
            {"kind": "https_token", "token": TOKEN, "owner_groups": ["x"]},
            "owner_groups is only valid for group credentials",
        ),
    ],
)
def test_invalid_credentials_are_refused_without_echoing_the_secret(client, body, message):
    as_user(client, ALICE)
    if body.get("private_key") == "KEY":
        body["private_key"] = _key()
    r = client.post(f"{API}/git-credentials", json={"name": "bad", "host": "github.com", **body})
    assert (r.status_code, r.json()["detail"]) == (422, message), r.text
    assert TOKEN not in r.text
    key_lines = (body.get("private_key") or "").splitlines()[1:-1]  # inside the armour
    assert not [line for line in key_lines if line in r.text]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("host", "https://github.com"),
        ("name", "-bad"),
        ("name", "a b"),
        ("kind", "password"),
        # "^...$" with re.match accepted a value ending in "\n" (issue #377)
        ("name", "cred\n"),
        ("username", "u\n"),
    ],
)
def test_invalid_fields(client, field, value):
    as_user(client, ALICE)
    body = {"name": "n", "kind": "https_token", "host": "github.com", "token": TOKEN, field: value}
    r = client.post(f"{API}/git-credentials", json=body)
    assert r.status_code == 422, r.text
    assert client.get(f"{API}/git-credentials").json() == []


def test_names_are_unique(client):
    as_user(client, ALICE)
    assert token_cred(client).status_code == 201
    as_user(client, OTTO)
    r = token_cred(client)
    assert r.status_code == 409 and "already in use" in r.text


def test_scopes(client):
    as_user(client, ALICE)
    r = token_cred(client, "team", scope="group")
    assert r.status_code == 201 and r.json()["owner_groups"] == ["data-team"]  # default
    r = token_cred(client, "shared", scope="group", owner_groups=["data-team", "other-team"])
    assert r.status_code == 201 and r.json()["owner_groups"] == ["data-team", "other-team"]
    r = token_cred(client, "theirs", scope="group", owner_groups=["other-team"])
    assert (r.status_code, r.json()["detail"]) == (
        403, "owner_groups must include at least one of your own groups")  # fmt: skip
    r = token_cred(client, "empty", scope="group", owner_groups=[])
    assert (r.status_code, r.json()["detail"]) == (422, "a group credential needs owner_groups")
    r = token_cred(client, "everyone", scope="platform")
    assert (r.status_code, r.json()["detail"]) == (403, "admin only")
    as_user(client, ADMIN)
    assert token_cred(client, "everyone", scope="platform").status_code == 201
    assert (
        token_cred(client, "theirs", scope="group", owner_groups=["other-team"]).status_code == 201
    )
    as_user(client, VERA)
    assert token_cred(client, "viewer").status_code == 403  # viewers create nothing


# -- who sees what ------------------------------------------------------------------


def test_listing_shows_each_user_what_they_may_see(client):
    as_user(client, ADMIN)
    token_cred(client, "platform", scope="platform")
    token_cred(client, "other", scope="group", owner_groups=["other-team"])
    as_user(client, ALICE)
    token_cred(client, "team", scope="group")
    token_cred(client, "alices")  # an app's credential, not attached yet

    assert set(listed(client)) == {"platform", "team", "alices"}
    as_user(client, ALBERT)  # same team: not alice's unattached one
    assert set(listed(client)) == {"platform", "team"}
    as_user(client, VERA)  # a viewer of the team sees the team's (not its secret)
    assert set(listed(client)) == {"platform", "team"}
    as_user(client, OTTO)
    assert set(listed(client)) == {"platform", "other"}
    as_user(client, ADMIN)
    assert set(listed(client)) == {"platform", "other", "team", "alices"}


def test_an_apps_credential_is_listed_to_those_who_see_the_app(client):
    as_user(client, ALICE)
    cred = token_cred(client, "alices").json()
    app = create_app(client, git_credential_id=cred["id"]).json()
    as_user(client, ALBERT)  # an owner of the app
    assert listed(client)["alices"]["apps"] == ["private"]
    as_user(client, VERA)
    assert listed(client)["alices"]["apps"] == ["private"]
    as_user(client, OTTO)
    assert "alices" not in listed(client)
    # and the app shows which credential it uses, never the secret
    as_user(client, VERA)
    shown = client.get(f"{API}/apps/{app['id']}")
    assert shown.json()["git_credential_id"] == cred["id"]
    assert shown.json()["git_credential_name"] == "alices"
    assert TOKEN not in shown.text


def test_the_apps_column_lists_only_visible_apps(client):
    as_user(client, ADMIN)
    cred = token_cred(client, "platform", scope="platform").json()
    create_app(client, "admins-app", owner_groups=["admins"], git_credential_id=cred["id"])
    as_user(client, ALICE)
    create_app(client, "team-app", git_credential_id=cred["id"])
    assert listed(client)["platform"]["apps"] == ["team-app"]
    as_user(client, ADMIN)
    assert listed(client)["platform"]["apps"] == ["admins-app", "team-app"]


def test_apps_are_listed_by_slug(client):
    as_user(client, ADMIN)
    cred = token_cred(client, "platform", scope="platform").json()
    for slug in ("zeta", "alpha"):
        create_app(client, slug, git_credential_id=cred["id"])
    assert listed(client)["platform"]["apps"] == ["alpha", "zeta"]
    r = client.delete(f"{API}/git-credentials/{cred['id']}")
    assert r.json()["detail"] == (
        "git credential 'platform' is used by 2 app(s): alpha, zeta; "
        "change their repository access first"
    )


# -- attaching ----------------------------------------------------------------------


class _Locks:
    """A session that records which rows were read FOR UPDATE."""

    def __init__(self, session, found=True):
        self._session, self._found, self.asked = session, found, []

    def get(self, model, ident, with_for_update=None):
        self.asked.append(with_for_update)
        return self._session.get(model, ident) if self._found else None

    def __getattr__(self, name):
        return getattr(self._session, name)


def _refusal(call) -> tuple[int, str]:
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as e:
        call()
    return e.value.status_code, e.value.detail


def test_attaching_reads_the_credential_for_update(client):
    """Attaching and deleting take the credential's row lock (FOR UPDATE on
    PostgreSQL): two apps can't both take an unattached app credential, nor
    an app take one being deleted."""
    from orbital import db
    from orbital.api import credentials

    as_user(client, ALICE)
    team = token_cred(client, "team", scope="group").json()
    with db.session_scope() as s:
        session = _Locks(s)
        assert credentials.attachable_credential(session, team["id"], ALICE, REPO).name == "team"
        assert session.asked == [True]
        missing = _Locks(s, found=False)
        assert _refusal(lambda: credentials.delete_credential("nope", missing, ALICE)) == (
            404, "git credential not found")  # fmt: skip
        assert missing.asked == [True]


def test_attach_refusals(client):
    from orbital import db
    from orbital.api import credentials

    as_user(client, ALICE)
    team = token_cred(client, "team", scope="group").json()
    mine = token_cred(client, "mine").json()
    create_app(client, "first", git_credential_id=mine["id"])
    with db.session_scope() as s:
        attach = credentials.attachable_credential
        # viewers can't change apps at all; the credential's rule says no too
        assert _refusal(lambda: attach(s, team["id"], VERA, REPO)) == (
            403, "you can't use git credential 'team' (not one of your groups')")  # fmt: skip
        assert _refusal(lambda: attach(s, mine["id"], ALICE, REPO)) == (
            409, "git credential 'mine' belongs to another app")  # fmt: skip
        assert _refusal(lambda: attach(s, team["id"], OTTO, REPO)) == (
            422, f"unknown git credential {team['id']!r}")  # fmt: skip
        assert _refusal(lambda: attach(s, "nope", ADMIN, REPO)) == (
            422, "unknown git credential 'nope'")  # fmt: skip
        assert _refusal(lambda: attach(s, team["id"], ALICE, "https://gitlab.com/a/b")) == (
            422, "git credential 'team': the credential is for github.com, but the repository "
            "is on gitlab.com: a credential is only sent to its own host")  # fmt: skip


def test_the_access_test_has_its_own_timeout(client, git):
    as_user(client, ALICE)
    cred = token_cred(client).json()
    create_app(client, git_credential_id=cred["id"])
    assert git.timeouts[-1] == 20  # shorter than the poller's: the request waits


def test_an_undecryptable_credential_fails_the_access_test(client, git):
    """After the platform's encryption key changed, say."""
    from cryptography.fernet import Fernet

    from orbital import db
    from orbital.models import GitCredential

    as_user(client, ALICE)
    cred = token_cred(client).json()
    with db.session_scope(write=True) as s:
        s.get(GitCredential, cred["id"]).secret = (
            Fernet(Fernet.generate_key()).encrypt(b"x").decode()
        )
    r = create_app(client, git_credential_id=cred["id"])
    assert (r.status_code, r.json()["detail"]) == (
        422,
        "repository access test with git credential 'gh' failed: git credential 'gh' can't "
        "be decrypted with the platform's encryption key (rotated?): create it again",
    )
    assert git.calls == []


class _Clock(datetime):
    """now(UTC) is MOMENT; now() without a zone is a naive local time five
    hours off, what a missing UTC would store on a server elsewhere."""

    @classmethod
    def now(cls, tz=None):
        return MOMENT if tz is UTC else (MOMENT + timedelta(hours=5)).replace(tzinfo=None)


MOMENT = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def test_the_access_test_records_its_use_in_utc(client, monkeypatch):
    from orbital.api import credentials

    monkeypatch.setattr(credentials, "datetime", _Clock)
    as_user(client, ALICE)
    cred = token_cred(client).json()
    create_app(client, git_credential_id=cred["id"])
    assert listed(client)["gh"]["last_used_at"] == "2026-12-01T12:00:00Z"


def test_create_an_app_with_a_credential_tests_access_first(client, git):
    as_user(client, ALICE)
    cred = token_cred(client).json()
    r = create_app(client, branch="release", git_credential_id=cred["id"])
    assert r.status_code == 201, r.text
    assert r.json()["git_credential_name"] == "gh"
    url, branch, auth = git.calls[-1]
    assert (url, branch) == (REPO, "release")
    assert auth.secret == TOKEN and auth.host == "github.com" and auth.username == "x-access-token"
    assert listed(client)["gh"]["last_used_at"] is not None


def test_a_failed_access_test_creates_nothing(client, git):
    as_user(client, ALICE)
    cred = token_cred(client).json()
    git.error = f"git ls-remote failed: fatal: Authentication failed for {REPO} ({TOKEN})"
    r = create_app(client, git_credential_id=cred["id"])
    assert r.status_code == 422 and "access test with git credential 'gh' failed" in r.text
    assert TOKEN not in r.text  # redacted
    assert client.get(f"{API}/apps").json() == []
    assert listed(client)["gh"]["last_used_at"] is None


@pytest.mark.parametrize(
    ("repo", "message"),
    [
        ("https://gitlab.com/acme/private", "only sent to its own host"),
        ("http://github.com/acme/private", "needs an https:// repository URL"),
        ("git@github.com:acme/private", "needs an https:// repository URL"),
    ],
)
def test_a_token_only_goes_to_its_host_over_https(client, git, repo, message):
    as_user(client, ALICE)
    cred = token_cred(client).json()
    r = create_app(client, repo=repo, git_credential_id=cred["id"])
    assert r.status_code == 422 and message in r.text, r.text
    assert git.calls == []  # never tried


def test_a_deploy_key_needs_an_ssh_url(client, git):
    as_user(client, ALICE)
    cred = ssh_cred(client).json()
    r = create_app(client, git_credential_id=cred["id"])
    assert r.status_code == 422 and "SSH repository URL" in r.text
    r = create_app(client, repo="git@github.com:acme/private.git", git_credential_id=cred["id"])
    assert r.status_code == 201, r.text
    assert git.calls[-1][2].known_hosts == KNOWN_HOSTS + "\n"


def test_creators_only_attach_their_groups_credentials(client):
    as_user(client, ADMIN)
    other = token_cred(client, "other", scope="group", owner_groups=["other-team"]).json()
    platform = token_cred(client, "platform", scope="platform").json()
    as_user(client, ALICE)
    team = token_cred(client, "team", scope="group").json()
    mine = token_cred(client, "mine").json()

    r = create_app(client, "a1", git_credential_id=other["id"])
    assert r.status_code == 422 and "unknown git credential" in r.text  # not even visible
    r = create_app(client, "a2", git_credential_id="doesnotexist")
    assert r.status_code == 422 and "unknown git credential" in r.text
    for slug, cred in (("a3", team), ("a4", platform), ("a5", mine)):
        assert create_app(client, slug, git_credential_id=cred["id"]).status_code == 201

    # another creator of the team may use the team's, not alice's own
    as_user(client, ALBERT)
    assert create_app(client, "b1", git_credential_id=team["id"]).status_code == 201
    r = create_app(client, "b2", git_credential_id=mine["id"])
    assert r.status_code == 409 and "belongs to another app" in r.text


def test_an_unattached_app_credential_is_its_creators(client):
    as_user(client, ALICE)
    mine = token_cred(client, "mine").json()
    as_user(client, ALBERT)
    r = create_app(client, "b1", git_credential_id=mine["id"])
    assert r.status_code == 422 and "unknown git credential" in r.text


def test_viewers_see_a_group_credential_but_cant_attach_it(client):
    """(Viewers can't create or change apps at all; the credential check
    alone also says no.)"""
    from orbital.api.security import can_attach_credential
    from orbital.models import GitCredential, GitCredentialKind, GitCredentialScope

    cred = GitCredential(name="t", kind=GitCredentialKind.https_token, host="github.com",
                         scope=GitCredentialScope.group, owner_groups=["data-team"],
                         created_by="x", secret="")  # fmt: skip
    assert can_attach_credential(ALICE, cred, None)
    assert not can_attach_credential(VERA, cred, None)
    assert not can_attach_credential(OTTO, cred, None)
    assert can_attach_credential(ADMIN, cred, None)


def test_an_apps_credential_is_attached_once():
    from orbital.api.security import can_attach_credential
    from orbital.models import App, GitCredential, GitCredentialKind, GitCredentialScope

    mine = GitCredential(name="m", kind=GitCredentialKind.https_token, host="github.com",
                         scope=GitCredentialScope.app, owner_groups=[],
                         created_by=ALICE.email, secret="")  # fmt: skip
    assert can_attach_credential(ALICE, mine, None)
    assert not can_attach_credential(ALBERT, mine, None)  # its creator's until attached
    bound = App(id="a1", slug="first", owner_groups=["data-team"])
    for user in (ALICE, ALBERT, ADMIN):
        assert not can_attach_credential(user, mine, bound)  # then that app's


def test_update_attaches_replaces_and_detaches(client, git):
    as_user(client, ALICE)
    team = token_cred(client, "team", scope="group").json()
    app = create_app(client).json()
    assert app["git_credential_id"] is None
    patch = lambda body: client.patch(f"{API}/apps/{app['id']}", json=body)  # noqa: E731

    r = patch({"git_credential_id": team["id"]})
    assert r.status_code == 200 and r.json()["git_credential_name"] == "team"
    assert r.json()["pending_action"] == "deploy"  # still the first deploy: no new one
    assert git.calls[-1][:2] == (REPO, "main")

    # an unrelated change leaves it alone, and doesn't test again
    calls = len(git.calls)
    r = patch({"tags": ["x"]})
    assert r.json()["git_credential_id"] == team["id"] and len(git.calls) == calls
    r = patch({"git_credential_id": team["id"]})  # unchanged: no test either
    assert len(git.calls) == calls

    mine = token_cred(client, "mine").json()
    assert patch({"git_credential_id": mine["id"]}).json()["git_credential_name"] == "mine"
    # replacing an app's own credential deletes it; detaching too
    r = patch({"git_credential_id": None})
    assert r.status_code == 200 and r.json()["git_credential_id"] is None
    assert set(listed(client)) == {"team"}  # the group's stays


def test_update_records_the_change_in_the_activity_feed(client):
    as_user(client, ALICE)
    team = token_cred(client, "team", scope="group").json()
    app = create_app(client).json()
    client.patch(f"{API}/apps/{app['id']}", json={"git_credential_id": team["id"]})
    client.patch(f"{API}/apps/{app['id']}", json={"git_credential_id": None})
    as_user(client, ADMIN)
    events = {e["text"]: e for e in client.get(f"{API}/admin/activity").json()}
    for text in ("repository access: team", "repository access: none (public repository)"):
        assert (events[text]["level"], events[text]["actor"]) == ("info", ALICE.email)


def test_update_tests_access_on_the_apps_branch(client, git):
    as_user(client, ALICE)
    cred = token_cred(client, "team", scope="group").json()
    app = create_app(client).json()
    git.error = "git ls-remote failed: fatal: could not read Username"
    r = client.patch(
        f"{API}/apps/{app['id']}", json={"branch": "dev", "git_credential_id": cred["id"]}
    )
    assert r.status_code == 422 and "could not read Username" in r.text
    assert git.calls[-1][1] == "dev"  # the new branch
    assert client.get(f"{API}/apps/{app['id']}").json()["git_credential_id"] is None


def test_an_apps_credential_stays_with_its_app(client):
    as_user(client, ALICE)
    mine = token_cred(client, "mine").json()
    create_app(client, "first", git_credential_id=mine["id"])
    second = create_app(client, "second").json()
    r = client.patch(f"{API}/apps/{second['id']}", json={"git_credential_id": mine["id"]})
    assert r.status_code == 409 and "belongs to another app" in r.text
    as_user(client, ADMIN)  # admins too
    r = client.patch(f"{API}/apps/{second['id']}", json={"git_credential_id": mine["id"]})
    assert r.status_code == 409


# -- deleting -----------------------------------------------------------------------


def test_delete_refuses_while_used_then_deletes(any_db_client):
    client = any_db_client
    as_user(client, ALICE)
    team = token_cred(client, "team", scope="group").json()
    app = create_app(client, git_credential_id=team["id"]).json()
    as_user(client, OTTO)
    assert client.delete(f"{API}/git-credentials/{team['id']}").status_code == 404
    as_user(client, VERA)
    assert client.delete(f"{API}/git-credentials/{team['id']}").status_code == 403
    as_user(client, ALBERT)
    r = client.delete(f"{API}/git-credentials/{team['id']}")
    assert r.status_code == 409 and "used by 1 app(s): private" in r.text
    client.patch(f"{API}/apps/{app['id']}", json={"git_credential_id": None})
    r = client.delete(f"{API}/git-credentials/{team['id']}")
    assert r.status_code == 200 and r.json() == {"status": "deleted"}
    assert listed(client) == {}
    assert client.delete(f"{API}/git-credentials/{team['id']}").status_code == 404


def test_the_409_names_only_apps_the_caller_sees(client):
    as_user(client, ADMIN)
    cred = token_cred(client, "platform", scope="platform").json()
    create_app(client, "hidden", owner_groups=["admins"], git_credential_id=cred["id"])
    r = client.delete(f"{API}/git-credentials/{cred['id']}")
    assert r.status_code == 409 and "hidden" in r.text
    as_user(client, ALICE)
    assert client.delete(f"{API}/git-credentials/{cred['id']}").status_code == 403


def test_platform_credentials_are_deleted_by_admins_only(client):
    as_user(client, ADMIN)
    cred = token_cred(client, "platform", scope="platform").json()
    as_user(client, ALICE)
    assert client.delete(f"{API}/git-credentials/{cred['id']}").status_code == 403
    as_user(client, ADMIN)
    assert client.delete(f"{API}/git-credentials/{cred['id']}").status_code == 200


def test_an_apps_credential_is_managed_with_its_app(client):
    as_user(client, ALICE)
    mine = token_cred(client, "mine").json()
    create_app(client, git_credential_id=mine["id"])
    as_user(client, ALBERT)  # co-owner of the app
    r = client.delete(f"{API}/git-credentials/{mine['id']}")
    assert r.status_code == 409  # allowed, but in use
    as_user(client, VERA)
    assert client.delete(f"{API}/git-credentials/{mine['id']}").status_code == 403


def test_an_unattached_app_credential_is_deleted_by_its_creator(client):
    as_user(client, ALICE)
    mine = token_cred(client, "mine").json()
    as_user(client, ALBERT)
    assert client.delete(f"{API}/git-credentials/{mine['id']}").status_code == 404
    as_user(client, ALICE)
    assert client.delete(f"{API}/git-credentials/{mine['id']}").status_code == 200


# -- the reconciler -----------------------------------------------------------------


@pytest.fixture
def cluster(monkeypatch) -> FakeCluster:
    from orbital.k8s import client as k8s_client
    from orbital.k8s import reconciler

    fake = FakeCluster()
    for name in ("core", "apps_v1", "batch", "networking"):
        monkeypatch.setattr(k8s_client, name, lambda: fake)
    monkeypatch.setattr(reconciler, "build_log_tail", lambda *a, **k: "")
    return fake


@pytest.fixture
def platform(any_db_client, cluster, monkeypatch):
    """The API and a reconciler on one database and a fake cluster; the
    reconciler's `git ls-remote` is recorded too."""
    from orbital.k8s import reconciler

    calls: list = []

    def resolve(repo_url, branch, auth=None):
        calls.append(auth)
        resolve.locations.append((repo_url, branch))
        if getattr(resolve, "error", None):
            raise gitutil.GitError(resolve.error)
        return "a" * 40

    resolve.locations = []
    monkeypatch.setattr(reconciler, "resolve_branch_head", resolve)
    as_user(any_db_client, ALICE)
    return any_db_client, reconciler.Reconciler(), cluster, resolve, calls


def _builds_ns():
    return get_settings().builds_namespace


def test_a_private_build_gets_its_credential_for_the_clone_only(platform):
    client, rec, cluster, resolve, calls = platform
    cred = token_cred(client, "team", scope="group").json()
    app = create_app(client, git_credential_id=cred["id"]).json()
    rec.tick()

    assert calls[-1].secret == TOKEN  # the commit lookup used it
    assert resolve.locations[-1] == (REPO, "main")
    built = client.get(f"{API}/apps/{app['id']}").json()
    assert built["state"] == "building"
    build_id = built["current_build_id"]
    secret = cluster.objects[("secret", _builds_ns(), f"build-{build_id}-git")]
    assert secret["stringData"]["password"] == TOKEN
    assert secret["type"] == "kubernetes.io/basic-auth"
    job = cluster.objects[("job", _builds_ns(), f"build-{build_id}")]
    volumes = job["spec"]["template"]["spec"]["volumes"]
    assert {"name": "git-credential", "secret": {"secretName": f"build-{build_id}-git",
                                                  "defaultMode": 0o444}} in volumes  # fmt: skip
    assert TOKEN not in str(job)

    # while it runs, the credential stays (the clone may not have started)
    rec.tick()
    assert ("secret", _builds_ns(), f"build-{build_id}-git") in cluster.objects

    # the build ends: its credential goes at once, not with the Job's TTL
    cluster.finish_job(_builds_ns(), f"build-{build_id}", ok=True)
    rec.tick()
    assert ("secret", _builds_ns(), f"build-{build_id}-git") not in cluster.objects
    assert ("job", _builds_ns(), f"build-{build_id}") in cluster.objects  # kept for its logs


def test_a_failed_private_build_deletes_its_credential_and_redacts_the_log(platform, monkeypatch):
    from orbital.k8s import reconciler

    client, rec, cluster, _, _ = platform
    cred = token_cred(client).json()
    app = create_app(client, git_credential_id=cred["id"]).json()
    rec.tick()
    build_id = client.get(f"{API}/apps/{app['id']}").json()["current_build_id"]
    monkeypatch.setattr(
        reconciler, "build_log_tail", lambda *a, **k: f"--- fetch ---\nusing {TOKEN}\nfatal"
    )
    cluster.finish_job(_builds_ns(), f"build-{build_id}", ok=False)
    rec.tick()
    assert ("secret", _builds_ns(), f"build-{build_id}-git") not in cluster.objects
    builds = client.get(f"{API}/apps/{app['id']}/builds").json()
    assert TOKEN not in builds[-1]["error"] and REDACTED in builds[-1]["error"]


def test_public_builds_create_no_credential_secret(platform):
    client, rec, cluster, _, calls = platform
    create_app(client)
    rec.tick()
    assert calls == [None]
    assert not [k for k in cluster.objects if k[0] == "secret" and k[1] == _builds_ns()]


def test_a_failed_commit_lookup_is_redacted_in_the_apps_error(platform):
    client, rec, _, resolve, _ = platform
    cred = token_cred(client).json()
    app = create_app(client, git_credential_id=cred["id"]).json()
    resolve.error = f"git ls-remote failed: remote said {TOKEN} is revoked"
    rec.tick()
    shown = client.get(f"{API}/apps/{app['id']}").json()
    assert shown["state"] == "build_failed"
    assert TOKEN not in shown["error"] and REDACTED in shown["error"]


def test_a_credential_that_no_longer_fits_fails_the_build(platform):
    """Defense in depth: the reconciler checks the host again (a row edited
    behind the API's back, say)."""
    from orbital import db
    from orbital.models import GitCredential

    client, rec, cluster, _, calls = platform
    cred = token_cred(client).json()
    app = create_app(client, git_credential_id=cred["id"]).json()
    with db.session_scope(write=True) as s:
        s.get(GitCredential, cred["id"]).host = "gitlab.com"
    rec.tick()
    shown = client.get(f"{API}/apps/{app['id']}").json()
    assert shown["state"] == "build_failed" and "only sent to its own host" in shown["error"]
    assert calls == [] and not cluster.jobs(_builds_ns())


def test_the_poller_uses_the_credential(platform):
    from datetime import UTC, datetime, timedelta

    from orbital import db
    from orbital.models import App, AppState, Build, BuildPhase

    client, rec, _, _, calls = platform
    cred = token_cred(client).json()
    app = create_app(client, git_credential_id=cred["id"], poll_enabled=True).json()
    with db.session_scope(write=True) as s:
        row = s.get(App, app["id"])
        build = Build(app_id=row.id, commit_sha="a" * 40, phase=BuildPhase.succeeded)
        s.add(build)
        s.flush()
        row.current_build_id, row.current_image = build.id, "img"
        row.state, row.pending_action = AppState.sleeping, "none"
        row.last_polled_at = datetime.now(UTC) - timedelta(days=1)
    rec.tick()
    assert calls and calls[-1].secret == TOKEN


def test_the_job_owns_its_credential_secret(monkeypatch):
    """Created before the Job (so the pod needn't wait), then owned by it:
    whatever happens, it goes with the Job."""
    from orbital.gitcred import GitAuth
    from orbital.k8s import reconciler
    from orbital.models import App, AppType, Build, GitCredentialKind

    core, batch = Mock(), Mock()
    batch.create_namespaced_job.return_value = Mock(metadata=Mock(uid="uid-1"))
    monkeypatch.setattr(reconciler.client, "core", lambda: core)
    monkeypatch.setattr(reconciler.client, "batch", lambda: batch)
    get_settings.cache_clear()
    rec = reconciler.Reconciler()
    app = App(id="app1", slug="s", repo_url=REPO, branch="main", app_type=AppType.static,
              output_dir=".", owner_groups=[], allowed_groups=[])  # fmt: skip
    build = Build(id="b1", app_id="app1", commit_sha="a" * 40)
    auth = GitAuth(GitCredentialKind.https_token, "github.com", TOKEN)
    rec._create_build_job(app, build, "base", auth)

    ns = rec.settings.builds_namespace
    assert core.create_namespaced_secret.call_args.args[0] == ns
    core.patch_namespaced_secret.assert_called_once_with(
        "build-b1-git",
        ns,
        {"metadata": {"ownerReferences": [{"apiVersion": "batch/v1", "kind": "Job",
                                           "name": "build-b1", "uid": "uid-1",
                                           "blockOwnerDeletion": False}]}},
    )  # fmt: skip

    # the Job can't be created: its Secret isn't left behind
    batch.create_namespaced_job.side_effect = RuntimeError("API down")
    core.reset_mock()
    with pytest.raises(RuntimeError):
        rec._create_build_job(app, build, "base", auth)
    core.delete_namespaced_secret.assert_called_once_with("build-b1-git", ns)
    get_settings.cache_clear()


def test_deleting_an_app_deletes_its_own_credential_not_shared_ones(platform):
    client, rec, cluster, _, _ = platform
    mine = token_cred(client, "mine").json()
    team = token_cred(client, "team", scope="group").json()
    one = create_app(client, "one", git_credential_id=mine["id"]).json()
    two = create_app(client, "two", git_credential_id=team["id"]).json()
    rec.tick()  # builds start: credential Secrets exist
    assert [k for k in cluster.objects if k[0] == "secret" and k[1] == _builds_ns()]
    for app in (one, two):
        assert client.delete(f"{API}/apps/{app['id']}").status_code == 202
    rec.tick()
    assert client.get(f"{API}/apps").json() == []
    assert set(listed(client)) == {"team"}
    assert not [k for k in cluster.objects if k[0] == "secret" and k[1] == _builds_ns()]


def test_a_timed_out_private_build_deletes_its_credential(platform):
    from datetime import UTC, datetime, timedelta

    from orbital import db
    from orbital.models import Build

    client, rec, cluster, _, _ = platform
    cred = token_cred(client).json()
    app = create_app(client, git_credential_id=cred["id"]).json()
    rec.tick()
    build_id = client.get(f"{API}/apps/{app['id']}").json()["current_build_id"]
    with db.session_scope(write=True) as s:
        s.get(Build, build_id).created_at = datetime.now(UTC) - timedelta(days=1)
    rec.tick()  # the Job never reported anything: the reconciler gives up
    shown = client.get(f"{API}/apps/{app['id']}").json()
    assert shown["state"] == "build_failed" and "build timed out" in shown["error"]
    assert ("secret", _builds_ns(), f"build-{build_id}-git") not in cluster.objects


def test_builds_record_the_credentials_use_in_utc(platform, monkeypatch):
    from orbital import db
    from orbital.k8s import reconciler
    from orbital.models import GitCredential

    client, rec, _, _, _ = platform
    cred = token_cred(client).json()
    create_app(client, git_credential_id=cred["id"])
    with db.session_scope(write=True) as s:
        s.get(GitCredential, cred["id"]).last_used_at = None  # (the access test's)
    monkeypatch.setattr(reconciler, "datetime", _Clock)
    rec.tick()
    assert listed(client)["gh"]["last_used_at"] == "2026-12-01T12:00:00Z"


def test_deleting_an_app_keeps_a_credential_another_app_uses(platform):
    """An app's own credential is that app's alone (attaching takes its row
    lock); should another app use it anyway, deleting the first app leaves
    it to the second."""
    from orbital import db
    from orbital.models import App

    client, rec, _, _, _ = platform
    mine = token_cred(client, "mine").json()
    first = create_app(client, "first", git_credential_id=mine["id"]).json()
    second = create_app(client, "second").json()
    with db.session_scope(write=True) as s:
        s.get(App, second["id"]).git_credential_id = mine["id"]
    client.delete(f"{API}/apps/{first['id']}")
    rec.tick()
    assert listed(client)["mine"]["apps"] == ["second"]


def test_which_build_jobs_mount_a_credential():
    from types import SimpleNamespace as NS

    from orbital.k8s.reconciler import _mounts_git_credential

    def job(*volumes):
        return NS(spec=NS(template=NS(spec=NS(volumes=[NS(name=v) for v in volumes]))))

    assert _mounts_git_credential(job("workspace", "git-credential"))
    assert not _mounts_git_credential(job("workspace", "scripts"))
    assert not _mounts_git_credential(job())
    assert not _mounts_git_credential(NS(spec=NS(template=NS(spec=NS(volumes=None)))))
    assert not _mounts_git_credential(NS(status=None))  # tests' minimal Jobs
