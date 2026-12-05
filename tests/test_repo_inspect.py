"""POST /api/v1/repos/inspect (issue #400): a repository described before an
app is made from it, read with the real git from local smart-HTTP servers
(tests/git_server.py; no network).

- what it finds: each app type, the default branch or a given one, empty
  repositories, missing branches; the dependency file it names is the one a
  real build (fetch.sh, then detect.sh) installs from;
- private repositories: needs_credential without one; with one, a token is
  only sent when the host asks (HTTPS, behind the admin's trusted CA);
  a refused one; one for another host or transport is refused before git
  runs (gitcred.check_repo); the secret is never in a response, an error, a
  log line, git's command line or its environment; the control plane's own
  git configuration and askpass helpers are never used;
- failures: an unreachable host, an untrusted certificate, a timeout (git
  and its helpers killed), hostile URLs (never a command, never a local
  path);
- the request: who may call it (tests/test_authz_matrix.py has every role),
  which credentials, the per-user rate limit and the cap on inspections at
  once; SQLite's write lock isn't held while git runs.
"""

from __future__ import annotations

import logging
import os
import stat
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from git_server import ServerState, basic, git_server, make_empty_repo, make_pki, make_repo
from hypothesis import HealthCheck, assume, example, given, settings
from hypothesis import strategies as st

from orbital import gitutil
from orbital.api import repos
from orbital.api.security import User, get_current_user
from orbital.config import get_settings
from orbital.gitcred import GitAuth
from orbital.gitutil import RemoteError, RemoteErrorKind
from orbital.k8s.scripts import DETECT_SH, FETCH_SH
from orbital.models import GitCredentialKind
from orbital.schemas import AppCreate

API = "/api/v1"
INSPECT = f"{API}/repos/inspect"
TOKEN = "ghp_" + "Pr1v4te" * 6
KNOWN_HOSTS = (
    "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
)

ADMIN = User(email="carol@example.com", groups=["admins"], role="admin")
ALICE = User(email="alice@example.com", groups=["data-team"], role="creator")
OTTO = User(email="otto@example.com", groups=["other-team"], role="creator")
VERA = User(email="vera@example.com", groups=["analysts"], role="viewer")

STREAMLIT = {
    "app.py": "import pandas as pd\nimport streamlit as st\n\nst.title('Forecast')\n",
    "requirements.txt": "streamlit\npandas\n",
    "pages/1_Details.py": "import streamlit as st\n",
    "README.md": "# forecast\n",
}
PYTHON = {
    "main.py": "from fastapi import FastAPI\napp = FastAPI()\n",
    "pyproject.toml": "[project]\nname = 'api'\nversion = '0'\n",
    "uv.lock": "version = 1\n",
}
STATIC = {"index.html": "<h1>hi</h1>\n", "style.css": "h1 {}\n"}
NESTED = {
    "dashboard/Home.py": "import streamlit as st\n",
    "dashboard/requirements.txt": "streamlit\n",
    "requirements.txt": "black\n",
    "packages.txt": "libgdal-dev\n",
}


@pytest.fixture(scope="module")
def pki(tmp_path_factory) -> Path:
    return make_pki(tmp_path_factory.mktemp("pki"))


@pytest.fixture(scope="module")
def public(tmp_path_factory):
    """A public git host: (base URL, its state)."""
    root = tmp_path_factory.mktemp("public")
    make_repo(root, "forecast.git", STREAMLIT)
    make_repo(root, "api.git", PYTHON)
    make_repo(root, "site.git", STATIC)
    make_repo(root, "nested.git", NESTED)
    make_repo(root, "trunk.git", STREAMLIT, branch="trunk")
    make_empty_repo(root, "empty.git")
    state = ServerState(root)
    with git_server(state) as base:
        yield base, state


@pytest.fixture
def private_http(tmp_path):
    """A private repository over plain HTTP (for gitutil itself: a token
    never goes over plain HTTP through the API)."""
    root = tmp_path / "private-http"
    root.mkdir()
    make_repo(root, "secret.git", STREAMLIT)
    state = ServerState(root, expected=basic("x-access-token", TOKEN))
    with git_server(state) as base:
        yield f"{base}/secret.git", state


@pytest.fixture
def private_https(tmp_path, pki):
    """A private HTTPS git host whose certificate the admin's trusted CA signed."""
    root = tmp_path / "private"
    root.mkdir()
    make_repo(root, "secret.git", PYTHON)
    make_repo(root, "public.git", STATIC)
    state = ServerState(root, expected=basic("x-access-token", TOKEN))
    with git_server(state, pki) as base:
        yield base, state


def _client(tmp_path, monkeypatch, pki, **env):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "true")
    monkeypatch.setenv("ORBITAL_SESSION_SECRET", "x" * 32)
    monkeypatch.setenv("ORBITAL_ADMIN_GROUPS", '["admins"]')
    monkeypatch.setenv("ORBITAL_CREATOR_GROUPS", '["data-team", "other-team"]')
    monkeypatch.setenv("ORBITAL_VIEWER_GROUPS", '["analysts"]')
    monkeypatch.setenv("ORBITAL_TRUSTED_CA_FILE", str(pki / "ca.crt"))
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    from orbital import db
    from orbital.main import app

    db.init_engine(f"sqlite:///{tmp_path}/test.db")
    return app


@pytest.fixture
def client(tmp_path, monkeypatch, pki):
    app = _client(tmp_path, monkeypatch, pki)
    with TestClient(app) as c:
        c.app = app
        as_user(c, ALICE)
        yield c
    app.dependency_overrides.clear()
    get_settings.cache_clear()


def as_user(client, user: User) -> None:
    client.app.dependency_overrides[get_current_user] = lambda: user


def inspect(client, repo_url: str, **extra):
    return client.post(INSPECT, json={"repo_url": repo_url, **extra})


def ok(client, repo_url: str, **extra) -> dict:
    r = inspect(client, repo_url, **extra)
    assert r.status_code == 200, r.text
    return r.json()


def token_credential(client, name="git-host", host="127.0.0.1", token=TOKEN, **extra) -> str:
    body = {"name": name, "kind": "https_token", "host": host, "token": token,
            "scope": "group", **extra}  # fmt: skip
    r = client.post(f"{API}/git-credentials", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


# -- what it finds --------------------------------------------------------------------


def test_a_streamlit_app(client, public):
    base, _ = public
    body = ok(client, f"{base}/forecast.git")
    assert body == {
        "reachable": True,
        "needs_credential": False,
        "default_branch": "main",
        "branch": "main",
        "detected_type": "streamlit",
        "main_file_candidates": ["app.py"],
        "dependency_file": "requirements.txt",
        "files_found": ["requirements.txt"],
        "warnings": [],
        "error": None,
        "error_code": None,
    }


def test_a_python_web_app(client, public):
    base, _ = public
    body = ok(client, f"{base}/api.git")
    assert body["detected_type"] == "python"
    assert body["main_file_candidates"] == ["main.py"]
    assert body["dependency_file"] == "uv.lock"
    assert body["files_found"] == ["pyproject.toml", "uv.lock"]


def test_a_static_site(client, public):
    base, _ = public
    body = ok(client, f"{base}/site.git")
    assert body["detected_type"] == "static"
    assert body["main_file_candidates"] == [] and body["dependency_file"] is None
    assert body["files_found"] == ["index.html"] and body["warnings"] == []


def test_the_default_branch_or_a_given_one(client, public):
    base, _ = public
    body = ok(client, f"{base}/trunk.git")
    assert body["default_branch"] == "trunk" and body["branch"] == "trunk"
    assert body["detected_type"] == "streamlit"
    body = ok(client, f"{base}/trunk.git", branch="trunk")
    assert body["branch"] == "trunk" and body["reachable"]


def test_a_missing_branch(client, public):
    base, _ = public
    body = ok(client, f"{base}/forecast.git", branch="nope")
    assert body["reachable"] is True and body["needs_credential"] is False
    assert body["default_branch"] == "main" and body["branch"] is None
    assert body["error_code"] == "branch" and body["error"] == "branch 'nope' not found"
    assert body["detected_type"] is None


def test_an_empty_repository(client, public):
    base, _ = public
    body = ok(client, f"{base}/empty.git")
    assert body["reachable"] is True and body["error_code"] == "empty"
    assert body["detected_type"] is None


def test_a_missing_repository(client, public):
    base, _ = public
    body = ok(client, f"{base}/nope.git")
    assert body["reachable"] is False and body["error_code"] == "not_found"


def test_a_build_installs_from_the_dependency_file_it_names(client, public, tmp_path):
    """The same repository through the real fetch.sh and detect.sh, with
    the main file the inspection suggests: the build uses the dependency
    file the inspection named, and finds packages.txt where it said."""
    base, _ = public
    url = f"{base}/nested.git"
    body = ok(client, url)
    assert body["detected_type"] == "streamlit"
    assert body["main_file_candidates"] == ["dashboard/Home.py"]
    assert body["dependency_file"] == "dashboard/requirements.txt"
    assert body["files_found"] == ["dashboard/requirements.txt", "packages.txt", "requirements.txt"]
    assert body["warnings"] == ["packages.txt is ignored: this platform allows no Linux packages"]

    src = tmp_path / "src"
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "SRC_DIR": str(src),
           "REPO_URL": url, "BRANCH": body["branch"]}  # fmt: skip
    fetch = subprocess.run(["sh", "-c", FETCH_SH], env=env, capture_output=True, text=True)
    assert fetch.returncode == 0, fetch.stderr
    detect = subprocess.run(
        ["sh", "-c", DETECT_SH],
        env={**env, "MAIN_FILE": body["main_file_candidates"][0], "BASE_IMAGE": "base"},
        capture_output=True,
        text=True,
    )
    assert detect.returncode == 0, detect.stdout
    assert f"[detect] using {body['dependency_file']}\n" in detect.stdout
    assert "[detect] WARNING: ./packages.txt found - this platform allows no" in detect.stdout


def test_a_host_that_wont_send_files_by_id_still_gets_a_listing(tmp_path, client):
    """Without partial clone support for objects by id, the contents stay
    unread: the type then comes from the file names and requirements.txt."""
    root = tmp_path / "strict"
    root.mkdir()
    make_repo(root, "r.git", {"app.py": "import streamlit\n", "requirements.txt": "streamlit\n"})
    subprocess.run(["git", "-C", str(root / "r.git"), "config", "--unset",
                    "uploadpack.allowAnySHA1InWant"], check=True)  # fmt: skip
    with git_server(ServerState(root)) as base:
        body = ok(client, f"{base}/r.git")
    assert body["reachable"] and body["detected_type"] == "streamlit"
    assert body["main_file_candidates"] == ["app.py"]


def test_a_huge_tree_is_cut(client, public, monkeypatch):
    monkeypatch.setattr(gitutil, "MAX_TREE_ENTRIES", 2)
    base, _ = public
    body = ok(client, f"{base}/forecast.git")
    assert body["reachable"] and body["warnings"][0].startswith("the repository has more than 2")


def test_nothing_is_left_behind(public, monkeypatch, tmp_path):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", None)
    base, _ = public
    tree = gitutil.inspect_remote(f"{base}/forecast.git", read=lambda p: ["app.py"])
    assert tree.contents == {"app.py": STREAMLIT["app.py"].encode()}
    assert not [p for p in tmp_path.iterdir() if p.name.startswith("orbital-inspect-")]


# -- private repositories -------------------------------------------------------------


def test_a_private_repository_without_a_credential(client, private_https):
    base, state = private_https
    body = ok(client, f"{base}/secret.git")
    assert body["reachable"] is False and body["needs_credential"] is True
    assert body["error_code"] == "auth"
    assert body["error"] == (
        "the repository is private (or doesn't exist): choose a git credential for it"
    )
    assert state.authorizations == []


def test_a_private_repository_with_its_credential(client, private_https):
    base, state = private_https
    cred = token_credential(client)
    body = ok(client, f"{base}/secret.git", git_credential_id=cred)
    assert body["reachable"] is True and body["needs_credential"] is True
    assert body["detected_type"] == "python" and body["dependency_file"] == "uv.lock"
    assert TOKEN not in str(body)
    # tried without it first: the token only went to a host that asked
    assert state.requests[0].startswith("/secret.git/info/refs")
    assert state.authorizations and set(state.authorizations) == {
        "Basic " + basic("x-access-token", TOKEN)
    }


def test_a_public_repository_never_gets_the_credential(client, private_https):
    base, state = private_https
    state.expected = None  # the host is open now
    cred = token_credential(client)
    body = ok(client, f"{base}/public.git", git_credential_id=cred)
    assert body["reachable"] is True and body["needs_credential"] is False
    assert body["detected_type"] == "static"
    assert state.authorizations == []


def test_a_refused_credential(client, private_https, caplog):
    caplog.set_level(logging.DEBUG)
    base, _ = private_https
    wrong = "ghp_" + "Wr0ng" * 8
    cred = token_credential(client, token=wrong)
    body = ok(client, f"{base}/secret.git", git_credential_id=cred)
    assert body["reachable"] is False and body["needs_credential"] is True
    assert body["error_code"] == "auth"
    assert body["error"] == (
        "git credential 'git-host' was refused, or has no access to this repository"
    )
    assert wrong not in str(body) and wrong not in caplog.text and TOKEN not in caplog.text


def test_the_secret_never_reaches_a_command_line_environment_or_log(
    client, private_https, monkeypatch, caplog
):
    caplog.set_level(logging.DEBUG)
    seen: list[tuple[list[str], dict[str, str]]] = []
    real = subprocess.Popen

    def spy(args, **kwargs):
        if list(args[:2]) != ["git", "http-backend"]:  # (not the test server's)
            seen.append((list(args), dict(kwargs.get("env") or {})))
        return real(args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)
    base, _ = private_https
    cred = token_credential(client)
    body = ok(client, f"{base}/secret.git", git_credential_id=cred)
    assert body["reachable"]
    assert seen
    for args, env in seen:
        assert TOKEN not in " ".join(args) and TOKEN not in str(env)
        assert env["GIT_ALLOW_PROTOCOL"] == "https:http:ssh"
        assert env["GIT_SSL_CAINFO"]  # the admin's trusted CAs
    askpass_dirs = {env["ORBITAL_GIT_CREDENTIAL_DIR"] for _, env in seen if "GIT_ASKPASS" in env}
    assert askpass_dirs and not any(Path(d).exists() for d in askpass_dirs)  # cleaned up
    assert TOKEN not in caplog.text
    assert "repository inspection on 127.0.0.1 by alice@example.com: python" in caplog.text


def test_a_url_password_is_never_echoed(client, public):
    base, _ = public
    url = base.replace("http://", "http://user:hunter2-secret@") + "/nope.git"
    body = ok(client, url)
    assert "hunter2-secret" not in str(body)


def test_a_credential_for_another_host_is_refused_before_git_runs(client, monkeypatch):
    monkeypatch.setattr(gitutil, "inspect_remote", _must_not_run)
    cred = token_credential(client, host="github.com")
    r = inspect(client, "https://gitlab.example.com/acme/app.git", git_credential_id=cred)
    assert r.status_code == 422
    assert (
        "the credential is for github.com, but the repository is on gitlab.example.com"
        in (r.json()["detail"])
    )
    # a token never goes over plain HTTP, even to its host
    r = inspect(client, "http://github.com/acme/app.git", git_credential_id=cred)
    assert r.status_code == 422 and "needs an https:// repository URL" in r.json()["detail"]


def _must_not_run(*args, **kwargs):
    raise AssertionError("git must not run")


def test_an_ssh_repository_without_a_deploy_key_isnt_tried(client, monkeypatch):
    monkeypatch.setattr(gitutil, "inspect_remote", _must_not_run)
    body = ok(client, "git@github.com:acme/app.git")
    assert body["reachable"] is False and body["needs_credential"] is True
    assert body["error_code"] == "auth" and "SSH deploy key" in body["error"]


def test_an_ssh_repository_uses_its_deploy_key_directly(client, monkeypatch):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519

    key = ed25519.Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
        serialization.NoEncryption(),
    ).decode()  # fmt: skip
    r = client.post(f"{API}/git-credentials", json={
        "name": "deploy", "kind": "ssh_key", "host": "github.com", "private_key": key,
        "known_hosts": KNOWN_HOSTS,
    })  # fmt: skip
    assert r.status_code == 201, r.text
    calls = []

    def fake(repo_url, branch=None, *, auth=None, **kwargs):
        calls.append(auth)
        return gitutil.RemoteTree("main", "main", "a" * 40, frozenset({"index.html"}))

    monkeypatch.setattr(gitutil, "inspect_remote", fake)
    body = ok(client, "git@github.com:acme/app.git", git_credential_id=r.json()["id"])
    assert body["reachable"] and body["needs_credential"] and body["detected_type"] == "static"
    assert len(calls) == 1 and calls[0].kind is GitCredentialKind.ssh_key


def test_the_control_planes_own_git_configuration_is_never_used(
    private_http, monkeypatch, tmp_path
):
    """An askpass helper, a credential helper or `-c` values in the control
    plane's environment or gitconfig could answer the host's prompt with
    someone else's secret: inspection ignores them all."""
    url, state = private_http
    askpass = tmp_path / "askpass"
    askpass.write_text(
        f'#!/bin/sh\ncase "$1" in Username*) echo x-access-token;; *) echo {TOKEN};; esac\n'
    )
    askpass.chmod(stat.S_IRWXU)
    gitconfig = tmp_path / "gitconfig"
    helper = f"!f() {{ echo username=x-access-token; echo password={TOKEN}; }}; f"
    gitconfig.write_text(f'[credential]\n\thelper = "{helper}"\n')
    monkeypatch.setenv("GIT_ASKPASS", str(askpass))
    monkeypatch.setenv("SSH_ASKPASS", str(askpass))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", f"'credential.helper'='{helper}'")
    # (they would work: the poller's ls-remote, which keeps its environment, gets in)
    assert gitutil.resolve_branch_head(url, "main", timeout=20)
    state.authorizations.clear()
    with pytest.raises(RemoteError) as e:
        gitutil.inspect_remote(url, timeout=20)
    assert e.value.kind is RemoteErrorKind.AUTH
    assert state.authorizations == []


def test_a_token_only_answers_its_own_host(private_http):
    """gitcred's askpass: a redirect or URL to another host gets nothing."""
    url, state = private_http
    auth = GitAuth(GitCredentialKind.https_token, "127.0.0.1", TOKEN)
    with pytest.raises(RemoteError) as e:
        gitutil.inspect_remote(url.replace("127.0.0.1", "localhost"), timeout=20, auth=auth)
    assert e.value.kind is RemoteErrorKind.AUTH and TOKEN not in str(e.value)
    assert state.authorizations == []
    tree = gitutil.inspect_remote(url, timeout=20, auth=auth)
    assert "app.py" in tree.paths


# -- failures -----------------------------------------------------------------------


def test_an_unreachable_host(client):
    body = ok(client, "http://127.0.0.1:9/acme/app.git")
    assert body["reachable"] is False and body["needs_credential"] is False
    assert body["error_code"] == "host" and body["error"] == "the git host can't be reached"


def test_an_untrusted_certificate(tmp_path, monkeypatch, private_https, pki):
    """Without the admin's CA the host's certificate fails, with a hint."""
    base, _ = private_https
    with pytest.raises(RemoteError) as e:
        gitutil.inspect_remote(f"{base}/secret.git", timeout=20)
    assert e.value.kind is RemoteErrorKind.TLS
    assert "trusted CA certificates" in str(e.value)


def test_a_timeout_kills_git_and_its_helpers(tmp_path, client, monkeypatch):
    monkeypatch.setattr(get_settings(), "repo_inspect_timeout_seconds", 1)
    root = tmp_path / "slow"
    root.mkdir()
    make_repo(root, "r.git", STATIC)
    state = ServerState(root, delay=5)
    with git_server(state) as base:
        start = time.monotonic()
        body = ok(client, f"{base}/r.git")
        elapsed = time.monotonic() - start
    assert body["reachable"] is False and body["error_code"] == "timeout"
    assert body["error"] == "the git host didn't answer in time"
    assert elapsed < 4


def test_errors_are_classified():
    cases = {
        "fatal: could not read Username for 'https://h': terminal prompts disabled": "auth",
        "remote: HTTP Basic: Access denied\nfatal: Authentication failed for 'https://h/'": "auth",
        "git@h: Permission denied (publickey).": "auth",
        "orbital: no git credential for 'evil.example.com'": "auth",
        "remote: Repository not found.\nfatal: repository 'https://h/x/' not found": "not_found",
        "fatal: unable to access 'https://h/': Could not resolve host: h": "host",
        "fatal: unable to access 'https://h/': SSL certificate problem: self-signed": "tls",
        "Host key verification failed.\nfatal: Could not read from remote repository.": "host_key",
        "fatal: something new": "other",
    }
    for stderr, kind in cases.items():
        assert gitutil.classify(stderr) == kind, stderr
    error = gitutil._remote_error("fatal: odd https://u:s3cr3tpass@h/ " + TOKEN, [TOKEN])
    assert TOKEN not in str(error) and "s3cr3tpass" not in str(error)
    assert str(error).startswith("git could not read the repository: fatal: odd")


# -- hostile URLs ---------------------------------------------------------------------

HOSTILE = list("\n\r\t \"'`\\$;&|<>(){}[]*?!#~^:@=%,./-+") + ["\x00", "\x7f", "é", "‮"]
hostile_text = st.text(
    alphabet=st.one_of(st.sampled_from(HOSTILE), st.characters(codec="utf-8")), max_size=60
)
SLOW = settings(
    max_examples=int(os.environ.get("ORBITAL_PROPERTY_EXAMPLES", "150")),
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)


@SLOW
@given(url=st.one_of(hostile_text, st.builds(
    lambda scheme, rest: scheme + rest,
    st.sampled_from(["https://", "http://", "ssh://", "file://", "ext::", "git@", "/", "-", ""]),
    hostile_text,
)))  # fmt: skip
@example(url="--upload-pack=touch /tmp/pwned")
@example(url="file:///etc")
@example(url="ext::sh -c id")
@example(url="ssh://-oProxyCommand=id/x")
@example(url="https://github.com/a/b\n--upload-pack=x")
def test_the_endpoint_accepts_exactly_the_urls_an_app_accepts(url):
    try:
        AppCreate(slug="a", repo_url=url)
        app_ok = True
    except ValueError:
        app_ok = False
    try:
        repos.RepoInspectIn(repo_url=url)
        inspect_ok = True
    except ValueError:
        inspect_ok = False
    assert app_ok == inspect_ok


@pytest.fixture
def canary(tmp_path) -> Path:
    return tmp_path / "pwned"


@SLOW
@given(
    url=st.one_of(
        st.builds(lambda v: f"--upload-pack={v}", hostile_text),
        st.sampled_from(["/", "/tmp", ".", "file:///", "file:///etc", "ext::sh -c id"]),
    ),
    branch=st.one_of(st.none(), st.just("main"), st.just("../../../../../../tmp")),
)
def test_git_never_runs_a_command_or_reads_a_local_path(url, branch, canary, tmp_path):
    """Defence in depth below the schema: `--` and the transport allow-list."""
    assume("\x00" not in url)
    hostile = f"--upload-pack=touch {canary};false" if url.startswith("--") else url
    with pytest.raises(RemoteError):
        gitutil.inspect_remote(hostile, branch, timeout=10)
    assert not canary.exists()


def test_a_local_repository_is_never_read(tmp_path):
    make_repo(tmp_path, "local.git", STREAMLIT)
    for url in (str(tmp_path / "local.git"), f"file://{tmp_path}/local.git"):
        with pytest.raises(RemoteError):
            gitutil.inspect_remote(url, timeout=10)


# -- the request ------------------------------------------------------------------------


@pytest.mark.parametrize(("user", "status"), [(VERA, 403), (ALICE, 200), (OTTO, 200), (ADMIN, 200)])
def test_who_may_inspect(client, public, user, status):
    base, _ = public
    as_user(client, user)
    assert inspect(client, f"{base}/site.git").status_code == status


def test_which_credentials(client, private_https, monkeypatch):
    base, _ = private_https
    url = f"{base}/secret.git"
    theirs = token_credential(client, name="data-team-cred")  # alice's group's
    as_user(client, OTTO)
    r = inspect(client, url, git_credential_id=theirs)
    assert r.status_code == 422 and "unknown git credential" in r.json()["detail"]
    assert inspect(client, url, git_credential_id="nope").status_code == 422
    as_user(client, ADMIN)
    platform = token_credential(client, name="everyone", scope="platform")
    as_user(client, OTTO)
    assert ok(client, url, git_credential_id=platform)["reachable"]


def test_an_apps_own_credential(client, private_https):
    """Its app's managers may inspect with an app's credential (e.g. a new
    repository URL for it); no one else may."""
    base, _ = private_https
    url = f"{base}/secret.git"
    r = client.post(f"{API}/git-credentials", json={
        "name": "own", "kind": "https_token", "host": "127.0.0.1", "token": TOKEN,
    })  # fmt: skip
    assert r.status_code == 201, r.text
    cred = r.json()["id"]
    created = client.post(f"{API}/apps", json={"slug": "secret", "repo_url": url,
                                                "git_credential_id": cred})  # fmt: skip
    assert created.status_code == 201, created.text
    assert ok(client, url, git_credential_id=cred)["reachable"]
    as_user(client, OTTO)
    assert inspect(client, url, git_credential_id=cred).status_code == 422  # not visible
    as_user(client, User(email="viewer@example.com", groups=["data-team"], role="viewer"))
    assert inspect(client, url, git_credential_id=cred).status_code == 403  # viewers: never


def test_rate_limited_per_user(client, public, monkeypatch):
    monkeypatch.setattr(get_settings(), "repo_inspect_rate_limit_per_minute", 2)
    base, _ = public
    url = f"{base}/site.git"
    assert inspect(client, url).status_code == 200
    assert inspect(client, url).status_code == 200
    r = inspect(client, url)
    assert r.status_code == 429 and r.headers["Retry-After"] == "60"
    as_user(client, OTTO)  # someone else isn't
    assert inspect(client, url).status_code == 200


def test_a_viewer_doesnt_use_up_the_rate_limit(client, public, monkeypatch):
    monkeypatch.setattr(get_settings(), "repo_inspect_rate_limit_per_minute", 1)
    base, _ = public
    as_user(client, User(email="alice@example.com", groups=["analysts"], role="viewer"))
    assert inspect(client, f"{base}/site.git").status_code == 403
    as_user(client, ALICE)
    assert inspect(client, f"{base}/site.git").status_code == 200


def test_inspections_at_once_are_capped(client, public):
    base, _ = public
    taken = 0
    try:
        while repos._slots.acquire(blocking=False):
            taken += 1
        assert taken == repos.MAX_CONCURRENT_INSPECTIONS
        r = inspect(client, f"{base}/site.git")
        assert r.status_code == 429 and r.headers["Retry-After"] == "5"
    finally:
        for _ in range(taken):
            repos._slots.release()
    assert inspect(client, f"{base}/site.git").status_code == 200


def test_invalid_requests(client):
    assert inspect(client, "/etc/passwd").status_code == 422
    assert inspect(client, "file:///etc").status_code == 422
    assert inspect(client, "https://h/x", branch="-x").status_code == 422
    assert inspect(client, "https://h/x", branch="a..b").status_code == 422
    assert client.post(INSPECT, json={}).status_code == 422


def test_the_database_isnt_locked_while_git_runs(client, monkeypatch):
    """On SQLite a POST takes the write lock up front: it's released before
    git runs, so the reconciler can write meanwhile."""
    from orbital import db
    from orbital.models import App

    wrote = threading.Event()

    def slow(repo_url, branch=None, **kwargs):
        def write():
            with db.session_scope(write=True) as s:
                s.add(App(slug="meanwhile", repo_url="https://h/x"))
            wrote.set()

        t = threading.Thread(target=write)
        t.start()
        t.join(10)
        return gitutil.RemoteTree("main", "main", "a" * 40, frozenset({"index.html"}))

    monkeypatch.setattr(gitutil, "inspect_remote", slow)
    body = ok(client, "https://example.com/acme/site.git")
    assert wrote.is_set() and body["detected_type"] == "static"


def test_a_hosts_default_branch_must_be_a_valid_branch_name():
    head = "a" * 40
    assert gitutil._default_branch(f"ref: refs/heads/main\tHEAD\n{head}\tHEAD\n") == "main"
    for bad in ("a:refs/heads/x", "-x", "a..b", "x y"):
        assert gitutil._default_branch(f"ref: refs/heads/{bad}\tHEAD\n{head}\tHEAD\n") is None
