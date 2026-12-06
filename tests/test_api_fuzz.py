"""Fuzz testing of the HTTP API (Schemathesis + Hypothesis).

Schemathesis reads the OpenAPI schema FastAPI publishes and generates
requests for every operation: valid ones, edge cases (empty strings,
huge numbers, unicode, nulls) and schema-violating ones. Two properties
must hold for all of them:

- robustness: the API never answers 5xx, whatever it's sent;
- conformance: successful responses match the published schema, with the
  documented content type, so generated clients (and the CLI) can trust it.

Each operation is fuzzed twice: with random path ids (exercising the 404
paths), and with ids of real seeded rows - an app with a build and a scan,
and a token - so the generator gets past the lookups into the handlers.
Kubernetes and git hosts are stubbed (log helpers return canned text, repository
inspection a canned tree); no cluster or network needed.

Examples per operation: ORBITAL_FUZZ_EXAMPLES (default 25, what `make test`
and CI run; the nightly workflow runs 1000; run e.g. 500 locally for a deeper
search). A failure prints a
`curl` command that reproduces it.
"""

from __future__ import annotations

import os
from typing import Any

import pytest

schemathesis = pytest.importorskip("schemathesis")
from hypothesis import HealthCheck, settings  # noqa: E402
from schemathesis.specs.openapi import checks as oa_checks  # noqa: E402

from orbital.config import get_settings  # noqa: E402

EXAMPLES = int(os.environ.get("ORBITAL_FUZZ_EXAMPLES", "25"))

FUZZ_SETTINGS = settings(
    max_examples=EXAMPLES,
    deadline=None,  # SQLite + TestClient latency varies on CI runners
    suppress_health_check=[
        HealthCheck.too_slow,
        HealthCheck.filter_too_much,
        HealthCheck.function_scoped_fixture,
    ],
)

# Checks deliberately not applied, with why:
EXCLUDED_CHECKS = [
    # FastAPI only documents 200 and 422 per route; the 404/409/400/403
    # every handler can raise aren't in the schema. Robustness (no 5xx) is
    # what matters for those; documenting them all is a separate change.
    oa_checks.status_code_conformance,
    # The schema only expresses types; business rules (platform minimum poll
    # interval, streamlit-only fields, slug uniqueness...) live in the
    # handlers, so schema-valid requests are legitimately rejected with 4xx.
    oa_checks.positive_data_acceptance,
    # Starlette's 405 (e.g. for OPTIONS) lists only the matched route's
    # methods in Allow when several routes share a path (GET /apps and
    # POST /apps): a framework quirk, not something the API controls.
    oa_checks.allow_header_conformance,
]


def _platform(tmp_path, monkeypatch, *, auth: bool):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/fuzz.db")
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "true" if auth else "false")
    if auth:
        monkeypatch.setenv("ORBITAL_SESSION_SECRET", "x" * 32)
        monkeypatch.setenv("ORBITAL_ADMIN_GROUPS", '["admins"]')
        monkeypatch.setenv("ORBITAL_CREATOR_GROUPS", '["data-team", "other-team"]')
    # a configured viewer-auth proxy, so /authz on a private app answers
    # 401/403 instead of its deliberate "not configured" 503
    monkeypatch.setenv("ORBITAL_OAUTH2_PROXY_AUTH_URL", "http://oauth2-proxy.invalid/oauth2/auth")
    get_settings.cache_clear()
    from orbital import db
    from orbital.api import authz
    from orbital.k8s import inspect
    from orbital.main import app

    # the only API code paths that call the cluster
    monkeypatch.setattr(inspect, "build_log_tail", lambda *a, **kw: "--- buildkit ---\nok\n")
    monkeypatch.setattr(inspect, "app_log_tail", lambda *a, **kw: "app log line\n")
    monkeypatch.setattr(inspect, "app_log_stream", lambda *a, **kw: iter([b"app log line\n"]))
    # ...the only one that contacts a git host (POST /repos/inspect)...
    from orbital import gitutil

    monkeypatch.setattr(
        gitutil,
        "inspect_remote",
        lambda *a, **kw: gitutil.RemoteTree("main", "main", "a" * 40, frozenset({"app.py"})),
    )
    # ...and the only one that calls the viewer-auth proxy
    monkeypatch.setattr(authz, "check_session", lambda *a, **kw: (False, "", []))
    db.init_engine(f"sqlite:///{tmp_path}/fuzz.db")
    return app


@pytest.fixture
def fuzz_app(tmp_path, monkeypatch):
    yield _platform(tmp_path, monkeypatch, auth=False)
    get_settings.cache_clear()


@pytest.fixture
def api_schema(fuzz_app):
    return schemathesis.openapi.from_asgi("/openapi.json", fuzz_app)


@pytest.fixture
def seeded(fuzz_app) -> dict[str, str]:
    """Real rows to aim path parameters at: an app with a build and a
    finished scan with a vulnerability, plus a personal API token."""
    return _seed(fuzz_app, headers={})


def _seed(fuzz_app, *, headers: dict[str, str]) -> dict[str, str]:
    from fastapi.testclient import TestClient

    from orbital import db
    from orbital.models import App as AppModel
    from orbital.models import (
        AppState,
        Build,
        BuildPhase,
        ScanResult,
        ScanStatus,
        Severity,
        Vulnerability,
    )

    with TestClient(fuzz_app) as client:
        app = client.post(
            "/api/v1/apps",
            json={"slug": "fuzz-seed", "repo_url": "https://github.com/x/y", "tags": ["seed"]},
            headers=headers,
        ).json()
        token = client.post("/api/v1/me/tokens", json={"name": "fuzz"}, headers=headers).json()

    with db.session_scope() as session:
        row = session.get(AppModel, app["id"])
        build = Build(app_id=row.id, commit_sha="a" * 40, phase=BuildPhase.succeeded)
        session.add(build)
        session.flush()
        row.current_build_id = build.id
        row.current_image = f"registry.local/app:{build.id}"
        row.state = AppState.running
        scan = ScanResult(
            app_id=row.id,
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
                vuln_id="CVE-2026-0001",
                pkg_name="pkg",
                installed_version="1.0",
                fixed_version="1.1",
                severity=Severity.high,
            )
        )
        ids = {
            "app_id": row.id,
            "build_id": build.id,
            "scan_id": scan.id,
            "token_id": token["id"],
            "token": row.webhook_token,
        }
    return ids


schema = schemathesis.pytest.from_fixture("api_schema")


def _call(case: Any) -> None:
    # redirects (login/logout) are the response under test, not the page
    # they point at
    case.call_and_validate(excluded_checks=EXCLUDED_CHECKS, allow_redirects=False)


@schema.parametrize()
@FUZZ_SETTINGS
def test_fuzz_random_ids(case):
    """Every operation, path ids as generated (mostly unknown ids -> 404)."""
    _call(case)


@schema.parametrize()
@FUZZ_SETTINGS
def test_fuzz_seeded_ids(case, seeded):
    """Every operation with path ids pointing at real rows, so the handler
    logic behind the lookups gets fuzzed too."""
    for name in list(case.path_parameters or {}):
        if name in seeded:
            case.path_parameters[name] = seeded[name]
    _call(case)


# -- cross-tenant tier: authentication on, fuzzing as an outsider -------------


def _insert_token(email: str, groups: list[str]) -> str:
    import hashlib
    import secrets
    from datetime import UTC, datetime, timedelta

    from orbital import db
    from orbital.models import ApiToken

    raw = f"orbpat_{secrets.token_urlsafe(24)}"
    with db.session_scope() as session:
        session.add(
            ApiToken(
                email=email,
                name="fuzz",
                token_hash=hashlib.sha256(raw.encode()).hexdigest(),
                groups=groups,
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
    return raw


@pytest.fixture
def fuzz_app_auth(tmp_path, monkeypatch):
    yield _platform(tmp_path, monkeypatch, auth=True)
    get_settings.cache_clear()


@pytest.fixture
def api_schema_auth(fuzz_app_auth):
    return schemathesis.openapi.from_asgi("/openapi.json", fuzz_app_auth)


@pytest.fixture
def tenants(fuzz_app_auth) -> dict[str, Any]:
    """data-team's app (with a build, a scan and the team member's token),
    and a token for an authenticated creator of another team."""
    team = _insert_token("alice@example.com", ["data-team"])
    ids = _seed(fuzz_app_auth, headers={"Authorization": f"Bearer {team}"})
    return {"ids": ids, "outsider": _insert_token("mallory@example.com", ["other-team"])}


def _public_paths() -> set[str]:
    """Operations reached without console auth by design (orbital.access)."""
    from orbital.access import POLICY, Access

    return {path for (_, path), rule in POLICY.items() if rule.access is Access.PUBLIC}


_FOREIGN_IDS: set[str] = set()  # set per test by test_fuzz_cross_tenant


def no_cross_tenant_access(ctx: Any, response: Any, case: Any) -> None:
    """An outsider must never get a 2xx on another team's resources, nor on
    admin endpoints - whatever the parameters, body or method."""
    if not 200 <= response.status_code < 300:
        return
    path = case.operation.path
    if path in _public_paths():
        return
    targets_foreign = bool(_FOREIGN_IDS & {str(v) for v in (case.path_parameters or {}).values()})
    if targets_foreign or path.startswith("/api/v1/admin"):
        raise AssertionError(
            f"outsider got {response.status_code} on {case.method} {case.formatted_path}"
        )


schema_auth = schemathesis.pytest.from_fixture("api_schema_auth")


@schema_auth.parametrize()
@FUZZ_SETTINGS
def test_fuzz_cross_tenant(case, tenants):
    """Authentication on: every operation, as an authenticated creator of
    another team, aimed at data-team's app and its builds, scans and tokens."""
    ids = tenants["ids"]
    for name in list(case.path_parameters or {}):
        if name in ids:
            case.path_parameters[name] = ids[name]
    _FOREIGN_IDS.clear()
    _FOREIGN_IDS.update({ids["app_id"], ids["build_id"], ids["scan_id"], ids["token_id"]})
    case.headers = {**(case.headers or {}), "Authorization": f"Bearer {tenants['outsider']}"}
    case.call_and_validate(
        excluded_checks=EXCLUDED_CHECKS,
        additional_checks=[no_cross_tenant_access],
        allow_redirects=False,
    )
