"""Trusted CA certificates (issue #386, orbital.tls): the setting, the
control plane's HTTPS and git calls, and the build, scan and app pods."""

import datetime
import http.server
import ipaddress
import ssl
import subprocess
import threading
from pathlib import Path

import certifi
import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from orbital import gitutil, tls
from orbital.config import Settings
from orbital.k8s import builder, resources, scanner, scripts
from orbital.models import App, AppType, Build, ScanResult

# -- a private CA and an HTTPS server it signed --------------------------------


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _make_ca(tmp: Path, cn: str = "Orbital Test CA"):
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name(cn))
        .issuer_name(_name(cn))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )  # fmt: skip
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    return key, cert


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    """A CA (ca.crt), and a server certificate it signed for 127.0.0.1."""
    tmp = tmp_path_factory.mktemp("pki")
    ca_key, ca_cert = _make_ca(tmp)
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name("127.0.0.1"))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .add_extension(x509.ExtendedKeyUsage([x509.OID_SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    (tmp / "ca.crt").write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    (tmp / "server.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp / "server.key").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return tmp


@pytest.fixture(scope="module")
def https_url(pki):
    """An HTTPS server with the private CA's certificate: 200 on /ok, 404 elsewhere."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server's naming
            self.send_response(200 if self.path == "/ok" else 404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pki / "server.crt", pki / "server.key")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"https://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _settings(**kw) -> Settings:
    return Settings(secrets_encryption_key=Settings().secrets_encryption_key, **kw)


@pytest.fixture
def ca_settings(pki) -> Settings:
    return _settings(trusted_ca_file=str(pki / "ca.crt"))


# -- the setting ---------------------------------------------------------------


def test_no_trusted_ca_by_default():
    settings = _settings()
    assert settings.trusted_ca == ""
    assert tls.bundle(settings.trusted_ca) == ""
    assert tls.httpx_verify(settings.trusted_ca) is True
    assert tls.ssl_context(settings.trusted_ca) is None
    assert tls.git_env(settings.trusted_ca) == {}


def test_the_file_is_read_and_checked(pki, ca_settings):
    assert ca_settings.trusted_ca == (pki / "ca.crt").read_text().strip() + "\n"


def test_several_certificates_in_one_file(tmp_path, pki):
    _, other = _make_ca(tmp_path, "Another CA")
    both = tmp_path / "both.crt"
    both.write_text(
        (pki / "ca.crt").read_text() + other.public_bytes(serialization.Encoding.PEM).decode()
    )
    assert _settings(trusted_ca_file=str(both)).trusted_ca.count("BEGIN CERTIFICATE") == 2


@pytest.mark.parametrize(
    "content",
    [
        "",
        "not a certificate\n",
        "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n",
    ],
)
def test_a_file_without_valid_certificates_refuses_to_start(tmp_path, content):
    path = tmp_path / "ca.crt"
    path.write_text(content)
    with pytest.raises(ValueError, match="ORBITAL_TRUSTED_CA_FILE"):
        _settings(trusted_ca_file=str(path))


def test_a_missing_file_refuses_to_start(tmp_path):
    with pytest.raises(ValueError, match="ORBITAL_TRUSTED_CA_FILE: cannot read"):
        _settings(trusted_ca_file=str(tmp_path / "nope.crt"))


def test_the_bundle_adds_the_extra_cas_to_the_public_roots(ca_settings):
    bundle = tls.bundle(ca_settings.trusted_ca)
    assert bundle.startswith(Path(certifi.where()).read_text().rstrip("\n"))
    assert bundle.endswith(ca_settings.trusted_ca)
    # every certificate in it parses: tools reading it get no surprise
    assert len(x509.load_pem_x509_certificates(bundle.encode())) > 100


# -- the control plane's HTTPS and git calls ------------------------------------


def test_httpx_trusts_the_private_ca(https_url, ca_settings):
    assert httpx.get(f"{https_url}/ok", verify=tls.httpx_verify(ca_settings.trusted_ca)).is_success


def test_httpx_without_it_fails_verification(https_url):
    with pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
        httpx.get(f"{https_url}/ok", verify=tls.httpx_verify(""))


def test_the_ssl_context_still_trusts_the_public_roots(ca_settings):
    context = tls.ssl_context(ca_settings.trusted_ca)
    assert context is not None
    subjects = [dict(x[0] for x in c["subject"]) for c in context.get_ca_certs()]
    assert {"commonName": "Orbital Test CA"} in subjects
    assert len(subjects) > 100


def test_git_trusts_the_private_ca(https_url, ca_settings):
    """git reaches the server (it answers 404: no repository there) instead
    of failing on its certificate."""
    with pytest.raises(gitutil.GitError) as e:
        gitutil.resolve_branch_head(
            f"{https_url}/repo.git", "main", timeout=20, trusted_ca=ca_settings.trusted_ca
        )
    assert "certificate" not in str(e.value).lower()
    assert "404" in str(e.value) or "not found" in str(e.value).lower()


def test_git_without_it_fails_verification(https_url):
    with pytest.raises(gitutil.GitError, match="(?i)certificate"):
        gitutil.resolve_branch_head(f"{https_url}/repo.git", "main", timeout=20)


def test_git_gets_the_bundle_as_its_ca_file(ca_settings):
    (path,) = tls.git_env(ca_settings.trusted_ca).values()
    assert Path(path).read_text() == tls.bundle(ca_settings.trusted_ca)


def test_the_poller_passes_the_ca_to_git(monkeypatch, ca_settings):
    from orbital.k8s import reconciler

    seen = []
    monkeypatch.setattr(
        reconciler, "resolve_branch_head", lambda *a, **kw: seen.append(kw) or "sha"
    )
    r = reconciler.Reconciler.__new__(reconciler.Reconciler)
    r.settings = ca_settings
    app = App(repo_url="https://git.example/x", branch="main")
    r._resolve_head(app, None)
    assert seen == [{"trusted_ca": ca_settings.trusted_ca}]


# -- build pods ----------------------------------------------------------------


def _app(app_type=AppType.streamlit) -> App:
    fields = {"main_file": "app.py", "python_version": "3.12"}
    if app_type == AppType.static:
        fields = {"output_dir": "dist"}
    return App(
        id="abc123def456", slug="demo", repo_url="https://git.example/x", branch="main",
        app_type=app_type, owner_groups=[], allowed_groups=[], **fields,
    )  # fmt: skip


def _containers(job: dict) -> dict[str, dict]:
    spec = job["spec"]["template"]["spec"]
    return {c["name"]: c for c in spec["initContainers"] + spec["containers"]}


def _env(container: dict) -> dict[str, str]:
    return {e["name"]: e["value"] for e in container["env"]}


def test_builds_without_a_trusted_ca_are_unchanged():
    settings = _settings()
    assert builder.TRUSTED_CA_KEY not in builder.build_support_configmap(settings)["data"]
    job = builder.build_job(_app(), Build(id="b1", app_id="a"), settings)
    for container in _containers(job).values():
        assert not {"GIT_SSL_CAINFO", "TRUSTED_CA", "SSL_CERT_FILE", "TRUSTED_CA_FILE"} & set(
            _env(container)
        )


def test_builds_get_the_bundle(ca_settings):
    data = builder.build_support_configmap(ca_settings)["data"]
    assert data[builder.TRUSTED_CA_KEY] == tls.bundle(ca_settings.trusted_ca)
    job = builder.build_job(_app(), Build(id="b1", app_id="a"), ca_settings)
    containers = _containers(job)
    # every build container mounts the support ConfigMap at /scripts
    for container in containers.values():
        assert {"name": "scripts", "mountPath": "/scripts"} in container["volumeMounts"]
    assert _env(containers["fetch"])["GIT_SSL_CAINFO"] == builder.TRUSTED_CA_PATH
    assert _env(containers["detect"])["TRUSTED_CA"] == "true"
    buildkit = _env(containers["buildkit"])
    assert buildkit["SSL_CERT_FILE"] == buildkit["TRUSTED_CA_FILE"] == builder.TRUSTED_CA_PATH
    assert f"/scripts/{builder.TRUSTED_CA_KEY}" == builder.TRUSTED_CA_PATH


def _detect(src: Path, trusted: bool, **env: str) -> str:
    script = src.parent / "detect.sh"
    script.write_text(scripts.DETECT_SH)
    result = subprocess.run(
        ["sh", str(script)],
        env={
            "PATH": "/usr/bin:/bin", "SRC_DIR": str(src), "MAIN_FILE": "app.py",
            "BASE_IMAGE": "registry.test/base:py3.12", "OUTPUT_DIR": "dist",
            **({"TRUSTED_CA": "true"} if trusted else {}), **env,
        },
        capture_output=True, text=True,
    )  # fmt: skip
    assert result.returncode == 0, result.stdout + result.stderr
    return (src / "Dockerfile.orbital").read_text()


MOUNT = "--mount=type=secret,id=orbital-ca,target=/run/orbital-ca.crt,mode=0444"


@pytest.mark.parametrize("dep_file", ["requirements.txt", "pyproject.toml", "uv.lock"])
def test_dependency_installs_mount_the_bundle_as_a_secret(tmp_path, dep_file):
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("")
    (src / dep_file).write_text("")
    if dep_file == "uv.lock":
        (src / "pyproject.toml").write_text("")
    plain = _detect(src, trusted=False)
    trusted = _detect(src, trusted=True)
    assert "orbital-ca" not in plain
    (install,) = [line for line in trusted.splitlines() if "uv " in line]
    assert install.startswith(
        f"RUN {MOUNT} export SSL_CERT_FILE=/run/orbital-ca.crt "
        "NODE_EXTRA_CA_CERTS=/run/orbital-ca.crt && "
    )
    # only the RUN steps change: nothing copies the bundle into the image
    assert [x for x in trusted.splitlines() if "orbital-ca" not in x] == [
        x for x in plain.splitlines() if "uv " not in x
    ]


def test_system_packages_trust_the_bundle(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("")
    (src / "packages.txt").write_text("graphviz\n")
    dockerfile = _detect(
        src, trusted=True, SYSTEM_PACKAGES_ALLOWED="graphviz", APT_MIRROR="https://mirror.corp"
    )
    assert f"    {MOUNT} \\" in dockerfile.splitlines()
    assert "apt-get -o Acquire::https::CAInfo=/run/orbital-ca.crt update" in dockerfile


def test_static_npm_builds_trust_the_bundle(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "package.json").write_text("{}")
    dockerfile = _detect(src, trusted=True, APP_TYPE="static", BUILD_COMMAND="npm run build")
    run_lines = [x for x in dockerfile.splitlines() if x.startswith("RUN")]
    assert len(run_lines) == 2
    assert all(x.startswith(f"RUN {MOUNT} export ") for x in run_lines)


def _run_build_sh(tmp_path: Path, **env: str) -> list[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    args = tmp_path / "args"
    fake = bin_dir / "buildctl-daemonless.sh"
    fake.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$@" > {args}\n'
        "while [ $# -gt 0 ]; do\n"
        '  if [ "$1" = --metadata-file ]; then\n'
        '    printf \'{"containerimage.digest": "sha256:%064d"}\' 0 > "$2"\n'
        "  fi\n"
        "  shift\n"
        "done\n"
    )
    fake.chmod(0o755)
    result = subprocess.run(
        ["sh", "-c", scripts.BUILD_SH.replace("/dev/termination-log", str(tmp_path / "term"))],
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin", "SRC_DIR": str(tmp_path / "src"),
            "IMAGE": "registry.svc:5000/apps/a:b1", **env,
        },
        capture_output=True, text=True,
    )  # fmt: skip
    assert result.returncode == 0, result.stdout + result.stderr
    return args.read_text().split("\n")


def test_the_build_passes_the_bundle_to_buildkit_as_a_secret(tmp_path):
    args = _run_build_sh(tmp_path, TRUSTED_CA_FILE="/scripts/trusted-ca.crt")
    i = args.index("--secret")
    assert args[i + 1] == "id=orbital-ca,src=/scripts/trusted-ca.crt"
    assert "--secret" not in _run_build_sh(tmp_path)


# -- scan pods -----------------------------------------------------------------


def _scan_job(settings: Settings) -> tuple[dict, dict]:
    app = App(id="abc123def456", slug="demo")
    job = scanner.scan_job(app, ScanResult(id="s1", build_id="b1", image="img"), settings)
    spec = job["spec"]["template"]["spec"]
    return spec, spec["containers"][0]


def test_scans_without_a_trusted_ca_are_unchanged():
    spec, trivy = _scan_job(_settings())
    assert "--insecure" in trivy["command"]
    assert spec["volumes"] == [{"name": "cache", "emptyDir": {}}]
    assert "SSL_CERT_FILE" not in {e["name"] for e in trivy["env"]}
    assert scanner.scan_trust(_settings()) == ""


def test_scans_trust_the_bundle(ca_settings):
    spec, trivy = _scan_job(ca_settings)
    assert {"name": "SSL_CERT_FILE", "value": tls.MOUNT_PATH} in trivy["env"]
    assert {"name": "trusted-ca", "configMap": {"name": tls.CONFIGMAP}} in spec["volumes"]
    assert {"name": "trusted-ca", "mountPath": tls.MOUNT_DIR, "readOnly": True} in trivy[
        "volumeMounts"
    ]
    # the registry itself is still plain HTTP
    assert "--insecure" in trivy["command"]
    assert scanner.scan_trust(ca_settings) == ca_settings.trusted_ca


def test_with_registry_tls_scans_verify_the_registry(pki):
    registry_ca = (pki / "ca.crt").read_text()
    settings = _settings(registry_tls_enabled=True, registry_ca_cert=registry_ca)
    spec, trivy = _scan_job(settings)
    assert "--insecure" not in trivy["command"]
    assert {"name": "SSL_CERT_FILE", "value": tls.MOUNT_PATH} in trivy["env"]
    assert scanner.scan_trust(settings) == registry_ca.strip() + "\n"


# -- app pods ------------------------------------------------------------------


def _deployment(settings: Settings, app_type=AppType.streamlit) -> tuple[dict, dict]:
    app = _app(app_type)
    spec = resources.deployment(app, "img", settings, "now")["spec"]["template"]["spec"]
    return spec, spec["containers"][0]


def test_apps_get_the_bundle_only_when_the_admin_says_so(ca_settings):
    for settings in (_settings(trusted_ca_apps=True), ca_settings):
        spec, app = _deployment(settings)
        assert all(v["name"] != resources.TRUSTED_CA_VOLUME for v in spec["volumes"])
        assert "SSL_CERT_FILE" not in {e["name"] for e in app["env"]}


@pytest.mark.parametrize("app_type", [AppType.streamlit, AppType.python])
def test_apps_trust_the_bundle(pki, app_type):
    settings = _settings(trusted_ca_file=str(pki / "ca.crt"), trusted_ca_apps=True)
    spec, app = _deployment(settings, app_type)
    assert {"name": "trusted-ca", "configMap": {"name": tls.CONFIGMAP}} in spec["volumes"]
    assert {"name": "trusted-ca", "mountPath": tls.MOUNT_DIR, "readOnly": True} in app[
        "volumeMounts"
    ]
    env = {e["name"]: e["value"] for e in app["env"]}
    assert env["SSL_CERT_FILE"] == env["REQUESTS_CA_BUNDLE"] == tls.MOUNT_PATH


def test_static_apps_make_no_outbound_calls_and_get_nothing(pki):
    settings = _settings(trusted_ca_file=str(pki / "ca.crt"), trusted_ca_apps=True)
    spec, _ = _deployment(settings, AppType.static)
    assert all(v["name"] != resources.TRUSTED_CA_VOLUME for v in spec["volumes"])


# -- the ConfigMaps the reconciler writes ---------------------------------------


def _ensure_setup(monkeypatch, settings: Settings) -> dict[str, dict]:
    from unittest.mock import MagicMock

    from orbital.k8s import client as k8s_client
    from orbital.k8s import reconciler

    core = MagicMock()
    monkeypatch.setattr(k8s_client, "core", lambda: core)
    monkeypatch.setattr(k8s_client, "ensure_namespace", lambda name: None)
    r = reconciler.Reconciler.__new__(reconciler.Reconciler)
    r.settings = settings
    r.ensure_setup()
    maps = [c.args for c in core.create_namespaced_config_map.call_args_list]
    return {ns: body for ns, body in maps if body["metadata"]["name"] == tls.CONFIGMAP}


def test_no_trust_configmaps_without_a_trusted_ca(monkeypatch):
    assert _ensure_setup(monkeypatch, _settings(trusted_ca_apps=True)) == {}


def test_the_scans_namespace_gets_the_bundle(monkeypatch, ca_settings):
    maps = _ensure_setup(monkeypatch, ca_settings)
    assert list(maps) == [ca_settings.scans_namespace]
    bundle = maps[ca_settings.scans_namespace]["data"][tls.CONFIGMAP_KEY]
    assert bundle == tls.bundle(ca_settings.trusted_ca)


def test_the_apps_namespace_too_when_apps_trust_it(monkeypatch, pki):
    settings = _settings(trusted_ca_file=str(pki / "ca.crt"), trusted_ca_apps=True)
    maps = _ensure_setup(monkeypatch, settings)
    assert set(maps) == {settings.scans_namespace, settings.apps_namespace}
    assert maps[settings.apps_namespace]["data"][tls.CONFIGMAP_KEY] == tls.bundle(
        settings.trusted_ca
    )


def test_registry_tls_alone_gives_scans_the_registry_ca(monkeypatch, pki):
    registry_ca = (pki / "ca.crt").read_text()
    settings = _settings(registry_tls_enabled=True, registry_ca_cert=registry_ca)
    maps = _ensure_setup(monkeypatch, settings)
    assert list(maps) == [settings.scans_namespace]


def test_no_scans_no_scans_configmap(monkeypatch, ca_settings):
    settings = ca_settings.model_copy(update={"scan_enabled": False})
    assert _ensure_setup(monkeypatch, settings) == {}
