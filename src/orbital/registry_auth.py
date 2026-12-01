"""Who may read and write what in the internal registry (issue #334).

The chart's registry (`registry.internal.enabled`) sits behind a gateway:
nginx in the registry pod sends every request to `check` (run by this
module's server, a sidecar in the same pod) before passing it to the
registry, which listens on localhost only. Clients use HTTP Basic auth:

- a **build** gets `build.<app id>.<expiry>` with a password signed by the
  control plane (HMAC of the user name with `registry_auth_key`): it may
  push and pull `apps/<its app id>` and pull everything outside `apps/` (the
  base images), until it expires. A build runs the app's own code, so that
  code can use the credential - for its own app only;
- **puller** (password signed the same way) may pull everything: the
  nodes' image pull secret and vulnerability scans;
- **admin** (a random password the chart generates) may do anything: the
  chart's base-image Jobs.

Credentials need no state: the gateway checks a signature, so it never
talks to the control plane or its database.

    python -m orbital.registry_auth --port 8081
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import hmac
import os
import re
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from prometheus_client import CollectorRegistry, Counter, start_http_server

PULLER = "puller"
ADMIN = "admin"
BUILD_PREFIX = "build."
APPS = "apps/"

# a registry repository name (distribution's grammar, lowercase components)
_COMPONENT = r"[a-z0-9]+(?:(?:\.|_|__|-+)[a-z0-9]+)*"
_NAME = re.compile(rf"{_COMPONENT}(?:/{_COMPONENT})*")
_REPO_PATH = re.compile(r"^/v2/(?P<name>.+?)/(?P<kind>manifests|blobs|tags|referrers)(?:/|$)")
_APP_ID = re.compile(r"[0-9a-f]{12}")
_PULL_METHODS = {"GET", "HEAD"}
_PUSH_METHODS = {"PUT", "POST", "PATCH"}
# Body types the registry (Go's Request.FormValue) parses as form fields: a
# `from`/`mount` sent in such a body would never reach `check`, which sees
# the URL only (nginx passes it no body). Docker clients never send them.
_FORM_TYPES = {"application/x-www-form-urlencoded", "multipart/form-data"}


def sign(key: str, user: str) -> str:
    """The password for `user`: an HMAC-SHA256 tag of the user name.

    Deliberately not a slow password hash (bcrypt, scrypt, argon2, PBKDF2).
    Those protect low-entropy, user-chosen secrets whose hashes might leak;
    here the only secret is `key`, ~285 random bits that no hash speed makes
    guessable, and nothing is stored. The gateway runs this on every registry
    request (one per layer, manifest and upload step), where a slow hash
    would add 60-370 ms each, seconds per deploy. CodeQL's "weak hashing of
    sensitive data" alert on this line is a false positive (docs/ADMIN.md,
    "Registry access").
    """
    digest = hmac.new(key.encode(), user.encode(), hashlib.sha256).digest()
    # (a 32-byte digest's last base64 character is never X: rstrip("XX=XX") is
    # the same function)
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")  # pragma: no mutate


def build_credential(key: str, app_id: str, ttl_seconds: int, now: float | None = None):
    """(user, password) for a build of `app_id`, valid for `ttl_seconds`."""
    expiry = int((time.time() if now is None else now) + ttl_seconds)
    user = f"{BUILD_PREFIX}{app_id}.{expiry}"
    return user, sign(key, user)


def puller_credential(key: str) -> tuple[str, str]:
    return PULLER, sign(key, PULLER)


def basic_auth(user: str, password: str) -> str:
    """The `auth` value of a Docker config entry / Basic auth token."""
    return base64.b64encode(f"{user}:{password}".encode()).decode()


@dataclass(frozen=True)
class Principal:
    name: str
    app_id: str | None = None  # a build's app

    def may_pull(self, repo: str) -> bool:
        if self.name in (ADMIN, PULLER):
            return True
        return repo == f"{APPS}{self.app_id}" or not repo.startswith(APPS)

    def may_push(self, repo: str) -> bool:
        return self.name == ADMIN or (self.app_id is not None and repo == f"{APPS}{self.app_id}")


def authenticate(
    authorization: str | None, key: str, admin_password: str, now: float | None = None
) -> Principal | None:
    if not authorization or not authorization.startswith("Basic "):
        return None
    try:
        user, _, password = (
            base64.b64decode(authorization[6:].strip(), validate=True).decode().partition(":")
        )
    except (binascii.Error, UnicodeDecodeError):
        return None
    if user == ADMIN:
        ok = bool(admin_password) and hmac.compare_digest(password, admin_password)
        return Principal(ADMIN) if ok else None
    if not key or not hmac.compare_digest(password, sign(key, user)):
        return None
    if user == PULLER:
        return Principal(PULLER)
    if user.startswith(BUILD_PREFIX):
        # (a signed name never holds another '.': partition or rpartition alike)
        app_id, _, expiry = user[len(BUILD_PREFIX) :].partition(".")  # pragma: no mutate
        if not _APP_ID.fullmatch(app_id) or not expiry.isdigit():
            return None
        if int(expiry) < (time.time() if now is None else now):
            return None
        return Principal("build", app_id)
    return None


def check(
    method: str,
    uri: str,
    authorization: str | None,
    key: str,
    admin_password: str,
    now: float | None = None,
    content_type: str = "",  # pragma: no mutate (any non-form default is equivalent)
) -> int:
    """The gateway's verdict on one registry request: 200 (pass it on), 401
    (no valid credential) or 403 (valid, but not allowed this)."""
    return decide(method, uri, authorization, key, admin_password, now, content_type)[0]


def decide(
    method: str,
    uri: str,
    authorization: str | None,
    key: str,
    admin_password: str,
    now: float | None = None,
    content_type: str = "",  # pragma: no mutate (any non-form default is equivalent)
) -> tuple[int, Principal | None]:
    """`check`'s verdict, and who asked (None: no valid credential)."""
    principal = authenticate(authorization, key, admin_password, now)
    if principal is None:
        return 401, None
    return _verdict(principal, method, uri, content_type), principal


def _verdict(principal: Principal, method: str, uri: str, content_type: str) -> int:
    parts = urlsplit(uri)
    path, query = parts.path, parse_qs(parts.query)
    if path in ("/v2", "/v2/"):  # the API version check every client starts with
        return 200
    if path.rstrip("/") == "/v2/_catalog":  # lists every repository
        return 200 if principal.name == ADMIN else 403
    match = _REPO_PATH.match(path)
    if match is None or not _NAME.fullmatch(match["name"]):
        return 403
    repo = match["name"]
    if method in _PULL_METHODS:
        return 200 if principal.may_pull(repo) else 403
    if method == "DELETE":
        return 200 if principal.name == ADMIN else 403
    if method not in _PUSH_METHODS or not principal.may_push(repo):
        return 403
    if content_type.split(";")[0].strip().lower() in _FORM_TYPES:
        return 403  # parameters in the body that this check can't see
    # a cross-repository blob mount reads the source repository
    source = query.get("from", [None])[0]
    if source is not None and not (_NAME.fullmatch(source) and principal.may_pull(source)):
        return 403
    return 200


# the gateway's metrics (docs/ADMIN.md, "Monitoring"), served on --metrics-port
METRICS = CollectorRegistry()
REQUESTS = Counter(
    "orbital_registry_requests_total",
    "Registry requests the gateway checked: verdict allowed, unauthenticated (401) or "
    "forbidden (403), by kind of credential (build, puller, admin; none without a valid "
    "one) and action (pull, push, delete, other).",
    ["verdict", "principal", "action"],
    registry=METRICS,
)
_VERDICTS = {200: "allowed", 401: "unauthenticated", 403: "forbidden"}


def _action(method: str) -> str:
    if method in _PULL_METHODS:
        return "pull"
    if method in _PUSH_METHODS:
        return "push"
    return "delete" if method == "DELETE" else "other"


class _Handler(BaseHTTPRequestHandler):
    key = ""
    admin_password = ""

    def do_GET(self) -> None:  # noqa: N802 - http.server's naming
        # header names are case-insensitive, and nginx sends all of these
        # (nginx.conf in templates/registry.yaml): their defaults never apply
        method = self.headers.get("X-Original-Method", "")  # pragma: no mutate
        status, principal = decide(
            method,
            self.headers.get("X-Original-URI", ""),  # pragma: no mutate
            self.headers.get("Authorization"),  # pragma: no mutate
            self.key,
            self.admin_password,
            content_type=self.headers.get("X-Original-Content-Type", ""),  # pragma: no mutate
        )
        REQUESTS.labels(
            _VERDICTS[status], principal.name if principal else "none", _action(method)
        ).inc()
        self.send_response(status)
        self.send_header("Content-Length", "0")  # pragma: no mutate (nginx reads the status)
        self.end_headers()

    def log_message(self, format: str, *args) -> None:  # noqa: A002 - signature
        pass  # nginx logs every request already


def main() -> None:
    parser = argparse.ArgumentParser(
        description="The internal registry's authorization check"  # pragma: no mutate
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument(
        "--metrics-port",
        type=int,
        default=0,  # pragma: no mutate (None is just as off)
        help="serve Prometheus metrics on all interfaces",  # pragma: no mutate
    )
    args = parser.parse_args()
    # (unset refuses to start below whether the default is "" or None)
    env = os.environ
    _Handler.key = env.get("ORBITAL_REGISTRY_AUTH_KEY", "")  # pragma: no mutate
    _Handler.admin_password = env.get("ORBITAL_REGISTRY_ADMIN_PASSWORD", "")  # pragma: no mutate
    if not _Handler.key or not _Handler.admin_password:
        raise SystemExit(
            "ORBITAL_REGISTRY_AUTH_KEY and ORBITAL_REGISTRY_ADMIN_PASSWORD are required"
        )
    if args.metrics_port:
        start_http_server(args.metrics_port, registry=METRICS)
    # Plain HTTP on purpose: only nginx in the same pod calls it, over the pod's
    # loopback (127.0.0.1 by default); TLS, when on, is nginx's.
    ThreadingHTTPServer((args.host, args.port), _Handler).serve_forever()  # NOSONAR


if __name__ == "__main__":
    main()
