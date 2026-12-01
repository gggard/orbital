"""orbital.registry_auth: scoped registry credentials and the gateway's check
(issue #334), and how builds, scans and app Deployments get them."""

from __future__ import annotations

import base64
import json
import threading
from http.server import ThreadingHTTPServer
from unittest.mock import MagicMock

import httpx
import pytest

from orbital import registry_auth as ra
from orbital.config import Settings, get_settings

KEY = "k" * 48
ADMIN_PW = "admin-secret"
A, B = "aaaaaaaaaaaa", "bbbbbbbbbbbb"
NOW = 1_800_000_000


def header(user: str, password: str) -> str:
    return "Basic " + ra.basic_auth(user, password)


def build(app_id: str, ttl: int = 600) -> str:
    return header(*ra.build_credential(KEY, app_id, ttl, now=NOW))


PULLER = header(*ra.puller_credential(KEY))
ADMIN = header("admin", ADMIN_PW)


def verdict(method: str, uri: str, auth: str | None) -> int:
    return ra.check(method, uri, auth, KEY, ADMIN_PW, now=NOW)


MANIFEST_A = f"/v2/apps/{A}/manifests/b1"
MANIFEST_B = f"/v2/apps/{B}/manifests/b1"
UPLOAD_A = f"/v2/apps/{A}/blobs/uploads/"
UPLOAD_B = f"/v2/apps/{B}/blobs/uploads/"
BASE = "/v2/streamlit-base/manifests/py3.12"


@pytest.mark.parametrize(
    ("who", "method", "uri", "expected"),
    [
        # a build: its own app's repository, and reading the base images
        (build(A), "GET", MANIFEST_A, 200),
        (build(A), "HEAD", f"/v2/apps/{A}/blobs/sha256:{'0' * 64}", 200),
        (build(A), "POST", UPLOAD_A, 200),
        (build(A), "PATCH", f"{UPLOAD_A}some-uuid", 200),
        (build(A), "PUT", MANIFEST_A, 200),
        (build(A), "GET", BASE, 200),
        (build(A), "GET", "/v2/", 200),
        # ... nothing of another app's, no writing the base images
        (build(A), "GET", MANIFEST_B, 403),
        (build(A), "GET", f"/v2/apps/{B}/tags/list", 403),
        (build(A), "POST", UPLOAD_B, 403),
        (build(A), "PUT", MANIFEST_B, 403),
        (build(A), "PUT", BASE, 403),
        (build(A), "POST", "/v2/streamlit-base/blobs/uploads/", 403),
        (build(A), "DELETE", MANIFEST_A, 403),
        (build(A), "GET", "/v2/_catalog", 403),
        # a cross-repository mount reads its source
        (build(A), "POST", f"{UPLOAD_A}?mount=sha256:{'1' * 64}&from=streamlit-base", 200),
        (build(A), "POST", f"{UPLOAD_A}?mount=sha256:{'1' * 64}&from=apps/{B}", 403),
        # names that aren't a plain repository name
        (build(A), "GET", f"/v2/apps/{A}/../{B}/manifests/b1", 403),
        (build(A), "GET", f"/v2/apps%2F{B}/manifests/b1", 403),
        (build(A), "GET", "/v2/something-else", 403),
        # the nodes' and scans' credential reads, never writes
        (PULLER, "GET", MANIFEST_A, 200),
        (PULLER, "GET", MANIFEST_B, 200),
        (PULLER, "PUT", MANIFEST_A, 403),
        (PULLER, "GET", "/v2/_catalog", 403),
        # the base-image Jobs' admin credential
        (ADMIN, "PUT", BASE, 200),
        (ADMIN, "GET", "/v2/_catalog", 200),
        (ADMIN, "DELETE", MANIFEST_A, 200),
    ],
)
def test_access(who, method, uri, expected):
    assert verdict(method, uri, who) == expected


@pytest.mark.parametrize(
    ("content_type", "expected"),
    [
        ("", 200),
        ("application/octet-stream", 200),
        ("application/x-www-form-urlencoded", 403),
        ("Application/X-WWW-Form-Urlencoded; charset=utf-8", 403),
        ("multipart/form-data; boundary=x", 403),
    ],
)
def test_writes_with_a_form_body_are_refused(content_type, expected):
    """The registry reads `from`/`mount` from a form body too (Go's FormValue),
    where the gateway can't see them: `mount=...&from=apps/B` in the body of
    a POST to A's uploads would otherwise copy B's blobs into A."""
    for method, uri in (("POST", UPLOAD_A), ("PATCH", f"{UPLOAD_A}u"), ("PUT", f"{UPLOAD_A}u")):
        assert ra.check(method, uri, build(A), KEY, ADMIN_PW, NOW, content_type) == expected
    # reads have no body to worry about
    assert ra.check("GET", MANIFEST_A, build(A), KEY, ADMIN_PW, NOW, content_type) == 200


@pytest.mark.parametrize(
    "auth",
    [
        None,
        "Bearer abc",
        "Basic !!!not-base64",
        header(f"build.{A}.{NOW + 600}", "forged"),
        header("puller", "guess"),
        header("admin", "wrong"),
        header(*ra.build_credential(KEY, A, -1, now=NOW)),  # expired
        header(*ra.build_credential("another key", A, 600, now=NOW)),
        header(f"build.not-an-id.{NOW + 600}", ra.sign(KEY, f"build.not-an-id.{NOW + 600}")),
        header("nobody", ra.sign(KEY, "nobody")),
    ],
)
def test_no_valid_credential_is_401(auth):
    assert verdict("GET", MANIFEST_A, auth) == 401


def test_an_empty_admin_password_lets_nobody_in_as_admin():
    assert ra.check("GET", "/v2/_catalog", header("admin", ""), KEY, "", now=NOW) == 401


def test_a_build_credential_is_bound_to_its_app_and_expiry():
    """Changing the app id or the expiry in the user name breaks the signature."""
    user, password = ra.build_credential(KEY, A, 600, now=NOW)
    for tampered in (user.replace(A, B), f"build.{A}.{NOW + 99999}"):
        assert verdict("GET", MANIFEST_B, header(tampered, password)) == 401


def test_the_gateway_server_answers_nginx_auth_requests():
    ra._Handler.key, ra._Handler.admin_password = KEY, ADMIN_PW
    server = ThreadingHTTPServer(("127.0.0.1", 0), ra._Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/authz"
    try:

        def ask(method, uri, auth=None, extra=None):
            headers = {"X-Original-Method": method, "X-Original-URI": uri, **(extra or {})}
            if auth:
                headers["Authorization"] = auth
            return httpx.get(url, headers=headers).status_code

        assert ask("GET", MANIFEST_A, build(A, ttl=10**9)) == 200
        assert ask("GET", MANIFEST_B, build(A, ttl=10**9)) == 403
        assert ask("GET", MANIFEST_A) == 401
        form = {"X-Original-Content-Type": "application/x-www-form-urlencoded"}
        assert ask("POST", UPLOAD_A, build(A, ttl=10**9), form) == 403
    finally:
        server.shutdown()


# -- where the credentials go --------------------------------------------------------


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setenv("ORBITAL_REGISTRY_AUTH_KEY", KEY)
    monkeypatch.setenv("ORBITAL_REGISTRY_PULL_PREFIX", "localhost:30500")
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


def _app(**extra):
    from orbital.models import App, AppState, AppType

    return App(id=A, slug="demo", repo_url="https://x/y", branch="main",
               app_type=AppType.streamlit, python_version="3.12", main_file="app.py",
               state=AppState.running, owner_groups=[], allowed_groups=[], **extra)  # fmt: skip


def _env(container: dict) -> dict:
    return {e["name"]: e["value"] for e in container.get("env", [])}


def test_a_build_gets_its_own_apps_credential(settings):
    from orbital.k8s import builder
    from orbital.models import Build

    job = builder.build_job(_app(), Build(id="b1", app_id=A), settings)
    buildkit = job["spec"]["template"]["spec"]["containers"][0]
    user, _, password = base64.b64decode(_env(buildkit)["REGISTRY_AUTH"]).decode().partition(":")
    assert user.startswith(f"build.{A}.")
    principal = ra.authenticate(header(user, password), KEY, ADMIN_PW)
    assert principal is not None and principal.app_id == A


def test_without_a_key_builds_get_no_credential():
    from orbital.k8s import builder
    from orbital.models import Build

    job = builder.build_job(_app(), Build(id="b1", app_id=A), Settings())
    assert "REGISTRY_AUTH" not in _env(job["spec"]["template"]["spec"]["containers"][0])


def test_scans_pull_with_the_pull_only_credential_by_digest(settings):
    from orbital.k8s import scanner
    from orbital.models import ScanResult

    digest = "sha256:" + "c" * 64
    scan = ScanResult(id="s1", app_id=A, build_id="b1", image=f"localhost:30500/apps/{A}@{digest}")
    trivy = scanner.scan_job(_app(), scan, settings)["spec"]["template"]["spec"]["containers"][0]
    assert _env(trivy)["TRIVY_USERNAME"] == "puller"
    assert ra.authenticate(header("puller", _env(trivy)["TRIVY_PASSWORD"]), KEY, ADMIN_PW)
    assert trivy["command"][-1] == f"{settings.registry_push_url}/apps/{A}@{digest}"


def test_app_pods_pull_with_the_pull_secret(settings):
    from orbital.k8s import resources

    spec = resources.deployment(_app(), "img", settings, "t")["spec"]["template"]["spec"]
    assert spec["imagePullSecrets"] == [{"name": "orbital-registry-pull"}]
    secret = resources.registry_pull_secret(settings)
    config = json.loads(base64.b64decode(secret["data"][".dockerconfigjson"]))
    auth = config["auths"]["localhost:30500"]["auth"]
    assert ra.authenticate("Basic " + auth, KEY, ADMIN_PW) == ra.Principal("puller")
    assert (
        "imagePullSecrets"
        not in resources.deployment(_app(), "img", Settings(registry_auth_key=""), "t")["spec"][
            "template"
        ]["spec"]
    )


def test_the_control_plane_keeps_the_pull_secret(settings, monkeypatch):
    from orbital.k8s import client as k8s_client
    from orbital.k8s.reconciler import Reconciler

    core = MagicMock()
    monkeypatch.setattr(k8s_client, "core", lambda: core)
    monkeypatch.setattr(k8s_client, "ensure_namespace", lambda name: None)
    Reconciler().ensure_setup()
    created = [c.args[1] for c in core.create_namespaced_secret.call_args_list]
    assert [s["metadata"]["name"] for s in created] == ["orbital-registry-pull"]


def test_the_build_script_writes_the_credential_for_buildctl(tmp_path):
    """BUILD_SH turns REGISTRY_AUTH into the Docker config buildctl reads
    (DOCKER_CONFIG), for the registry host of the image it pushes."""
    import subprocess

    from orbital.k8s.scripts import BUILD_SH

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "buildctl-daemonless.sh"
    seen = tmp_path / "seen.json"
    fake.write_text(
        "#!/bin/sh\n"
        f'cat "$DOCKER_CONFIG/config.json" > {seen}\n'
        "while [ $# -gt 0 ]; do\n"
        '  if [ "$1" = --metadata-file ]; then\n'
        '    printf \'{"containerimage.digest": "sha256:%064d"}\' 0 > "$2"\n'
        "  fi\n"
        "  shift\n"
        "done\n"
    )
    fake.chmod(0o755)
    auth = ra.basic_auth(*ra.build_credential(KEY, A, 600))
    result = subprocess.run(
        ["sh", "-c", BUILD_SH.replace("/dev/termination-log", str(tmp_path / "term"))],
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "SRC_DIR": str(tmp_path / "src"),
            "IMAGE": f"registry.svc:5000/apps/{A}:b1",
            "REGISTRY_AUTH": auth,
        },  # fmt: skip
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(seen.read_text()) == {"auths": {"registry.svc:5000": {"auth": auth}}}


# -- edges found by mutation testing ------------------------------------------------


def test_signatures_are_stable():
    """A fixed vector: credentials minted by one release must keep working
    after an upgrade (and padding is stripped, whatever the digest ends with)."""
    assert ra.sign("key", "puller") == "Lu-gg_hMzGfZfuNdhwZL-y01LU9cTFmRVYkotHxxwv4"
    assert "=" not in ra.sign(KEY, f"build.{A}.{NOW}")


def test_a_build_credential_is_valid_until_its_expiry_second():
    user, password = ra.build_credential(KEY, A, 600, now=NOW)
    expiry = NOW + 600
    assert ra.authenticate(header(user, password), KEY, ADMIN_PW, now=expiry) == ra.Principal(
        "build", A
    )
    assert ra.authenticate(header(user, password), KEY, ADMIN_PW, now=expiry + 1) is None


def test_the_admin_password_may_contain_a_colon():
    # Basic auth splits user and password at the first ':'
    assert ra.check("GET", "/v2/_catalog", header("admin", "a:b"), KEY, "a:b", now=NOW) == 200


def test_basic_auth_must_be_strict_base64():
    """Junk around valid base64 isn't silently skipped (validate=True)."""
    token = ra.basic_auth(*ra.build_credential(KEY, A, 600, now=NOW))
    assert verdict("GET", MANIFEST_A, f"Basic {token[:4]}!{token[4:]}") == 401


@pytest.mark.parametrize(
    ("who", "uri", "expected"),
    [
        (build(A), "/v2", 200),  # the version check, without its slash
        (ADMIN, "/v2/_catalog/", 200),  # the catalog, with one
        (build(A), "/v2/_catalog/", 403),
    ],
)
def test_version_check_and_catalog_paths(who, uri, expected):
    assert verdict("GET", uri, who) == expected


def test_the_gateway_answers_admins_through_its_server():
    ra._Handler.key, ra._Handler.admin_password = KEY, ADMIN_PW
    server = ThreadingHTTPServer(("127.0.0.1", 0), ra._Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/authz"
    try:
        headers = {"X-Original-Method": "DELETE", "X-Original-URI": MANIFEST_A,
                   "Authorization": ADMIN}  # fmt: skip
        r = httpx.get(url, headers=headers)
        assert r.status_code == 200 and r.headers["Content-Length"] == "0"
    finally:
        server.shutdown()


def test_main_needs_its_key_and_serves_where_told(monkeypatch):
    started = {}

    class _Server:
        def __init__(self, address, handler):
            started["address"], started["handler"] = address, handler

        def serve_forever(self):
            started["serving"] = True

    monkeypatch.setattr(ra, "ThreadingHTTPServer", _Server)
    monkeypatch.setattr(ra, "start_http_server", lambda port, registry: started.update(
        metrics=(port, registry)))  # fmt: skip
    monkeypatch.setattr("sys.argv", ["registry_auth"])
    monkeypatch.delenv("ORBITAL_REGISTRY_AUTH_KEY", raising=False)
    monkeypatch.setenv("ORBITAL_REGISTRY_ADMIN_PASSWORD", ADMIN_PW)
    with pytest.raises(SystemExit) as refused:
        ra.main()
    assert str(refused.value) == (
        "ORBITAL_REGISTRY_AUTH_KEY and ORBITAL_REGISTRY_ADMIN_PASSWORD are required"
    )
    monkeypatch.setenv("ORBITAL_REGISTRY_AUTH_KEY", KEY)
    monkeypatch.delenv("ORBITAL_REGISTRY_ADMIN_PASSWORD")
    with pytest.raises(SystemExit):
        ra.main()

    monkeypatch.setenv("ORBITAL_REGISTRY_ADMIN_PASSWORD", ADMIN_PW)
    ra.main()  # the defaults: loopback only, no metrics
    assert started == {"address": ("127.0.0.1", 8081), "handler": ra._Handler, "serving": True}
    assert (ra._Handler.key, ra._Handler.admin_password) == (KEY, ADMIN_PW)

    started.clear()
    monkeypatch.setattr("sys.argv", ["registry_auth", "--host", "0.0.0.0", "--port", "9",
                                     "--metrics-port", "9102"])  # fmt: skip
    ra.main()
    assert started["address"] == ("0.0.0.0", 9)
    assert started["metrics"] == (9102, ra.METRICS)


def test_only_the_exact_catalog_path_is_the_catalog():
    assert verdict("GET", "/v2/_catalogX", ADMIN) == 403
