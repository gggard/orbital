"""orbital.gitcred: validation, the repositories a credential may reach,
redaction, and handing a credential to git (issue #356).

The last part runs the real git and the real askpass helper against a local
smart-HTTP server (`git http-backend` behind HTTP basic auth): the token
opens the repository, never appears on git's command line, and isn't
offered to another host. (SSH deploy keys are exercised end to end by the
cluster e2e suite, e2e/test_cluster_private_repo.py.)
"""

from __future__ import annotations

import base64
import os
import shutil
import stat
import subprocess
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa

from orbital import gitcred, gitutil
from orbital.gitcred import CredentialError, GitAuth
from orbital.k8s import scripts
from orbital.models import GitCredentialKind

HTTPS = GitCredentialKind.https_token
SSH = GitCredentialKind.ssh_key
TOKEN = "ghp_" + "T0k3n" * 8


def _openssh_key() -> str:
    return (
        ed25519.Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.OpenSSH,
            serialization.NoEncryption(),
        )
        .decode()
    )


def _pem_key(password: bytes | None = None) -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    encryption = (
        serialization.BestAvailableEncryption(password)
        if password
        else serialization.NoEncryption()
    )
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption
    ).decode()


KNOWN_HOSTS = (
    "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl\n"
)


# -- the repositories a credential may reach ------------------------------------------


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/org/repo", ("https", "github.com")),
        ("https://x-access-token@GitHub.com:8443/org/repo.git", ("https", "github.com")),
        ("http://git.internal/org/repo", ("http", "git.internal")),
        ("ssh://git@git.example.com:2222/org/repo", ("ssh", "git.example.com")),
        ("git@github.com:org/repo.git", ("ssh", "github.com")),
        ("not a url", None),
    ],
)
def test_repo_location(url, expected):
    assert gitcred.repo_location(url) == expected


TOKEN_NEEDS_HTTPS = "an HTTPS token needs an https:// repository URL"
KEY_NEEDS_SSH = "an SSH deploy key needs an SSH repository URL (git@host:path or ssh://host/path)"


def _refused(kind, host, url) -> str:
    with pytest.raises(CredentialError) as e:
        gitcred.check_repo(kind, host, url)
    return str(e.value)


def test_a_token_goes_only_to_its_host_over_https():
    gitcred.check_repo(HTTPS, "github.com", "https://github.com/org/repo")
    assert _refused(HTTPS, "github.com", "https://evil.example/org/repo") == (
        "the credential is for github.com, but the repository is on evil.example: "
        "a credential is only sent to its own host"
    )
    assert _refused(HTTPS, "github.com", "http://github.com/org/repo") == TOKEN_NEEDS_HTTPS
    assert _refused(HTTPS, "github.com", "git@github.com:org/repo") == TOKEN_NEEDS_HTTPS
    assert _refused(HTTPS, "github.com", "not a url") == TOKEN_NEEDS_HTTPS


def test_a_deploy_key_goes_only_to_its_host_over_ssh():
    gitcred.check_repo(SSH, "github.com", "git@github.com:org/repo")
    gitcred.check_repo(SSH, "github.com", "ssh://git@github.com/org/repo")
    assert _refused(SSH, "github.com", "https://github.com/org/repo") == KEY_NEEDS_SSH
    assert _refused(SSH, "github.com", "not a url") == KEY_NEEDS_SSH
    assert _refused(SSH, "github.com", "git@gitlab.com:org/repo") == (
        "the credential is for github.com, but the repository is on gitlab.com: "
        "a credential is only sent to its own host"
    )


# -- validation -----------------------------------------------------------------------


def _error(fn, value) -> str:
    with pytest.raises(CredentialError) as e:
        fn(value)
    return str(e.value)


def test_host_is_a_bare_lowercase_hostname():
    assert gitcred.normalize_host(" GitHub.COM ") == "github.com"
    assert gitcred.normalize_host("git-1.internal") == "git-1.internal"
    longest = ".".join(["a" * 63] * 3 + ["a" * 61])  # 253 characters
    assert gitcred.normalize_host(longest) == longest
    for bad in (
        "https://github.com",
        "github.com:22",
        "github.com/org",
        "-x.com",
        "a..b",
        "",
        "a\n.com",
        ".".join(["a" * 63] * 4),
    ):
        assert _error(gitcred.normalize_host, bad) == (
            "host must be the git host's name, e.g. github.com (no scheme, port or path)"
        )


def test_username():
    assert gitcred.check_username("x-access-token") == "x-access-token"
    assert gitcred.check_username("me@example.com") == "me@example.com"
    for bad in ("", "a b", "a:b", "x" * 101, "é", "u\n", "\nu"):
        assert _error(gitcred.check_username, bad) == (
            "username may only contain letters, digits and . _ @ + - (at most 100)"
        )


def test_token():
    assert gitcred.check_token(f"  {TOKEN}\n") == TOKEN
    assert gitcred.check_token("x" * gitcred.MIN_TOKEN_LENGTH)
    assert gitcred.check_token("x" * gitcred.MAX_TOKEN_LENGTH)
    for bad in ("x" * (gitcred.MIN_TOKEN_LENGTH - 1), "x" * (gitcred.MAX_TOKEN_LENGTH + 1)):
        assert _error(gitcred.check_token, bad) == "token must be 8 to 4096 characters long"
    for bad in ("abcd efgh", "abcd\nefgh", "abcdéfgh!"):
        assert _error(gitcred.check_token, bad) == (
            "token must not contain spaces, line breaks or non-ASCII characters"
        )


NOT_A_KEY = (
    "private_key must be an SSH private key (OpenSSH or PEM format, "
    "-----BEGIN ... PRIVATE KEY-----)"
)


def _openssh_blob(key_type: bytes) -> str:
    """An unencrypted OpenSSH-format private key of the given (made-up) type."""

    def string(b: bytes) -> bytes:
        return len(b).to_bytes(4, "big") + b

    public = string(key_type) + string(b"x" * 32)
    private = (b"\x01\x02\x03\x04" * 2 + string(key_type) + string(b"x" * 32)
               + string(b"y" * 64) + string(b"comment"))  # fmt: skip
    private += bytes(range(1, 1 + (-len(private)) % 8))  # padding
    blob = (b"openssh-key-v1\0" + string(b"none") + string(b"none") + string(b"")
            + (1).to_bytes(4, "big") + string(public) + string(private))  # fmt: skip
    body = base64.b64encode(blob).decode()
    lines = [body[i : i + 70] for i in range(0, len(body), 70)]
    return "\n".join(["-----BEGIN OPENSSH PRIVATE KEY-----", *lines,
                      "-----END OPENSSH PRIVATE KEY-----"])  # fmt: skip


def test_private_keys_openssh_and_pem_get_unix_newlines_and_a_final_one():
    key = _openssh_key()
    normalized = gitcred.normalize_private_key(key.replace("\n", "\r\n").strip())
    assert normalized == key.strip() + "\n" and "\r" not in normalized
    pem = _pem_key()
    assert gitcred.normalize_private_key(pem) == pem.strip() + "\n"


def test_private_keys_must_be_unencrypted_keys():
    assert _error(gitcred.normalize_private_key, _pem_key(password=b"secret")) == (
        "the private key is protected by a passphrase: deploy keys must be unencrypted "
        "(ssh-keygen -p -N '' -f KEY removes it)"
    )
    for bad in ("ssh-ed25519 AAAA public key", "-----BEGIN CERTIFICATE-----\nMII\n", "x"):
        assert _error(gitcred.normalize_private_key, bad) == NOT_A_KEY
    broken = "-----BEGIN OPENSSH PRIVATE KEY-----\nbm90IGEga2V5\n-----END OPENSSH PRIVATE KEY-----"
    assert _error(gitcred.normalize_private_key, broken) == NOT_A_KEY
    assert _error(gitcred.normalize_private_key, _openssh_blob(b"ssh-made-up")).startswith(
        "unsupported private key: "
    )


def test_private_key_length_limit():
    longest = "x" * (gitcred.MAX_PRIVATE_KEY_LENGTH - 1)  # + the final newline
    assert _error(gitcred.normalize_private_key, longest) == NOT_A_KEY  # not too long
    assert _error(gitcred.normalize_private_key, longest + "x") == (
        f"private key is longer than {gitcred.MAX_PRIVATE_KEY_LENGTH} characters"
    )


def test_known_hosts():
    lines = "@cert-authority *.example.com ssh-rsa AAAAB3NzaC1yc2E=\n" + KNOWN_HOSTS
    text = f"# github\n\n  {lines}"
    # only the host key lines, with Unix line endings
    assert gitcred.normalize_known_hosts(text.replace("\n", "\r\n")) == lines
    for bad in ("github.com ssh-ed25519", "github.com ssh-ed25519 not-base64!",
                "github.com ssh-ed25519 AAAA****", "@revoked x y"):  # fmt: skip
        assert _error(gitcred.normalize_known_hosts, bad) == (
            f"known_hosts line is not 'HOSTS KEYTYPE KEY': {bad!r} "
            "(get the lines with: ssh-keyscan HOST)"
        )
    long_line = "h" * 100 + " ssh-ed25519"
    assert f"{long_line[:80]!r} (get" in _error(gitcred.normalize_known_hosts, long_line)
    for empty in ("", "# only a comment\n\n"):
        assert _error(gitcred.normalize_known_hosts, empty) == (
            "known_hosts has no host key (get it with: ssh-keyscan HOST)"
        )


def test_known_hosts_length_limit():
    longest = "x" * gitcred.MAX_KNOWN_HOSTS_LENGTH
    assert "is longer than" not in _error(gitcred.normalize_known_hosts, longest)
    assert _error(gitcred.normalize_known_hosts, longest + "x") == (
        f"known_hosts is longer than {gitcred.MAX_KNOWN_HOSTS_LENGTH} characters"
    )


# -- redaction ----------------------------------------------------------------------


def test_redact_removes_the_secret_and_each_line_of_a_key():
    key = _openssh_key()
    body_line = key.splitlines()[1]
    text = f"token {TOKEN} failed\nkey line: {body_line}\nwhole:\n{key}"
    redacted = gitcred.redact(text, [TOKEN, key])
    assert TOKEN not in redacted and body_line not in redacted
    assert redacted.startswith(f"token {gitcred.REDACTED} failed\nkey line: {gitcred.REDACTED}")


def test_redact_replaces_a_whole_secret_before_its_lines():
    secret = "first-line-1234\nsecond-line-5678"
    assert gitcred.redact(f"<{secret}> <second-line-5678>", [secret]) == (
        f"<{gitcred.REDACTED}> <{gitcred.REDACTED}>"
    )


def test_redact_keeps_short_fragments_and_ordinary_text():
    shortest = "x" * gitcred.MIN_TOKEN_LENGTH
    assert gitcred.redact(f"a {shortest} b", [shortest]) == f"a {gitcred.REDACTED} b"
    assert gitcred.redact("a short x and a b", ["x", "a b", shortest[1:]]) == "a short x and a b"
    assert gitcred.redact("nothing secret", []) == "nothing secret"


def test_redact_removes_passwords_from_urls():
    text = "fatal: https://bob:hunter2@git.example.com/x and ssh://git:pw@h/y, https://bob@h/z"
    assert gitcred.redact(text) == (
        f"fatal: https://bob:{gitcred.REDACTED}@git.example.com/x and "
        f"ssh://git:{gitcred.REDACTED}@h/y, https://bob@h/z"
    )


def test_git_auth_repr_never_shows_the_secret():
    auth = GitAuth(SSH, "github.com", _openssh_key(), known_hosts=KNOWN_HOSTS)
    assert auth.secret not in repr(auth) and "PRIVATE KEY" not in repr(auth)
    assert auth.secrets == [auth.secret]
    assert GitAuth(HTTPS, "github.com", TOKEN).username == gitcred.DEFAULT_USERNAME


def test_redact_credential_and_auth_for():
    from cryptography.fernet import Fernet

    from orbital import crypto
    from orbital.config import Settings
    from orbital.models import GitCredential, GitCredentialScope

    settings = Settings()
    cred = GitCredential(
        name="c", kind=HTTPS, scope=GitCredentialScope.app, host="github.com",
        secret=crypto.encrypt(TOKEN, settings), created_by="a",
    )  # fmt: skip
    assert gitcred.redact_credential(cred, f"x {TOKEN}", settings) == f"x {gitcred.REDACTED}"
    assert gitcred.redact_credential(None, f"x {TOKEN}", settings) == f"x {TOKEN}"
    assert gitcred.auth_for(cred, settings) == GitAuth(HTTPS, "github.com", TOKEN, "x-access-token")
    assert gitcred.auth_for(cred, settings).known_hosts == ""
    cred.username = "oauth2"
    assert gitcred.auth_for(cred, settings).username == "oauth2"
    # undecryptable (the key was rotated): nothing to redact, no crash
    other = Settings(secrets_encryption_key=Fernet.generate_key().decode())
    assert gitcred.redact_credential(cred, "https://a:b@h/x", other) == (
        f"https://a:{gitcred.REDACTED}@h/x"
    )
    with pytest.raises(CredentialError) as e:
        gitcred.auth_for(cred, other)
    assert str(e.value) == (
        "git credential 'c' can't be decrypted with the platform's encryption key "
        "(rotated?): create it again"
    )


def test_auth_for_a_deploy_key():
    from orbital import crypto
    from orbital.config import Settings
    from orbital.models import GitCredential, GitCredentialScope

    settings = Settings()
    key = _openssh_key()
    cred = GitCredential(
        name="k", kind=SSH, scope=GitCredentialScope.app, host="github.com",
        secret=crypto.encrypt(key, settings), known_hosts=KNOWN_HOSTS, created_by="a",
    )  # fmt: skip
    auth = gitcred.auth_for(cred, settings)
    assert (auth.kind, auth.secret, auth.known_hosts) == (SSH, key, KNOWN_HOSTS)


# -- handing a credential to git ----------------------------------------------------


def test_git_env_for_a_token_points_askpass_at_private_files():
    auth = GitAuth(HTTPS, "github.com", TOKEN, "oauth2")
    with gitcred.git_env(auth) as env:
        d = Path(env["ORBITAL_GIT_CREDENTIAL_DIR"])
        assert stat.S_IMODE(d.stat().st_mode) == 0o700
        assert (d / "username").read_text() == "oauth2"
        assert (d / "password").read_text() == TOKEN
        assert stat.S_IMODE((d / "password").stat().st_mode) == 0o600
        assert env["GIT_ASKPASS"] == str(d / "askpass")
        assert stat.S_IMODE((d / "askpass").stat().st_mode) == 0o700
        assert (d / "askpass").read_text() == gitcred.GIT_ASKPASS_SH
        assert env["ORBITAL_GIT_HOST"] == "github.com"
        # no credential helper may keep it
        assert (env["GIT_CONFIG_KEY_0"], env["GIT_CONFIG_VALUE_0"]) == ("credential.helper", "")
        assert TOKEN not in str(env)
    assert not d.exists()  # deleted with the block


def test_git_env_for_a_deploy_key():
    key = _openssh_key()
    auth = GitAuth(SSH, "github.com", key, known_hosts=KNOWN_HOSTS)
    with gitcred.git_env(auth) as env:
        command = env["GIT_SSH_COMMAND"]
        key_path = command.split(" -i ")[1].split()[0]
        assert Path(key_path).read_text() == key
        assert stat.S_IMODE(Path(key_path).stat().st_mode) == 0o600
        known = Path(key_path).with_name("known_hosts")
        assert known.read_text() == KNOWN_HOSTS
        assert f"-o UserKnownHostsFile={known}" in command
        for option in ("StrictHostKeyChecking=yes", "BatchMode=yes", "IdentitiesOnly=yes",
                       "GlobalKnownHostsFile=/dev/null", "IdentityAgent=none"):  # fmt: skip
            assert option in command
        assert command.startswith("ssh -F /dev/null ")
        assert env["GIT_CONFIG_KEY_0"] == "credential.helper"
    assert not Path(key_path).exists()


def test_git_env_without_a_credential_is_empty():
    with gitcred.git_env(None) as env:
        assert env == {}


def test_fetch_script_uses_the_same_ssh_options():
    """FETCH_SH builds GIT_SSH_COMMAND in shell: keep it equal to ssh_command."""
    options = gitcred.ssh_command("KEY", "KNOWN").split()
    fetch = scripts.FETCH_SH.replace("\\\n", "")
    for option in options:
        if option not in ("KEY", "UserKnownHostsFile=KNOWN"):
            assert option in fetch, option


def _askpass(prompt: str, host: str, tmp_path: Path) -> subprocess.CompletedProcess:
    (tmp_path / "username").write_text("x-access-token")
    (tmp_path / "password").write_text(TOKEN)
    script = tmp_path / "askpass"
    script.write_text(gitcred.GIT_ASKPASS_SH)
    script.chmod(0o700)
    env = {"PATH": os.environ["PATH"], "ORBITAL_GIT_CREDENTIAL_DIR": str(tmp_path),
           "ORBITAL_GIT_HOST": host}  # fmt: skip
    return subprocess.run([str(script), prompt], capture_output=True, text=True, env=env)


@pytest.mark.parametrize(
    ("prompt", "answer"),
    [
        ("Username for 'https://github.com': ", "x-access-token"),
        ("Password for 'https://x-access-token@github.com': ", TOKEN),
        ("Password for 'https://x-access-token@GitHub.com:8443': ", TOKEN),
    ],
)
def test_askpass_answers_its_host(prompt, answer, tmp_path):
    result = _askpass(prompt, "github.com", tmp_path)
    assert result.returncode == 0 and result.stdout == answer


@pytest.mark.parametrize(
    "prompt",
    [
        "Password for 'https://x-access-token@evil.example': ",  # a redirect elsewhere
        "Password for 'https://github.com.evil.example': ",
        "Password for 'https://evil.example/github.com': ",
        "Something else for 'https://github.com': ",
    ],
)
def test_askpass_answers_nothing_else(prompt, tmp_path):
    result = _askpass(prompt, "github.com", tmp_path)
    assert result.returncode == 1 and result.stdout == ""


def test_askpass_without_a_host_answers_nothing(tmp_path):
    result = _askpass("Password for 'https://github.com': ", "", tmp_path)
    assert result.returncode == 1 and result.stdout == ""


# -- the real git, against a private repository ----------------------------------------


class _PrivateGitServer(BaseHTTPRequestHandler):
    """Smart HTTP (`git http-backend`), behind HTTP basic auth."""

    root: Path
    expected: str
    commands: list[list[str]]

    def _serve(self) -> None:
        auth = self.headers.get("Authorization", "")
        if auth != "Basic " + self.expected:
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="git"')
            self.end_headers()
            return
        path, _, query = self.path.partition("?")
        length = int(self.headers.get("Content-Length") or 0)
        env = {
            "PATH": os.environ["PATH"],
            "GIT_PROJECT_ROOT": str(self.root),
            "GIT_HTTP_EXPORT_ALL": "1",
            "PATH_INFO": path,
            "QUERY_STRING": query,
            "REQUEST_METHOD": self.command,
            "CONTENT_TYPE": self.headers.get("Content-Type", ""),
            "CONTENT_LENGTH": str(length),
            "REMOTE_USER": "git",
        }
        out = subprocess.run(
            ["git", "http-backend"],
            input=self.rfile.read(length),
            capture_output=True,
            env=env,
            check=True,
        ).stdout
        head, _, body = out.partition(b"\r\n\r\n")
        status = 200
        headers = []
        for line in head.decode().split("\r\n"):
            name, _, value = line.partition(": ")
            if name.lower() == "status":
                status = int(value.split()[0])
            else:
                headers.append((name, value))
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _serve

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def private_repo(tmp_path) -> Iterator[tuple[str, str]]:
    """(URL, head sha) of a repository that needs x-access-token:TOKEN."""
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    work = tmp_path / "work"
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
           "-c", "init.defaultBranch=main"]  # fmt: skip
    subprocess.run([*git, "init", "-q", str(work)], check=True)
    (work / "app.py").write_text("print('private')\n")
    subprocess.run([*git, "-C", str(work), "add", "."], check=True)
    subprocess.run([*git, "-C", str(work), "commit", "-qm", "init"], check=True)
    sha = subprocess.run(["git", "-C", str(work), "rev-parse", "HEAD"], check=True,
                         capture_output=True, text=True).stdout.strip()  # fmt: skip
    root = tmp_path / "srv"
    root.mkdir()
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(root / "repo.git")], check=True)

    handler = type("Handler", (_PrivateGitServer,), {
        "root": root,
        "expected": base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode(),
    })  # fmt: skip
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/repo.git", sha
    finally:
        server.shutdown()
        server.server_close()


def test_ls_remote_with_a_token(private_repo, monkeypatch):
    url, sha = private_repo
    seen: list = []
    real_run = subprocess.run

    def spy(args, **kwargs):
        seen.append((args, kwargs["env"]))
        return real_run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    auth = GitAuth(HTTPS, "127.0.0.1", TOKEN)
    assert gitutil.resolve_branch_head(url, "main", timeout=20, auth=auth) == sha
    args, env = seen[0]
    assert TOKEN not in " ".join(args) and TOKEN not in str(env)  # through files only
    assert not Path(env["ORBITAL_GIT_CREDENTIAL_DIR"]).exists()  # cleaned up


def test_ls_remote_without_the_token_fails(private_repo):
    url, _ = private_repo
    with pytest.raises(gitutil.GitError, match="ls-remote failed"):
        gitutil.resolve_branch_head(url, "main", timeout=20)


def test_ls_remote_with_a_wrong_token_fails_and_shows_no_token(private_repo):
    url, _ = private_repo
    wrong = GitAuth(HTTPS, "127.0.0.1", "wrong-" + TOKEN)
    with pytest.raises(gitutil.GitError) as e:
        gitutil.resolve_branch_head(url, "main", timeout=20, auth=wrong)
    assert wrong.secret not in str(e.value)


def test_the_token_is_not_offered_to_another_host(private_repo):
    """The askpass helper answers only its credential's host: here
    "localhost" asks, but the credential is for 127.0.0.1."""
    url, _ = private_repo
    auth = GitAuth(HTTPS, "127.0.0.1", TOKEN)
    with pytest.raises(gitutil.GitError, match="no git credential for 'localhost'"):
        gitutil.resolve_branch_head(url.replace("127.0.0.1", "localhost"), "main", 20, auth)


def test_fetch_script_clones_with_the_mounted_credential(private_repo, tmp_path):
    """FETCH_SH as a build pod runs it, with the credential Secret's files
    (k8s/builder.git_credential_secret) in ORBITAL_GIT_CREDENTIAL_DIR."""
    url, sha = private_repo
    mounted = tmp_path / "git-credential"
    mounted.mkdir()
    (mounted / "username").write_text("x-access-token")
    (mounted / "password").write_text(TOKEN)
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "git-askpass.sh").write_text(gitcred.GIT_ASKPASS_SH)
    fetch = scripts.FETCH_SH.replace("/scripts/git-askpass.sh", f"{scripts_dir}/git-askpass.sh")
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "REPO_URL": url,
        "BRANCH": "main",
        "COMMIT_SHA": sha,
        "SRC_DIR": str(tmp_path / "src"),
        "ORBITAL_GIT_CREDENTIAL_DIR": str(mounted),
        "ORBITAL_GIT_HOST": "127.0.0.1",
    }
    result = subprocess.run(["sh", "-c", fetch], capture_output=True, text=True, env=env)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "src" / "app.py").read_text() == "print('private')\n"
    assert "using the app's HTTPS token for 127.0.0.1" in result.stdout
    assert TOKEN not in result.stdout + result.stderr
    # the clone keeps its usual file modes (not the credential copies' umask)
    assert stat.S_IMODE((tmp_path / "src" / "app.py").stat().st_mode) & 0o044
    # nothing of the credential is left in the clone (BuildKit's context)
    src = tmp_path / "src"
    assert TOKEN not in (src / ".git" / "config").read_text()
    leftovers = [p for p in tmp_path.iterdir() if p.name.startswith("tmp.")]
    assert leftovers == []  # its private copies are gone

    without = {k: v for k, v in env.items() if not k.startswith("ORBITAL_GIT")}
    without["SRC_DIR"] = str(tmp_path / "src2")
    result = subprocess.run(["sh", "-c", fetch], capture_output=True, text=True, env=without)
    assert result.returncode != 0  # the repository is private
