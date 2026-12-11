"""The management API's access policy: who may call which operation.

This module is the authoritative source of truth for API authorization.

- Every operation the API serves is declared in POLICY with the access level
  it requires; OUTCOMES says what each kind of caller gets at each level.
- tests/test_authz_matrix.py calls every operation as every kind of caller
  through real API tokens and fails if the implementation disagrees with this
  policy, if an operation is missing from it, or if it lists an operation
  that no longer exists.
- The permission tables in docs/ADMIN.md are generated from it
  (`make access-doc`); tests/test_access_doc.py fails if they are stale.

So: to add or change an endpoint, declare its access here first, then make
the handler enforce it; the tests and the docs follow from this file.

Enforcement itself stays in the handlers (orbital.api.security: visible_app,
managed_app, require_creator, require_admin).
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class Access(StrEnum):
    PUBLIC = "public"
    AUTHENTICATED = "authenticated"
    CREATOR = "creator"
    VISIBLE = "visible"
    MANAGED = "managed"
    ADMIN = "admin"
    OWN_TOKEN = "own_token"


class Caller(StrEnum):
    """The kinds of caller the policy distinguishes, relative to one app."""

    ANONYMOUS = "anonymous"
    NO_ROLE = "no_role"
    OUTSIDER = "outsider"
    VIEWER = "viewer"
    OWNER = "owner"
    ADMIN = "admin"


CALLER_LABELS = {
    Caller.ANONYMOUS: "Anonymous (no session or token)",
    Caller.NO_ROLE: "Signed in, groups map to no role",
    Caller.OUTSIDER: "Creator, not in the app's `owner_groups`",
    Caller.VIEWER: "Viewer in the app's `owner_groups`",
    Caller.OWNER: "Creator in the app's `owner_groups`",
    Caller.ADMIN: "Admin",
}

ALLOWED = "allowed"

# What each caller gets at each access level: ALLOWED (the request reaches the
# operation, which may still answer 409/422) or the HTTP status of the refusal.
# 404 rather than 403 for apps a caller can't see: their existence doesn't leak.
# fmt: off
OUTCOMES: dict[Access, dict[Caller, str | int]] = {
    Access.AUTHENTICATED: {
        Caller.ANONYMOUS: 401, Caller.NO_ROLE: 403, Caller.OUTSIDER: ALLOWED,
        Caller.VIEWER: ALLOWED, Caller.OWNER: ALLOWED, Caller.ADMIN: ALLOWED,
    },
    Access.CREATOR: {
        Caller.ANONYMOUS: 401, Caller.NO_ROLE: 403, Caller.OUTSIDER: ALLOWED,
        Caller.VIEWER: 403, Caller.OWNER: ALLOWED, Caller.ADMIN: ALLOWED,
    },
    Access.VISIBLE: {
        Caller.ANONYMOUS: 401, Caller.NO_ROLE: 403, Caller.OUTSIDER: 404,
        Caller.VIEWER: ALLOWED, Caller.OWNER: ALLOWED, Caller.ADMIN: ALLOWED,
    },
    Access.MANAGED: {
        Caller.ANONYMOUS: 401, Caller.NO_ROLE: 403, Caller.OUTSIDER: 404,
        Caller.VIEWER: 403, Caller.OWNER: ALLOWED, Caller.ADMIN: ALLOWED,
    },
    Access.ADMIN: {
        Caller.ANONYMOUS: 401, Caller.NO_ROLE: 403, Caller.OUTSIDER: 403,
        Caller.VIEWER: 403, Caller.OWNER: 403, Caller.ADMIN: ALLOWED,
    },
    # personal API tokens belong to the user who created them, admins included
    Access.OWN_TOKEN: {
        Caller.ANONYMOUS: 401, Caller.NO_ROLE: 403, Caller.OUTSIDER: 404,
        Caller.VIEWER: 404, Caller.OWNER: ALLOWED, Caller.ADMIN: 404,
    },
}
# fmt: on

ACCESS_DESCRIPTIONS = {
    Access.PUBLIC: "No console authentication (see each operation's note)",
    Access.AUTHENTICATED: "Any signed-in user with a role",
    Access.CREATOR: "Creators and admins",
    Access.VISIBLE: "Members of the app's `owner_groups` (any role), and admins",
    Access.MANAGED: "Creators in the app's `owner_groups`, and admins",
    Access.ADMIN: "Admins only",
    Access.OWN_TOKEN: "Only the user who created the token",
}


@dataclass(frozen=True)
class Rule:
    access: Access
    note: str = ""


API = "/api/v1"

POLICY: dict[tuple[str, str], Rule] = {
    # -- account -------------------------------------------------------------------
    ("GET", f"{API}/me"): Rule(Access.AUTHENTICATED, "your identity and role"),
    ("GET", f"{API}/groups"): Rule(Access.AUTHENTICATED, "group directory for pickers"),
    ("GET", f"{API}/platform"): Rule(Access.AUTHENTICATED, "what the platform offers apps"),
    ("GET", f"{API}/me/tokens"): Rule(Access.AUTHENTICATED, "lists only your tokens"),
    ("POST", f"{API}/me/tokens"): Rule(Access.AUTHENTICATED, "token gets your current groups"),
    ("DELETE", f"{API}/me/tokens/{{token_id}}"): Rule(Access.OWN_TOKEN),
    # -- apps ----------------------------------------------------------------------
    ("GET", f"{API}/apps"): Rule(Access.AUTHENTICATED, "lists only apps you can see"),
    ("GET", f"{API}/tags"): Rule(Access.AUTHENTICATED, "tags of apps you can see"),
    ("POST", f"{API}/apps"): Rule(
        Access.CREATOR,
        "non-admins must keep one of their groups in `owner_groups`; "
        "a `git_credential_id` must be one you may use",
    ),
    ("GET", f"{API}/apps/{{app_id}}"): Rule(Access.VISIBLE),
    ("POST", f"{API}/apps/{{app_id}}/wake"): Rule(
        Access.VISIBLE, "anyone who can open the app may wake it (SPEC FR-8.3)"
    ),
    ("GET", f"{API}/apps/{{app_id}}/builds"): Rule(Access.VISIBLE),
    ("GET", f"{API}/apps/{{app_id}}/builds/{{build_id}}/logs"): Rule(Access.VISIBLE),
    ("GET", f"{API}/apps/{{app_id}}/logs"): Rule(Access.VISIBLE),
    ("GET", f"{API}/apps/{{app_id}}/metrics"): Rule(Access.VISIBLE),
    ("GET", f"{API}/apps/{{app_id}}/analytics"): Rule(Access.VISIBLE),
    ("GET", f"{API}/apps/{{app_id}}/scans"): Rule(Access.VISIBLE),
    ("GET", f"{API}/apps/{{app_id}}/scans/{{scan_id}}/vulnerabilities"): Rule(Access.VISIBLE),
    ("PATCH", f"{API}/apps/{{app_id}}"): Rule(
        Access.MANAGED,
        "making an app public may be restricted to `publicSharingGroups`; "
        "only admins may transfer ownership away from their groups; "
        "a `git_credential_id` must be one you may use",
    ),
    ("POST", f"{API}/apps/{{app_id}}/clone"): Rule(
        Access.MANAGED,
        "managing the source (its secrets are copied) and the creator role; the clone "
        "follows the rules of `POST /apps`",
    ),
    ("DELETE", f"{API}/apps/{{app_id}}"): Rule(Access.MANAGED),
    ("POST", f"{API}/apps/{{app_id}}/deploy"): Rule(Access.MANAGED),
    ("POST", f"{API}/apps/{{app_id}}/reboot"): Rule(Access.MANAGED),
    ("POST", f"{API}/apps/{{app_id}}/rollback"): Rule(Access.MANAGED),
    ("GET", f"{API}/apps/{{app_id}}/secrets"): Rule(Access.MANAGED, "viewers never see secrets"),
    ("PUT", f"{API}/apps/{{app_id}}/secrets"): Rule(Access.MANAGED),
    ("POST", f"{API}/apps/{{app_id}}/webhook-secret"): Rule(
        Access.MANAGED, "the new secret is shown once, in this response"
    ),
    ("DELETE", f"{API}/apps/{{app_id}}/webhook-secret"): Rule(Access.MANAGED),
    ("POST", f"{API}/apps/{{app_id}}/scan"): Rule(Access.MANAGED),
    # -- git credentials (private repositories) ------------------------------------
    ("GET", f"{API}/git-credentials"): Rule(
        Access.AUTHENTICATED,
        "lists only credentials you can see (platform-wide, your groups', your apps'), "
        "never their secret",
    ),
    ("POST", f"{API}/git-credentials"): Rule(
        Access.CREATOR,
        "group credentials must include one of your groups; platform-wide ones: admins only",
    ),
    ("DELETE", f"{API}/git-credentials/{{credential_id}}"): Rule(
        Access.MANAGED,
        "relative to the credential's `owner_groups` (an app's credential: its app's); "
        "platform-wide ones: admins only; 409 while an app uses it",
    ),
    # -- repositories ----------------------------------------------------------------
    ("POST", f"{API}/repos/inspect"): Rule(
        Access.CREATOR,
        "whoever may create apps; contacts the git host (rate limited per user); "
        "a `git_credential_id` must be one you may give an app, or your app's own",
    ),
    # -- platform administration -------------------------------------------------------
    ("GET", f"{API}/admin/overview"): Rule(Access.ADMIN),
    ("GET", f"{API}/admin/activity"): Rule(Access.ADMIN),
    ("GET", f"{API}/admin/scans"): Rule(Access.ADMIN),
    ("GET", f"{API}/admin/scans/{{scan_id}}/vulnerabilities"): Rule(Access.ADMIN),
    ("GET", f"{API}/admin/logs"): Rule(Access.ADMIN),
    # -- unauthenticated by design -------------------------------------------------------
    ("GET", "/"): Rule(Access.PUBLIC, "console landing page"),
    ("GET", "/healthz"): Rule(Access.PUBLIC, "liveness probe"),
    ("GET", "/metrics"): Rule(Access.PUBLIC, "Prometheus metrics, not proxied by the console"),
    ("GET", "/api/auth/login"): Rule(Access.PUBLIC, "starts the OIDC login"),
    ("GET", "/api/auth/callback"): Rule(Access.PUBLIC, "OIDC redirect target"),
    ("GET", "/api/auth/logout"): Rule(Access.PUBLIC, "ends the session"),
    ("GET", "/authz/{app_id}"): Rule(
        Access.PUBLIC,
        "nginx auth_request for app *viewers*: checks the oauth2-proxy session "
        "against the app's `allowed_groups`",
    ),
    ("GET", "/activity/{app_id}"): Rule(
        Access.PUBLIC, "public apps' activity, mirrored by the ingress; always 200"
    ),
    ("POST", "/activity/{app_id}"): Rule(
        Access.PUBLIC, "public apps' activity, mirrored by the ingress; always 200"
    ),
    ("POST", "/webhooks/apps/{app_id}/{token}"): Rule(
        Access.PUBLIC,
        "git push webhook; authenticated by the secret token in the path, and by the "
        "git host's signature when the app has a webhook secret",
    ),
}

ACCESS_ORDER = [
    Access.AUTHENTICATED, Access.CREATOR, Access.VISIBLE, Access.MANAGED,
    Access.ADMIN, Access.OWN_TOKEN, Access.PUBLIC,
]  # fmt: skip


# -- documentation -------------------------------------------------------------------

DOC_PATH = Path(__file__).resolve().parents[2] / "docs" / "ADMIN.md"
BEGIN = "<!-- BEGIN GENERATED ACCESS POLICY: edit src/orbital/access.py, run `make access-doc` -->"
END = "<!-- END GENERATED ACCESS POLICY -->"


def _cell(outcome: str | int) -> str:
    return {ALLOWED: "✅", 401: "401", 403: "403", 404: "404 (hidden)"}[outcome]


def render_markdown() -> str:
    callers = list(Caller)
    lines = [
        "#### Access levels",
        "",
        "What each kind of caller gets, for an app owned by `owner_groups`. "
        "✅ = the request reaches the operation (which may still refuse it for "
        "business reasons, e.g. 409); otherwise the HTTP status. Apps you can't "
        "see answer 404, so their existence doesn't leak.",
        "",
        "| Level | " + " | ".join(CALLER_LABELS[c] for c in callers) + " |",
        "|---|" + "---|" * len(callers),
    ]
    for level in ACCESS_ORDER:
        if level in (Access.PUBLIC, Access.OWN_TOKEN):  # not relative to an app
            continue
        row = [f"**{level.value}**: {ACCESS_DESCRIPTIONS[level]}"]
        row += [_cell(OUTCOMES[level][c]) for c in callers]
        lines.append("| " + " | ".join(row) + " |")
    lines += [
        "",
        f"**{Access.OWN_TOKEN.value}**: {ACCESS_DESCRIPTIONS[Access.OWN_TOKEN]}; "
        "anyone else, admins included, gets 404. "
        f"**{Access.PUBLIC.value}**: {ACCESS_DESCRIPTIONS[Access.PUBLIC]}.",
        "",
        "#### Operations",
        "",
        "| Operation | Level | Notes |",
        "|---|---|---|",
    ]
    for level in ACCESS_ORDER:
        for (method, path), rule in POLICY.items():
            if rule.access is level:
                lines.append(f"| `{method} {path}` | {level.value} | {rule.note} |")
    return "\n".join(lines) + "\n"


def splice(document: str, generated: str) -> str:
    """Replace the generated block of `document` with `generated`."""
    pattern = re.compile(re.escape(BEGIN) + r".*?" + re.escape(END), re.S)
    if not pattern.search(document):
        raise ValueError(f"markers not found: {BEGIN!r} ... {END!r}")
    return pattern.sub(lambda _: f"{BEGIN}\n\n{generated}\n{END}", document, count=1)


def main(argv: list[str]) -> int:
    """`python -m orbital.access` prints the tables; `--write` updates docs/ADMIN.md."""
    if argv == ["--write"]:
        DOC_PATH.write_text(splice(DOC_PATH.read_text(), render_markdown()))
        return 0
    if argv:
        print("usage: python -m orbital.access [--write]", file=sys.stderr)
        return 2
    sys.stdout.write(render_markdown())
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
