"""Unit tests for orbital.api.security: role resolution and session-based auth."""

from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from orbital.api.security import User, get_current_user, resolve_role
from orbital.config import Settings, get_settings

# -- resolve_role ------------------------------------------------------------


def _settings(**overrides) -> Settings:
    base = {
        "admin_groups": ["admins"],
        "creator_groups": ["data-team"],
        "viewer_groups": ["viewers"],
    }
    base.update(overrides)
    return Settings(**base)


def test_resolve_role_admin_takes_priority():
    settings = _settings()
    assert resolve_role(["admins", "data-team"], settings) == "admin"


def test_resolve_role_creator():
    settings = _settings()
    assert resolve_role(["data-team"], settings) == "creator"


def test_resolve_role_viewer():
    settings = _settings()
    assert resolve_role(["viewers"], settings) == "viewer"


def test_resolve_role_none_for_unmapped_groups():
    settings = _settings()
    assert resolve_role(["random-group"], settings) is None


def test_resolve_role_empty_groups_is_none():
    settings = _settings()
    assert resolve_role([], settings) is None


# -- get_current_user (real session path, not dependency-overridden) --------


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "true")
    monkeypatch.setenv("ORBITAL_SESSION_SECRET", "x" * 32)
    monkeypatch.setenv("ORBITAL_ADMIN_GROUPS", '["admins"]')
    monkeypatch.setenv("ORBITAL_CREATOR_GROUPS", '["data-team"]')
    monkeypatch.setenv("ORBITAL_VIEWER_GROUPS", '["viewers"]')
    monkeypatch.setenv("ORBITAL_OIDC_ISSUER_URL", "https://idp.example.com/realms/streamlit")
    get_settings.cache_clear()
    from orbital import db
    from orbital.main import app

    db.init_engine(f"sqlite:///{tmp_path}/test.db")
    # base_url must be https:// so the (Secure-by-default) session cookie
    # round-trips between requests, same as it would behind real TLS.
    with TestClient(app, base_url="https://testserver", follow_redirects=False) as c:
        yield c
    get_settings.cache_clear()


def _login_session(client, email, groups):
    """Drive the real login/callback flow (with the IdP call mocked) to plant a session."""
    r = client.get("/api/auth/login?next=/x")
    state = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
    with (
        patch("orbital.api.auth.httpx.post") as mock_post,
        patch("orbital.api.auth._verify_id_token") as mock_verify,
    ):
        mock_post.return_value = Mock(
            status_code=200,
            json=lambda: {"id_token": "tok"},
            raise_for_status=lambda: None,
        )
        mock_verify.return_value = {"email": email, "groups": groups}
        client.get(f"/api/auth/callback?code=abc123&state={state}")


def test_get_current_user_no_session_401(client):
    assert client.get("/api/v1/me").status_code == 401


def test_get_current_user_unmapped_groups_403(client):
    _login_session(client, "eve@example.com", ["nobody"])
    assert client.get("/api/v1/me").status_code == 403


def test_get_current_user_valid_session_resolves_role(client):
    _login_session(client, "alice@example.com", ["data-team"])
    body = client.get("/api/v1/me").json()
    assert body["email"] == "alice@example.com"
    assert body["role"] == "creator"


def test_get_current_user_disabled_auth_returns_dev_admin():
    settings = Settings(ui_auth_enabled=False)

    class FakeRequest:
        session: dict = {}

    user = get_current_user(FakeRequest(), db=None, settings=settings)  # auth off: no DB use
    assert user == User(email="dev@localhost", groups=[], role="admin")
    assert user.is_admin


# -- what each guard answers (the API's error contract; the CLI prints them) -------
# (found by mutation testing: the tests checked status codes, not messages)


class _Request:
    def __init__(self, session: dict, headers: dict | None = None):
        self.session = {"user": session} if session is not None else {}
        self.headers = headers or {}


def _auth() -> Settings:
    return Settings(ui_auth_enabled=True, session_secret="s" * 32, admin_groups=["admins"],
                    creator_groups=["team"], viewer_groups=["viewers"])  # fmt: skip


def _refusal(call) -> tuple[int, str]:
    with pytest.raises(HTTPException) as caught:
        call()
    return caught.value.status_code, caught.value.detail


def test_session_users_and_their_refusals():
    auth = _auth()
    assert _refusal(lambda: get_current_user(_Request(None), None, auth)) == (401, "not signed in")
    assert _refusal(lambda: get_current_user(_Request({"email": "e@x", "groups": ["nobody"]}),
                                             None, auth)) == (
        403, "your groups grant no access to this console")  # fmt: skip
    # a session without groups (an old cookie) is refused, not a server error
    assert _refusal(lambda: get_current_user(_Request({"email": "e@x"}), None, auth))[0] == 403
    # and one without an email still names no one
    user = get_current_user(_Request({"groups": ["admins"]}), None, auth)
    assert user == User(email="", groups=["admins"], role="admin")


VIEWER = User("v@x", ["team"], "viewer")
CREATOR = User("c@x", ["team"], "creator")
OUTSIDER = User("o@x", ["other"], "creator")


def test_the_guards_say_why():
    from orbital.api import security as sec
    from orbital.models import App

    app = App(slug="a", owner_groups=["team"])
    assert _refusal(lambda: sec.visible_app(OUTSIDER, app)) == (404, "app not found")
    assert _refusal(lambda: sec.managed_app(VIEWER, app)) == (
        403, "read-only access: your role cannot modify this app")  # fmt: skip
    assert _refusal(lambda: sec.require_creator(VIEWER)) == (403, "your role cannot create apps")
    assert _refusal(lambda: sec.require_admin(CREATOR)) == (403, "admin only")
    publish = Settings(public_sharing_groups=["comms", "web"])
    status, detail = _refusal(lambda: sec.require_publish(CREATOR, publish))
    assert (status, detail) == (
        403,
        "making apps public is restricted on this platform (allowed groups: comms, web)",
    )
    # and let through who they should
    assert sec.managed_app(CREATOR, app) is app
    assert (
        sec.require_creator(CREATOR) is None and sec.require_admin(User("a", [], "admin")) is None
    )
