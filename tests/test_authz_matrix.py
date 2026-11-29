"""Authorization matrix: every API operation x every kind of caller, through
the real authentication path (personal API tokens -> role resolution).

The table below classifies each operation by the access it requires. A test
fails if an operation is missing from the table (classify new endpoints when
you add them) or listed but gone. For each operation, every identity must get
the outcome its role implies:

  identity   groups          role     relation to the seeded app
  ---------  --------------  -------  ------------------------------------
  anonymous  (no token)      -        -
  unmapped   nobody          none     -
  admin      admins          admin    sees and manages everything
  owner      data-team       creator  owner group: manages it
  viewer     analysts        viewer   owner group, read-only role
  outsider   other-team      creator  not an owner: must not even see it

Outcomes: "ok" means the caller got past authorization (any status other than
401/403/404 and below 500 - the operation itself may still answer 409/422);
otherwise the exact status. Invisible apps answer 404, never 403, so their
existence doesn't leak.

tests/test_rbac.py covers finer rules (ownership transfer, publish policy);
this file guards against an endpoint that forgets its check entirely.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from orbital.config import get_settings

IDENTITY_GROUPS = {
    "unmapped": ["nobody"],
    "admin": ["admins"],
    "owner": ["data-team"],
    "viewer": ["analysts"],
    "outsider": ["other-team"],
}
# denied identities first: an allowed caller may change state (delete the
# app, revoke the token) that later callers' expectations don't depend on
IDENTITIES = ["anonymous", "unmapped", "outsider", "viewer", "owner", "admin"]

OK = "ok"

# required access -> expected outcome per identity
LEVELS: dict[str, dict[str, object]] = {
    "authenticated": {
        "anonymous": 401,
        "unmapped": 403,
        "outsider": OK,
        "viewer": OK,
        "owner": OK,
        "admin": OK,
    },
    "creator": {
        "anonymous": 401,
        "unmapped": 403,
        "outsider": OK,
        "viewer": 403,
        "owner": OK,
        "admin": OK,
    },
    "visible": {
        "anonymous": 401,
        "unmapped": 403,
        "outsider": 404,
        "viewer": OK,
        "owner": OK,
        "admin": OK,
    },
    "managed": {
        "anonymous": 401,
        "unmapped": 403,
        "outsider": 404,
        "viewer": 403,
        "owner": OK,
        "admin": OK,
    },
    "admin": {
        "anonymous": 401,
        "unmapped": 403,
        "outsider": 403,
        "viewer": 403,
        "owner": 403,
        "admin": OK,
    },
    # personal tokens are scoped to their creator's email, admins included
    "own_token": {
        "anonymous": 401,
        "unmapped": 403,
        "outsider": 404,
        "viewer": 404,
        "owner": OK,
        "admin": 404,
    },
}

# Unauthenticated on purpose; their own tests cover them:
PUBLIC = {
    ("GET", "/"): "console landing page",
    ("GET", "/healthz"): "liveness probe",
    ("GET", "/api/auth/login"): "starts the OIDC login",
    ("GET", "/api/auth/callback"): "OIDC redirect target",
    ("GET", "/api/auth/logout"): "ends the session",
    ("GET", "/authz/{app_id}"): "nginx auth_request for app viewers (oauth2-proxy session)",
    ("GET", "/activity/{app_id}"): "nginx auth_request beacon, always 200",
    ("POST", "/activity/{app_id}"): "nginx auth_request beacon, always 200",
    ("POST", "/webhooks/apps/{app_id}/{token}"): "git push webhook, secret token in the path",
}

API = "/api/v1"
MATRIX: dict[tuple[str, str], str] = {
    ("GET", f"{API}/me"): "authenticated",
    ("GET", f"{API}/groups"): "authenticated",
    ("GET", f"{API}/tags"): "authenticated",
    ("GET", f"{API}/apps"): "authenticated",
    ("GET", f"{API}/me/tokens"): "authenticated",
    ("POST", f"{API}/me/tokens"): "authenticated",
    ("DELETE", f"{API}/me/tokens/{{token_id}}"): "own_token",
    ("POST", f"{API}/apps"): "creator",
    ("GET", f"{API}/apps/{{app_id}}"): "visible",
    ("POST", f"{API}/apps/{{app_id}}/wake"): "visible",  # SPEC FR-8.3: viewers may wake
    ("GET", f"{API}/apps/{{app_id}}/builds"): "visible",
    ("GET", f"{API}/apps/{{app_id}}/builds/{{build_id}}/logs"): "visible",
    ("GET", f"{API}/apps/{{app_id}}/logs"): "visible",
    ("GET", f"{API}/apps/{{app_id}}/metrics"): "visible",
    ("GET", f"{API}/apps/{{app_id}}/analytics"): "visible",
    ("GET", f"{API}/apps/{{app_id}}/scans"): "visible",
    ("GET", f"{API}/apps/{{app_id}}/scans/{{scan_id}}/vulnerabilities"): "visible",
    ("PATCH", f"{API}/apps/{{app_id}}"): "managed",
    ("DELETE", f"{API}/apps/{{app_id}}"): "managed",
    ("POST", f"{API}/apps/{{app_id}}/deploy"): "managed",
    ("POST", f"{API}/apps/{{app_id}}/reboot"): "managed",
    ("GET", f"{API}/apps/{{app_id}}/secrets"): "managed",
    ("PUT", f"{API}/apps/{{app_id}}/secrets"): "managed",
    ("POST", f"{API}/apps/{{app_id}}/scan"): "managed",
    ("GET", f"{API}/admin/overview"): "admin",
    ("GET", f"{API}/admin/activity"): "admin",
    ("GET", f"{API}/admin/scans"): "admin",
    ("GET", f"{API}/admin/scans/{{scan_id}}/vulnerabilities"): "admin",
    ("GET", f"{API}/admin/logs"): "admin",
}


def _body(method: str, path: str, identity: str) -> dict | None:
    if (method, path) == ("POST", f"{API}/apps"):
        return {"slug": f"new-{identity}", "repo_url": "https://github.com/x/y"}
    if (method, path) == ("PATCH", f"{API}/apps/{{app_id}}"):
        return {"tags": ["patched"]}
    if (method, path) == ("PUT", f"{API}/apps/{{app_id}}/secrets"):
        return {"secrets_toml": 'KEY = "v"\n'}
    if (method, path) == ("POST", f"{API}/me/tokens"):
        return {"name": f"t-{identity}"}
    return None


def _insert_token(
    email: str, groups: list[str], *, expired: bool = False, revoked: bool = False
) -> tuple[str, str]:
    """Insert a personal API token row; returns (raw secret, token id)."""
    from orbital import db
    from orbital.models import ApiToken

    raw = f"orbpat_{secrets.token_urlsafe(24)}"
    now = datetime.now(UTC)
    with db.session_scope() as session:
        token = ApiToken(
            email=email,
            name="matrix",
            token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            groups=groups,
            expires_at=now - timedelta(days=1) if expired else now + timedelta(days=1),
            revoked_at=now if revoked else None,
        )
        session.add(token)
        session.flush()
        token_id = token.id
    return raw, token_id


@pytest.fixture
def platform(tmp_path, monkeypatch):
    """Auth-enabled control plane with tokens for every identity, and an app
    owned by data-team + analysts with a build and a scan."""
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/authz.db")
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "true")
    monkeypatch.setenv("ORBITAL_SESSION_SECRET", "x" * 32)
    monkeypatch.setenv("ORBITAL_ADMIN_GROUPS", '["admins"]')
    monkeypatch.setenv("ORBITAL_CREATOR_GROUPS", '["data-team", "other-team"]')
    monkeypatch.setenv("ORBITAL_VIEWER_GROUPS", '["analysts"]')
    get_settings.cache_clear()
    from orbital import db
    from orbital.k8s import inspect
    from orbital.main import app
    from orbital.models import (
        App,
        AppState,
        Build,
        BuildPhase,
        ScanResult,
        ScanStatus,
        Severity,
        Vulnerability,
    )

    monkeypatch.setattr(inspect, "build_log_tail", lambda *a, **kw: "log\n")
    monkeypatch.setattr(inspect, "app_log_tail", lambda *a, **kw: "log\n")
    db.init_engine(f"sqlite:///{tmp_path}/authz.db")

    with TestClient(app) as client:
        tokens = {
            name: _insert_token(f"{name}@example.com", groups)[0]
            for name, groups in IDENTITY_GROUPS.items()
        }
        # a second token of the owner's, revoked by the own_token rows
        _, owner_token_id = _insert_token("owner@example.com", IDENTITY_GROUPS["owner"])

        created = client.post(
            f"{API}/apps",
            headers={"Authorization": f"Bearer {tokens['admin']}"},
            json={
                "slug": "team-app",
                "repo_url": "https://github.com/x/y",
                "owner_groups": ["data-team", "analysts"],
                "tags": ["team-only-tag"],
            },
        )
        assert created.status_code == 201, created.text
        app_id = created.json()["id"]

        with db.session_scope() as session:
            row = session.get(App, app_id)
            build = Build(app_id=app_id, commit_sha="a" * 40, phase=BuildPhase.succeeded)
            session.add(build)
            session.flush()
            row.current_build_id = build.id
            row.current_image = f"registry.local/app:{build.id}"
            row.state = AppState.running
            scan = ScanResult(
                app_id=app_id,
                build_id=build.id,
                image=row.current_image,
                status=ScanStatus.succeeded,
                high_count=1,
            )
            session.add(scan)
            session.flush()
            session.add(
                Vulnerability(
                    scan_result_id=scan.id,
                    vuln_id="CVE-1",
                    pkg_name="p",
                    installed_version="1",
                    severity=Severity.high,
                )
            )
            ids = {
                "app_id": app_id,
                "build_id": build.id,
                "scan_id": scan.id,
                "token_id": owner_token_id,
            }

        yield client, tokens, ids
    get_settings.cache_clear()


def _call(client, method, path, identity, tokens, ids):
    headers = {} if identity == "anonymous" else {"Authorization": f"Bearer {tokens[identity]}"}
    return client.request(
        method, path.format(**ids), headers=headers, json=_body(method, path, identity)
    )


def _outcome(status: int) -> object:
    return status if status in (401, 403, 404) or status >= 500 else OK


def test_every_operation_is_classified():
    """New endpoints must be added to MATRIX (or PUBLIC) - an unclassified
    endpoint is exactly the one that might lack an authorization check."""
    import os

    from cryptography.fernet import Fernet

    os.environ.setdefault("ORBITAL_SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    from orbital.main import app

    served = {(m.upper(), p) for p, ops in app.openapi()["paths"].items() for m in ops}
    served |= {("GET", "/"), ("GET", "/healthz")}
    classified = set(MATRIX) | set(PUBLIC)
    assert served - classified == set(), "classify these operations in MATRIX or PUBLIC"
    assert classified - served == set(), "these classified operations no longer exist"


@pytest.mark.parametrize(("method", "path"), sorted(MATRIX), ids=lambda v: str(v))
def test_authorization(platform, method, path):
    client, tokens, ids = platform
    expected = LEVELS[MATRIX[(method, path)]]
    mismatches = []
    for identity in IDENTITIES:
        response = _call(client, method, path, identity, tokens, ids)
        got = _outcome(response.status_code)
        if got != expected[identity]:
            mismatches.append(
                f"{identity}: expected {expected[identity]}, got {response.status_code} "
                f"{response.text[:120]}"
            )
    assert not mismatches, f"{method} {path} ({MATRIX[(method, path)]}):\n" + "\n".join(mismatches)


# -- token lifecycle and data leaks ---------------------------------------------


@pytest.mark.parametrize("kind", ["revoked", "expired", "garbage"])
def test_unusable_tokens_are_rejected(platform, kind):
    client, _, _ = platform
    if kind == "garbage":
        raw = "orbpat_not-a-real-token"
    else:
        raw, _ = _insert_token("x@example.com", ["admins"], **{kind: True})
    r = client.get(f"{API}/apps", headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 401, r.text


def test_outsider_lists_and_tags_leak_nothing(platform):
    client, tokens, ids = platform
    auth = {"Authorization": f"Bearer {tokens['outsider']}"}
    assert ids["app_id"] not in [a["id"] for a in client.get(f"{API}/apps", headers=auth).json()]
    assert "team-only-tag" not in client.get(f"{API}/tags", headers=auth).json()["tags"]
    # and admins see it
    admin = {"Authorization": f"Bearer {tokens['admin']}"}
    assert ids["app_id"] in [a["id"] for a in client.get(f"{API}/apps", headers=admin).json()]


def test_child_resources_cannot_be_reached_through_another_app(platform):
    """An outsider owning app B must not read app A's build log or scan via
    /apps/B/builds/<A's build> (IDOR through a visible parent)."""
    client, tokens, ids = platform
    auth = {"Authorization": f"Bearer {tokens['outsider']}"}
    other = client.post(
        f"{API}/apps",
        headers=auth,
        json={"slug": "outsider-app", "repo_url": "https://github.com/x/z"},
    )
    assert other.status_code == 201, other.text
    b = other.json()["id"]
    assert (
        client.get(f"{API}/apps/{b}/builds/{ids['build_id']}/logs", headers=auth).status_code == 404
    )
    assert (
        client.get(
            f"{API}/apps/{b}/scans/{ids['scan_id']}/vulnerabilities", headers=auth
        ).status_code
        == 404
    )


def test_secrets_are_never_returned_to_viewers(platform):
    client, tokens, ids = platform
    owner = {"Authorization": f"Bearer {tokens['owner']}"}
    assert (
        client.put(
            f"{API}/apps/{ids['app_id']}/secrets",
            headers=owner,
            json={"secrets_toml": 'PASSWORD = "hunter2"\n'},
        ).status_code
        == 202
    )
    viewer = {"Authorization": f"Bearer {tokens['viewer']}"}
    for path in (f"{API}/apps/{ids['app_id']}", f"{API}/apps/{ids['app_id']}/secrets"):
        r = client.get(path, headers=viewer)
        assert "hunter2" not in r.text, path
