"""Contract tests: CLI commands against the real control-plane API,
in-process (reconciler disabled, auth disabled, SQLite). They catch drift
between the CLI and the API in the PR that causes it.

Skipped unless the `orbital` server package is importable
(`make cli-install` installs both).
"""

from __future__ import annotations

import json

import pytest

pytest.importorskip("orbital.k8s", reason="control-plane package not installed")

from cryptography.fernet import Fernet  # noqa: E402  (server dependency)
from fastapi.testclient import TestClient  # noqa: E402

from orbital_cli import client as client_mod  # noqa: E402

REPO = "https://github.com/x/y"  # the server only accepts remote git URLs


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBITAL_SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "false")
    from orbital import db
    from orbital.config import get_settings

    get_settings.cache_clear()
    from orbital.main import app

    db.init_engine(f"sqlite:///{tmp_path}/test.db")
    with TestClient(app) as tc:

        class Shared:
            """The CLI closes its client after each command; keep the
            TestClient (and the app's lifespan) alive across commands."""

            def __getattr__(self, name):
                return getattr(tc, name)

            def close(self):
                pass

        def factory(*, base_url, headers, timeout):
            tc.headers.update(headers)
            return Shared()

        monkeypatch.setattr(client_mod, "http_factory", factory)
        yield tc
    get_settings.cache_clear()


def test_create_list_get_update_delete(cli, server):
    r = cli(
        "apps",
        "create",
        "demo",
        "--repo",
        "https://github.com/x/y",
        "--tag",
        "ML",
        "--private",
        "--hibernate-after-seconds",
        "600",
    )
    assert r.exit_code == 0, r.output
    created = json.loads(r.stdout)
    assert created["slug"] == "demo" and created["public"] is False
    assert created["pending_action"] == "deploy"  # new field the CLI's --wait relies on

    assert cli("-o", "name", "apps", "list").stdout == "demo\n"
    assert json.loads(cli("apps", "get", created["id"]).stdout)["slug"] == "demo"

    r = cli("apps", "update", "demo", "--allowed-group", "sales", "--public")
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["allowed_groups"] == ["sales"]

    assert cli("apps", "create", "demo", "--repo", REPO).exit_code == 5  # slug taken
    assert cli("apps", "create", "Bad_Slug", "--repo", REPO).exit_code == 6  # 422

    r = cli("apps", "delete", "demo", "--yes")
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout) == {"status": "deleting"}


def test_static_type_rules_enforced_by_server(cli, server):
    r = cli("apps", "create", "site", "--repo", REPO, "--type", "static", "--main-file", "a.py")
    assert r.exit_code == 6


def test_lifecycle_conflicts(cli, server):
    cli("apps", "create", "demo", "--repo", "https://github.com/x/y")
    assert cli("deploy", "demo").exit_code == 0  # state "created": accepted
    assert cli("reboot", "demo").exit_code == 5  # not running
    assert cli("wake", "demo").exit_code == 5  # not sleeping
    assert cli("scans", "run", "demo").exit_code == 5  # no image yet


def test_rollback_and_deploy_a_commit(cli, server):
    """The request bodies the server takes (issue #355); the reconciler's
    side is tests/test_rollback.py."""
    from orbital import db
    from orbital.models import App, AppState, Build, BuildPhase, PendingAction

    cli("apps", "create", "demo", "--repo", "https://github.com/x/y")
    app_id = json.loads(cli("apps", "get", "demo").stdout)["id"]
    assert cli("rollback", "demo").exit_code == 4  # no build yet
    r = cli("deploy", "demo", "--commit", "abc")
    assert r.exit_code == 6 and "40-character" in r.stderr, r.output  # 422
    r = cli("deploy", "demo", "--commit", "AB" * 20)
    assert r.exit_code == 0, r.output
    assert json.loads(cli("apps", "get", "demo").stdout)["pinned_commit"] == "ab" * 20

    with db.session_scope() as s:
        for n, sha in enumerate(("a" * 40, "b" * 40)):
            build = Build(app_id=app_id, commit_sha=sha, phase=BuildPhase.succeeded,
                          image=f"registry.local/app@sha256:{n:064}",
                          repo_url="https://github.com/x/y")  # fmt: skip
            s.add(build)
            s.flush()
        app = s.get(App, app_id)
        app.current_build_id, app.state = build.id, AppState.running
    builds = json.loads(cli("builds", "list", "demo").stdout)
    assert [b["redeployable"] for b in builds] == [True, True]
    r = cli("rollback", "demo")  # the one before the current build
    assert r.exit_code == 0, r.output
    app = json.loads(cli("apps", "get", "demo").stdout)
    assert (app["pending_action"], app["pinned_commit"]) == ("rollback", "a" * 40)
    assert app["current_build_id"] == builds[-1]["id"]  # (newest first)
    assert cli("rollback", "demo", "nope").exit_code == 4

    # another repository (issue #384): unpinned, and the builds of the
    # first one can no longer be redeployed
    with db.session_scope() as s:
        s.get(App, app_id).pending_action = PendingAction.none
    r = cli("apps", "update", "demo", "--repo", "https://github.com/x/moved")
    assert r.exit_code == 0 and "rebuild scheduled" in r.stderr, r.output
    app = json.loads(r.stdout)
    assert (app["repo_url"], app["pinned_commit"]) == ("https://github.com/x/moved", None)
    builds = json.loads(cli("builds", "list", "demo").stdout)
    assert [b["redeployable"] for b in builds] == [False, False]
    r = cli("rollback", "demo", builds[-1]["id"])
    assert r.exit_code != 0 and "built from another repository" in r.stderr, r.output


def test_clone_and_change_the_type(cli, server):
    """The clone body the server takes (issue #385); its rules are
    tests/test_clone.py."""
    cli("apps", "create", "demo", "--repo", REPO, "--tag", "ml")
    assert cli("secrets", "set", "demo", "-f", "-", input='KEY = "v"\n').exit_code == 0
    r = cli("apps", "clone", "demo", "site", "--type", "static")
    assert r.exit_code == 6 and "secrets" in r.stderr, r.output  # 422: drop them first
    r = cli("apps", "clone", "demo", "site", "--type", "static", "--no-secrets",
            "--output-dir", "public")  # fmt: skip
    assert r.exit_code == 0, r.output
    site = json.loads(r.stdout)
    assert (site["app_type"], site["output_dir"], site["tags"]) == ("static", "public", ["ml"])
    r = cli("apps", "clone", "demo", "copy", "--branch", "dev")
    assert r.exit_code == 0, r.output
    assert cli("secrets", "get", "copy").stdout == 'KEY = "v"\n'
    assert cli("apps", "clone", "demo", "copy").exit_code == 5  # slug taken


def test_secrets_round_trip(cli, server):
    cli("apps", "create", "demo", "--repo", "https://github.com/x/y")
    assert cli("secrets", "set", "demo", "-f", "-", input='KEY = "v"\n').exit_code == 0
    assert cli("secrets", "get", "demo").stdout == 'KEY = "v"\n'


def test_apply_create_then_update(cli, server, tmp_path):
    path = tmp_path / "orbital.toml"
    path.write_text(
        'slug = "sales"\nrepo_url = "https://github.com/acme/sales"\npublic = false\n'
        'tags = ["Team"]\n[hibernate]\nafter_seconds = 900\n'
    )
    r = cli("apply", "-f", str(path))
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["hibernate_after_seconds"] == 900

    # re-applying the same manifest: no setting changes (tags normalized), only a redeploy
    r = cli("apply", "-f", str(path), "--dry-run")
    plan = json.loads(r.stdout)
    assert plan["action"] == "none", plan
    # (the app is still "created" with its first build pending, so no second deploy)
    assert plan["redeploy"] is False

    path.write_text(path.read_text().replace("public = false", "public = true"))
    r = cli("apply", "-f", str(path))
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["public"] is True


def test_reads(cli, server):
    cli("apps", "create", "demo", "--repo", "https://github.com/x/y")
    assert json.loads(cli("builds", "list", "demo").stdout) == []
    assert json.loads(cli("scans", "list", "demo").stdout) == []
    assert json.loads(cli("analytics", "demo").stdout)["total_views"] == 0
    assert json.loads(cli("whoami").stdout)["role"] == "admin"
    assert json.loads(cli("admin", "overview").stdout)["totals"]["app_count"] == 1
    assert isinstance(json.loads(cli("admin", "activity").stdout), list)
    assert cli("health").exit_code == 0


def test_tokens(cli, server):
    r = cli("tokens", "create", "ci", "--ttl-days", "7")
    assert r.exit_code == 0, r.output
    token = json.loads(r.stdout)
    assert token["token"].startswith("orbpat_")
    assert cli("-o", "name", "tokens", "list").stdout == f"{token['id']}\n"
    assert cli("tokens", "revoke", token["id"], "--yes").exit_code == 0
    assert cli("tokens", "create", "x", "--ttl-days", "10000").exit_code == 6


# -- private repositories (issue #356) ------------------------------------------------

TOKEN = "ghp_" + "c0ntr4ct" * 5
KNOWN_HOSTS = (
    "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl\n"
)


@pytest.fixture
def git(monkeypatch):
    """The server's `git ls-remote` (its access test), recorded."""
    from orbital import gitutil

    calls = []

    def resolve(repo_url, branch, timeout=30, auth=None):
        calls.append((repo_url, branch, auth))
        return "a" * 40

    monkeypatch.setattr(gitutil, "resolve_branch_head", resolve)
    return calls


def test_credentials_create_list_use_delete(cli, server, git, tmp_path):
    token_file = tmp_path / "token"
    token_file.write_text(TOKEN + "\n")
    r = cli("credentials", "create", "gh", "--host", "github.com", "--token-file", str(token_file))
    assert r.exit_code == 0, r.output
    created = json.loads(r.stdout)
    assert created["kind"] == "https_token" and created["scope"] == "app"
    assert TOKEN not in r.output

    # from stdin, shared with a group
    r = cli(
        "credentials", "create", "team", "--host", "github.com", "--token-file", "-",
        "--username", "oauth2", "--group", "devs", input=TOKEN,
    )  # fmt: skip
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["owner_groups"] == ["devs"]

    listed = cli("credentials", "list")
    assert sorted(c["name"] for c in json.loads(listed.stdout)) == ["gh", "team"]
    assert TOKEN not in listed.stdout
    assert cli("-o", "name", "credentials", "list").stdout == "gh\nteam\n"

    r = cli("apps", "create", "private", "--repo", "https://github.com/acme/p",
            "--git-credential", "gh")  # fmt: skip
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["git_credential_name"] == "gh"
    assert git[-1][2].secret == TOKEN  # the server tested access with it

    # in use: refused with exit 5
    r = cli("credentials", "delete", "gh", "--yes")
    assert r.exit_code == 5 and "used by 1 app(s): private" in r.output

    r = cli("apps", "update", "private", "--git-credential", "team")
    assert r.exit_code == 0 and json.loads(r.stdout)["git_credential_name"] == "team"
    # gh was the app's own credential: replacing it deleted it
    assert cli("-o", "name", "credentials", "list").stdout == "team\n"
    r = cli("apps", "update", "private", "--no-git-credential")
    assert r.exit_code == 0 and json.loads(r.stdout)["git_credential_name"] is None
    assert cli("credentials", "delete", "team", "--yes").exit_code == 0
    assert cli("credentials", "delete", "team", "--yes").exit_code == 4


def test_credentials_deploy_key(cli, server, tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519

    key = ed25519.Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
        serialization.NoEncryption(),
    )  # fmt: skip
    (tmp_path / "key").write_bytes(key)
    (tmp_path / "known_hosts").write_text(KNOWN_HOSTS)
    r = cli(
        "credentials", "create", "deploy", "--host", "github.com",
        "--private-key-file", str(tmp_path / "key"),
        "--known-hosts-file", str(tmp_path / "known_hosts"),
    )  # fmt: skip
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["kind"] == "ssh_key"
    assert key.decode().splitlines()[1] not in r.output


def test_credentials_errors(cli, server, tmp_path):
    r = cli("credentials", "create", "x", "--host", "github.com", "--token-file", "-",
            input="short")  # fmt: skip
    assert r.exit_code == 6 and "characters long" in r.output
    # non-interactive and no token: never waits for a prompt
    r = cli("credentials", "create", "x", "--host", "github.com")
    assert r.exit_code == 2 and "--token-file" in r.output
    r = cli("credentials", "create", "x", "--host", "github.com",
            "--private-key-file", str(tmp_path / "missing"))  # fmt: skip
    assert r.exit_code == 2 and "--known-hosts-file" in r.output
    r = cli("credentials", "create", "x", "--host", "github.com", "--group", "g", "--platform")
    assert r.exit_code == 2
    r = cli("apps", "create", "p", "--repo", "https://github.com/a/b", "--git-credential", "nope")
    assert r.exit_code == 4 and "credentials list" in r.output
    cli("apps", "create", "demo", "--repo", "https://github.com/x/y")
    r = cli("apps", "update", "demo", "--git-credential", "a", "--no-git-credential")
    assert r.exit_code == 2


def test_apply_with_a_git_credential(cli, server, git, tmp_path):
    cli("credentials", "create", "team", "--host", "github.com", "--token-file", "-",
        "--group", "devs", input=TOKEN)  # fmt: skip
    path = tmp_path / "orbital.toml"
    path.write_text('slug = "sales"\nrepo_url = "https://github.com/acme/sales"\n'
                    'git_credential = "team"\n')  # fmt: skip
    r = cli("apply", "-f", str(path))
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["git_credential_name"] == "team"
    plan = json.loads(cli("apply", "-f", str(path), "--dry-run").stdout)
    assert plan["action"] == "none", plan

    path.write_text(path.read_text().replace('"team"', '""'))
    plan = json.loads(cli("apply", "-f", str(path), "--dry-run").stdout)
    assert plan["changes"] == {"git_credential": {"from": "team", "to": ""}}
    r = cli("apply", "-f", str(path))
    assert r.exit_code == 0 and json.loads(r.stdout)["git_credential_name"] is None


def test_credentials_from_the_environment(cli, server, git, tmp_path):
    """CI secret stores hand secrets over as environment variables: no file,
    no argument holds them."""
    r = cli("credentials", "create", "env-token", "--host", "github.com",
            env={"ORBITAL_GIT_TOKEN": TOKEN})  # fmt: skip
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["kind"] == "https_token"
    assert TOKEN not in r.output

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519

    key = ed25519.Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
        serialization.NoEncryption(),
    ).decode()  # fmt: skip
    ssh_env = {"ORBITAL_GIT_PRIVATE_KEY": key, "ORBITAL_GIT_KNOWN_HOSTS": KNOWN_HOSTS}
    r = cli("credentials", "create", "env-key", "--host", "github.com", env=ssh_env)
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["kind"] == "ssh_key"
    assert key.splitlines()[1] not in r.output

    # a file given explicitly wins over the environment
    (tmp_path / "known_hosts").write_text(KNOWN_HOSTS)
    r = cli("credentials", "create", "file-wins", "--host", "github.com",
            "--known-hosts-file", str(tmp_path / "known_hosts"),
            env={"ORBITAL_GIT_PRIVATE_KEY": key, "ORBITAL_GIT_KNOWN_HOSTS": "garbage"})  # fmt: skip
    assert r.exit_code == 0, r.output
    (tmp_path / "token").write_text(TOKEN)
    r = cli("credentials", "create", "token-file-wins", "--host", "github.com",
            "--token-file", str(tmp_path / "token"),
            env={"ORBITAL_GIT_TOKEN": "short", "ORBITAL_GIT_PRIVATE_KEY": key})  # fmt: skip
    assert r.exit_code == 0 and json.loads(r.stdout)["kind"] == "https_token", r.output


def test_credentials_from_the_environment_errors(cli, server, tmp_path):
    key_and_token = {"ORBITAL_GIT_TOKEN": TOKEN, "ORBITAL_GIT_PRIVATE_KEY": "k"}
    r = cli("credentials", "create", "x", "--host", "github.com", env=key_and_token)
    assert r.exit_code == 2 and "both ORBITAL_GIT_TOKEN and ORBITAL_GIT_PRIVATE_KEY" in r.output
    r = cli("credentials", "create", "x", "--host", "github.com",
            env={"ORBITAL_GIT_PRIVATE_KEY": "k"})  # fmt: skip
    assert r.exit_code == 2 and "ORBITAL_GIT_KNOWN_HOSTS" in r.output
    # empty counts as unset: no token at all, and nothing to prompt with
    r = cli("credentials", "create", "x", "--host", "github.com", env={"ORBITAL_GIT_TOKEN": ""})
    assert r.exit_code == 2 and "pass the token in ORBITAL_GIT_TOKEN" in r.output
    # a bad token from the environment is refused by the server, not echoed
    r = cli("credentials", "create", "x", "--host", "github.com",
            env={"ORBITAL_GIT_TOKEN": "short"})  # fmt: skip
    assert r.exit_code == 6 and "characters long" in r.output


def test_storage(cli, server, monkeypatch):
    """Persistent storage (issue #360): refused while the platform doesn't
    offer it; then created with the app and grown, never shrunk."""
    from orbital.config import get_settings

    r = cli("apps", "create", "demo", "--repo", REPO, "--storage-size", "1Gi")
    assert r.exit_code == 6
    assert "persistent storage is not enabled" in r.stderr

    monkeypatch.setenv("ORBITAL_APP_STORAGE_ENABLED", "true")
    get_settings.cache_clear()
    r = cli("apps", "create", "demo", "--repo", REPO, "--storage-size", "1Gi")
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["storage_size"] == "1Gi"
    r = cli("apps", "update", "demo", "--storage-size", "2Gi")
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["storage_size"] == "2Gi"
    r = cli("apps", "update", "demo", "--storage-size", "1Gi")
    assert r.exit_code == 6
    assert "can only grow" in r.stderr


def test_python_app(cli, server):
    """A Python web app (issue #361): created with its command, which the
    server checks; a new command rebuilds it."""
    r = cli("apps", "create", "api", "--repo", REPO, "--type", "python")
    assert r.exit_code == 6
    assert "start_command is required for python apps" in r.stderr
    r = cli("apps", "create", "api", "--repo", REPO, "--type", "python",
            "--start-command", "python 'app.py")  # fmt: skip
    assert r.exit_code == 6
    assert "can't be split into words" in r.stderr
    r = cli("apps", "create", "api", "--repo", REPO, "--type", "python",
            "--start-command", "uvicorn main:app --host 0.0.0.0 --port $PORT")  # fmt: skip
    assert r.exit_code == 0, r.output
    app = json.loads(r.stdout)
    assert (app["app_type"], app["health_path"]) == ("python", "/")
    r = cli("apps", "update", "api", "--start-command", "gradio app.py")
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["start_command"] == "gradio app.py"
    assert "rebuild scheduled" in r.stderr
