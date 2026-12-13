"""Authorization: every API operation x every kind of caller, checked
against the authoritative access policy in src/orbital/access.py, through the
real authentication path (personal API tokens -> role resolution).

The test fails if the implementation disagrees with the policy, if the API
serves an operation the policy doesn't declare (declare new endpoints there
first), or if the policy lists an operation that no longer exists.

  identity   groups          role     relation to the seeded app
  ---------  --------------  -------  ------------------------------------
  anonymous  (no token)      -        -
  no_role    nobody          none     -
  admin      admins          admin    sees and manages everything
  owner      data-team       creator  owner group: manages it
  viewer     analysts        viewer   owner group, read-only role
  outsider   other-team      creator  not an owner: must not even see it

tests/test_rbac.py covers finer rules (ownership transfer, publish policy).
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from orbital.access import ALLOWED, API, OUTCOMES, POLICY, Access, Caller
from orbital.config import get_settings

IDENTITY_GROUPS = {
    Caller.NO_ROLE: ["nobody"],
    Caller.ADMIN: ["admins"],
    Caller.OWNER: ["data-team"],
    Caller.VIEWER: ["analysts"],
    Caller.OUTSIDER: ["other-team"],
}
# denied callers first: an allowed caller may change state (delete the app,
# revoke the token) that later callers' expectations don't depend on
CALLERS = [
    Caller.ANONYMOUS,
    Caller.NO_ROLE,
    Caller.OUTSIDER,
    Caller.VIEWER,
    Caller.OWNER,
    Caller.ADMIN,
]
PROTECTED = sorted(op for op, rule in POLICY.items() if rule.access is not Access.PUBLIC)


def _body(method: str, path: str, identity: str, ids: dict[str, str]) -> dict | None:
    if (method, path) == ("POST", f"{API}/apps"):
        return {"slug": f"new-{identity}".replace("_", "-"), "repo_url": "https://github.com/x/y"}
    if (method, path) == ("POST", f"{API}/apps/{{app_id}}/clone"):
        # no credential: the seeded app's would be tested against the network
        return {"slug": f"clone-{identity}".replace("_", "-"), "git_credential_id": None}
    if (method, path) == ("PATCH", f"{API}/apps/{{app_id}}"):
        return {"tags": ["patched"]}
    if (method, path) == ("POST", f"{API}/apps/{{app_id}}/rollback"):
        return {"build_id": ids["build_id"]}
    if (method, path) == ("PUT", f"{API}/apps/{{app_id}}/secrets"):
        return {"secrets_toml": 'KEY = "v"\n'}
    if (method, path) == ("POST", f"{API}/repos/inspect"):
        return {"repo_url": "https://github.com/x/y"}  # (git is stubbed: no network)
    if (method, path) == ("POST", f"{API}/me/tokens"):
        return {"name": f"t-{identity}"}
    if (method, path) == ("POST", f"{API}/git-credentials"):
        # a group credential (default owner groups: the caller's)
        return {
            "name": f"cred-{identity}".replace("_", "-"),
            "kind": "https_token",
            "host": "github.com",
            "token": "ghp_" + "x" * 36,
            "scope": "group",
        }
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
    from orbital import crypto, db, gitutil
    from orbital.k8s import inspect
    from orbital.main import app
    from orbital.models import (
        App,
        AppState,
        Build,
        BuildPhase,
        GitCredential,
        GitCredentialKind,
        GitCredentialScope,
        ScanResult,
        ScanStatus,
        Severity,
        Vulnerability,
    )

    monkeypatch.setattr(
        gitutil,
        "inspect_remote",
        lambda *a, **kw: gitutil.RemoteTree("main", "main", "a" * 40, frozenset({"app.py"})),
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
            build = Build(
                app_id=app_id,
                commit_sha="a" * 40,
                phase=BuildPhase.succeeded,
                image="registry.local/app@sha256:" + "0" * 64,
            )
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
            # a group credential of the app's owner groups, used by the app:
            # deleting it reaches the operation, which refuses (409, in use)
            cred = GitCredential(
                name="team-github",
                kind=GitCredentialKind.https_token,
                scope=GitCredentialScope.group,
                host="github.com",
                secret=crypto.encrypt("ghp_" + "s" * 36, get_settings()),
                owner_groups=["data-team", "analysts"],
                created_by="owner@example.com",
            )
            session.add(cred)
            session.flush()
            row.git_credential_id = cred.id
            ids = {
                "app_id": app_id,
                "build_id": build.id,
                "scan_id": scan.id,
                "token_id": owner_token_id,
                "credential_id": cred.id,
            }

        yield client, tokens, ids
    get_settings.cache_clear()


def _call(client, method, path, identity, tokens, ids):
    headers = (
        {} if identity is Caller.ANONYMOUS else {"Authorization": f"Bearer {tokens[identity]}"}
    )
    return client.request(
        method, path.format(**ids), headers=headers, json=_body(method, path, identity, ids)
    )


def _outcome(status: int) -> object:
    return status if status in (401, 403, 404) or status >= 500 else ALLOWED


def test_policy_declares_exactly_the_served_operations():
    """Every operation must be declared in orbital.access.POLICY - an
    undeclared endpoint is exactly the one that might lack an authorization
    check - and the policy must not list operations that no longer exist."""
    import os

    from cryptography.fernet import Fernet

    os.environ.setdefault("ORBITAL_SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    from orbital.main import app

    served = {(m.upper(), p) for p, ops in app.openapi()["paths"].items() for m in ops}
    served |= {("GET", "/"), ("GET", "/healthz")}  # not in the schema
    assert served - set(POLICY) == set(), "declare these operations in orbital.access.POLICY"
    assert set(POLICY) - served == set(), "these POLICY entries no longer exist"


def test_policy_covers_every_caller_at_every_level():
    for level, outcomes in OUTCOMES.items():
        assert set(outcomes) == set(Caller), level


@pytest.mark.parametrize(("method", "path"), PROTECTED, ids=lambda v: str(v))
def test_authorization(platform, method, path):
    client, tokens, ids = platform
    level = POLICY[(method, path)].access
    expected = OUTCOMES[level]
    mismatches = []
    for identity in CALLERS:
        response = _call(client, method, path, identity, tokens, ids)
        got = _outcome(response.status_code)
        if got != expected[identity]:
            mismatches.append(
                f"{identity}: expected {expected[identity]}, got {response.status_code} "
                f"{response.text[:120]}"
            )
    assert not mismatches, f"{method} {path} ({level.value}):\n" + "\n".join(mismatches)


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
