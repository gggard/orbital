"""CI-pipeline and agent scenarios, end to end: the real `orbital` binary
against a real control plane over HTTP (see conftest.py)."""

from __future__ import annotations

from pathlib import Path

MANIFEST = """
slug = "sales"
repo_url = "https://github.com/acme/sales"
branch = "main"
main_file = "app.py"
public = false
allowed_groups = ["sales"]
tags = ["team:sales"]

[hibernate]
after_seconds = 900
"""


def test_ci_pipeline_from_first_deploy_to_delete(orbital, tmp_path):
    manifest = tmp_path / "orbital.toml"
    manifest.write_text(MANIFEST)

    # the job's first run creates the app and blocks until it's live
    first = orbital("apply", "-f", str(manifest), "--wait", "--timeout", "60s")
    assert first.code == 0, first.stderr
    app = first.json
    assert (app["slug"], app["state"], app["public"]) == ("sales", "running", False)
    assert app["current_build_id"]
    assert "app sales: create" in first.stderr

    # nothing changed in the manifest: a push to main still means "ship it"
    plan = orbital("apply", "-f", str(manifest), "--dry-run")
    assert plan.json == {
        "action": "none",
        "slug": "sales",
        "changes": {},
        "redeploy": True,
        "reason": "redeploy (branch main)",
    }
    second = orbital("apply", "-f", str(manifest), "--wait", "--timeout", "60s")
    assert second.code == 0, second.stderr
    assert second.json["current_build_id"] != app["current_build_id"]  # a fresh build

    # a settings change is patched, and only that field
    manifest.write_text(MANIFEST.replace("public = false", "public = true"))
    third = orbital("apply", "-f", str(manifest), "--wait", "--timeout", "60s")
    assert third.code == 0, third.stderr
    assert third.json["public"] is True
    assert "public  false -> true" in third.stderr

    # secrets come from the CI secret store, through stdin
    # ... and --wait blocks until the app restarted with them
    updated = orbital("secrets", "set", "sales", "-f", "-", "--wait", "--timeout", "60s",
                      input='API_KEY = "s3cr3t"\n')  # fmt: skip
    assert updated.code == 0, updated.stderr
    assert (updated.json["state"], updated.json["restart_pending"]) == ("running", False)
    assert orbital("secrets", "get", "sales").stdout == 'API_KEY = "s3cr3t"\n'

    # history, status, restart
    builds = orbital("builds", "list", "sales").json
    assert [b["phase"] for b in builds] == ["succeeded"] * 3
    assert orbital("status", "sales").json["state"] == "running"
    assert orbital("reboot", "sales", "--wait", "--timeout", "60s").code == 0
    assert orbital("apps", "list", "-o", "name").stdout == "sales\n"

    # teardown
    gone = orbital("apps", "delete", "sales", "--yes", "--wait", "--timeout", "60s")
    assert gone.code == 0, gone.stderr
    assert gone.json["state"] == "deleted"
    assert orbital("apps", "list", "-o", "name").stdout == ""


# official Streamlit examples (the simulated platform doesn't clone them)
EXAMPLE = "https://github.com/streamlit/streamlit-example"
HELLO = "https://github.com/streamlit/streamlit-hello"


def test_an_app_moves_to_another_repository(orbital, tmp_path):
    """Issue #384, between two official Streamlit examples: `orbital apply`
    with another repo_url, then `apps update --repo` (the same one over SSH):
    each rebuilds the app; only the current repository's builds can be
    redeployed."""
    created = orbital("apps", "create", "mover", "--repo", EXAMPLE,
                      "--wait", "--timeout", "60s")  # fmt: skip
    assert created.code == 0, created.stderr
    first = created.json["current_build_id"]

    manifest = tmp_path / "orbital.toml"
    manifest.write_text(f'slug = "mover"\nrepo_url = "{HELLO}"\nmain_file = "Hello.py"\n')
    planned = orbital("apply", "-f", str(manifest), "--dry-run")
    assert planned.code == 0, planned.stderr
    assert planned.json["changes"] == {
        "repo_url": {"from": EXAMPLE, "to": HELLO},
        "main_file": {"from": "streamlit_app.py", "to": "Hello.py"},
    }
    applied = orbital("apply", "-f", str(manifest), "--wait", "--timeout", "60s")
    assert applied.code == 0, applied.stderr
    assert applied.json["repo_url"] == HELLO
    assert applied.json["current_build_id"] != first and applied.json["state"] == "running"
    builds = orbital("builds", "list", "mover").json  # newest first
    assert [(b["repo_url"], b["redeployable"]) for b in builds] == [
        (HELLO, True),
        (EXAMPLE, False),
    ]
    refused = orbital("rollback", "mover", first)
    assert refused.code == 5 and "another repository" in refused.error["message"]

    ssh = "git@github.com:streamlit/streamlit-hello.git"
    moved = orbital("apps", "update", "mover", "--repo", ssh, "--wait", "--timeout", "60s")
    assert moved.code == 0, moved.stderr
    assert moved.json["repo_url"] == ssh
    assert len(orbital("builds", "list", "mover").json) == 3
    assert orbital("apps", "delete", "mover", "--yes", "--wait").code == 0


def test_a_bad_release_is_rolled_back_and_the_app_pinned(orbital, local_platform, tmp_path):
    """Issue #355: back to the previous build without rebuilding, pinned
    there while pushes keep coming; a deploy of a given commit; the next
    plain deploy unpins."""
    import httpx

    created = orbital("apps", "create", "rollme", "--repo", "https://github.com/x/y",
                      "--wait", "--timeout", "60s")  # fmt: skip
    assert created.code == 0, created.stderr
    good = created.json["current_build_id"]
    bad = orbital("deploy", "rollme", "--wait", "--timeout", "60s")
    assert bad.code == 0, bad.stderr
    assert bad.json["current_build_id"] != good
    builds = orbital("builds", "list", "rollme").json  # newest first
    assert [b["id"] for b in builds] == [bad.json["current_build_id"], good]
    assert all(b["redeployable"] for b in builds)

    # the previous succeeded build by default, and --wait until it runs
    back = orbital("rollback", "rollme", "--wait", "--timeout", "60s")
    assert back.code == 0, back.stderr
    assert (back.json["state"], back.json["current_build_id"]) == ("running", good)
    assert back.json["pinned_commit"] == "0" * 40  # the simulated platform's commits
    assert f"rollback to build {good} scheduled" in back.stderr
    assert len(orbital("builds", "list", "rollme").json) == 2, "no rebuild"

    # pinned: a push is acknowledged and ignored
    hook = httpx.post(local_platform.url + back.json["webhook_path"], timeout=10)
    assert hook.status_code == 202 and "pinned" in hook.json()["status"], hook.text
    status = orbital("-o", "table", "status", "rollme").stdout
    assert "pinned to" in status and "0" * 40 in status
    # the delivery is recorded, and the rollback says what's deployed (issue #399)
    assert "last delivery   pinned (" in status
    assert orbital("status", "rollme").json["deployed_build_id"] == good
    assert orbital("status", "rollme").json["pending_action"] == "none"
    # ... and so does a pipeline's `orbital apply`
    manifest = tmp_path / "orbital.toml"
    manifest.write_text('slug = "rollme"\nrepo_url = "https://github.com/x/y"\n')
    applied = orbital("apply", "-f", str(manifest), "--wait", "--timeout", "60s")
    assert applied.code == 0, applied.stderr
    assert "no redeploy: the app is pinned" in applied.stderr
    assert applied.json["current_build_id"] == good

    # a build that isn't one of the app's
    missing = orbital("rollback", "rollme", "nope")
    assert missing.code == 4 and missing.error["message"] == "build not found"

    # a deploy of a given commit builds it, and pins the app to it
    sha = "c0ffee" * 6 + "c0fe"
    pinned = orbital("deploy", "rollme", "--commit", sha, "--wait", "--timeout", "60s")
    assert pinned.code == 0, pinned.stderr
    assert pinned.json["pinned_commit"] == sha
    newest = orbital("builds", "list", "rollme").json[0]
    assert (newest["commit_sha"], newest["trigger"]) == (sha, "manual")
    assert newest["commit_message"] == f"Simulated commit {sha[:7]}"
    assert orbital("builds", "list", "rollme").json[-1]["trigger"] == "create"
    short = orbital("deploy", "rollme", "--commit", "c0ffee")
    assert short.code == 6 and "40-character" in short.error["message"]

    # a plain deploy unpins
    head = orbital("deploy", "rollme", "--wait", "--timeout", "60s")
    assert head.code == 0, head.stderr
    assert head.json["pinned_commit"] is None
    hook = httpx.post(local_platform.url + back.json["webhook_path"], timeout=10)
    assert hook.json()["status"] == "deploy scheduled", hook.text


def test_failed_build_fails_the_job_with_exit_8(orbital):
    created = orbital(
        "apps",
        "create",
        "broken-app",
        "--repo",
        "https://github.com/x/y",
        "--branch",
        "broken",
        "--wait",
        "--timeout",
        "60s",
    )
    assert created.code == 8
    assert created.error["code"] == 8
    assert "build_failed" in created.error["message"]
    assert "pip install failed" in created.error["message"]
    # the local platform's build log (local_app.py): the stages, then the error
    log = orbital("builds", "logs", "broken-app").stdout
    assert "--- fetch ---" in log and "--- buildkit ---" in log
    assert "ERROR: simulated: pip install failed" in log

    # once fixed, the next deploy goes through
    assert (
        orbital(
            "apps", "update", "broken-app", "--branch", "main", "--wait", "--timeout", "60s"
        ).code
        == 0
    )
    assert "[build] pushed" in orbital("builds", "logs", "broken-app").stdout


def test_wait_timeout_exit_7_leaves_the_deploy_running(orbital):
    assert orbital("apps", "create", "frozen-app", "--repo", "https://github.com/x/y").code == 0
    result = orbital("deploy", "frozen-app", "--wait", "--timeout", "2s")
    assert result.code == 7
    assert "continues server-side" in result.error["message"]


def test_conflicting_deploy_exit_5_then_wait(orbital, local_platform):
    # "frozen" apps are left alone by the simulated reconciler, so the
    # in-progress build below stays in progress until we finish it
    assert orbital("apps", "create", "frozen-busy", "--repo", "https://github.com/x/y").code == 0
    local_platform.set_state("frozen-busy", "building")
    conflict = orbital("deploy", "frozen-busy")
    assert conflict.code == 5
    assert conflict.error == {
        "code": 5,
        "http_status": 409,
        "message": "a build is already in progress",
    }
    # an agent's follow-up: wait for the running build instead
    local_platform.set_state("frozen-busy", "running")
    assert orbital("wait", "frozen-busy", "--timeout", "30s").code == 0


def test_wake_a_hibernating_app(orbital, local_platform):
    assert (
        orbital(
            "apps",
            "create",
            "sleepy",
            "--repo",
            "https://github.com/x/y",
            "--wait",
            "--timeout",
            "60s",
        ).code
        == 0
    )
    local_platform.set_state("sleepy", "sleeping")
    assert orbital("status", "sleepy").json["state"] == "sleeping"
    woke = orbital("wake", "sleepy", "--wait", "--timeout", "60s")
    assert woke.code == 0, woke.stderr
    assert woke.json["state"] == "running"


def test_persistent_storage(orbital):
    """A volume with the app (issue #360); growing it restarts the app,
    which --wait waits for; it never shrinks (exit 6)."""
    created = orbital(
        "apps", "create", "keeper", "--repo", "https://github.com/x/y",
        "--storage-size", "1Gi", "--wait", "--timeout", "60s",
    )  # fmt: skip
    assert created.code == 0, created.stderr
    assert created.json["storage_size"] == "1Gi"
    grown = orbital(
        "apps", "update", "keeper", "--storage-size", "2Gi", "--wait", "--timeout", "60s"
    )
    assert grown.code == 0, grown.stderr
    assert "restart scheduled" in grown.stderr
    assert grown.json["storage_size"] == "2Gi"
    assert grown.json["state"] == "running" and not grown.json["restart_pending"]
    shrunk = orbital("apps", "update", "keeper", "--storage-size", "1Gi")
    assert shrunk.code == 6
    assert "can only grow" in shrunk.error["message"]
    static = orbital(
        "apps", "create", "flat", "--type", "static", "--repo", "https://github.com/x/y",
        "--storage-size", "1Gi",
    )  # fmt: skip
    assert static.code == 6
    assert "only valid for streamlit and python apps" in static.error["message"]


def test_clone_an_app_and_change_its_type(orbital):
    """Issue #385: a clone builds like a new app (--wait), with the source's
    settings and secrets; a static clone must leave the secrets out."""
    source = orbital(
        "apps", "create", "orig", "--repo", "https://github.com/x/y", "--tag", "team:a",
        "--secrets-file", "-", "--wait", "--timeout", "60s", input='KEY = "v"\n',
    )  # fmt: skip
    assert source.code == 0, source.stderr
    copy = orbital("apps", "clone", "orig", "orig-copy", "--branch", "dev",
                   "--wait", "--timeout", "60s")  # fmt: skip
    assert copy.code == 0, copy.stderr
    assert "cloned orig to orig-copy" in copy.stderr
    assert (copy.json["state"], copy.json["branch"], copy.json["tags"]) == (
        "running", "dev", ["team:a"])  # fmt: skip
    assert copy.json["current_build_id"] != source.json["current_build_id"]
    assert orbital("secrets", "get", "orig-copy").stdout == 'KEY = "v"\n'

    refused = orbital("apps", "clone", "orig", "orig-site", "--type", "static")
    assert refused.code == 6
    assert "secrets_toml to null" in refused.error["message"]
    site = orbital("apps", "clone", "orig", "orig-site", "--type", "static", "--no-secrets",
                   "--wait", "--timeout", "60s")  # fmt: skip
    assert site.code == 0, site.stderr
    assert (site.json["app_type"], site.json["main_file"]) == ("static", None)
    assert orbital("apps", "clone", "orig", "orig-site").code == 5  # slug taken


def test_agent_conventions(orbital, tmp_path):
    # unknown app: exit 4 and a JSON error, nothing on stdout
    missing = orbital("status", "nope")
    assert (missing.code, missing.stdout) == (4, "")
    assert missing.error["code"] == 4

    # destructive command without --yes in CI: refused, exit 2
    orbital("apps", "create", "keep", "--repo", "https://github.com/x/y")
    refused = orbital("apps", "delete", "keep")
    assert refused.code == 2
    assert orbital("status", "keep").code == 0

    # server-side validation: exit 6
    assert orbital("apps", "create", "Bad_Slug", "--repo", "r").code == 6

    # invalid manifest: exit 2 before any change
    bad = tmp_path / "bad.toml"
    bad.write_text('slug = "x"\nrepo_url = "r"\nsecrets_toml = "k = 1"\n')
    assert orbital("apply", "-f", str(bad)).code == 2

    # table output on request; global options after the subcommand
    table = orbital("apps", "list", "-o", "table").stdout.splitlines()
    assert table[0].split()[:3] == ["SLUG", "TYPE", "STATE"]

    # login against an auth-disabled platform stores the profile, then whoami
    login = orbital("login", "--token-stdin", input="\n")
    assert login.code == 0, login.stderr
    assert orbital("whoami").json["role"] == "admin"
    assert orbital("health").code == 0


def test_what_an_agent_reads_first(orbital, tmp_path):
    """The skill's "Before anything" steps, against a real control plane:
    the versions match, the platform's facts, and the skill installs."""
    from orbital_cli import __version__

    version = orbital("version")
    assert version.code == 0, version.stderr
    assert (version.json["cli"], version.json["match"]) == (__version__, True)
    assert version.stderr == ""

    facts = orbital("platform")
    assert facts.code == 0, facts.stderr
    assert facts.json["version"] == __version__
    assert facts.json["default_python_version"] in facts.json["python_versions"]
    assert "{slug}" in facts.json["app_url_template"]

    # an app's URL is the template's
    created = orbital("apps", "create", "facts", "--repo", "https://github.com/x/y")
    assert created.json["url"] == facts.json["app_url_template"].replace("{slug}", "facts")

    installed = orbital("skill", "install", "--dir", str(tmp_path / "skills"))
    assert installed.code == 0, installed.stderr
    assert installed.json["version_check"]["match"] is True
    skill = tmp_path / "skills" / "orbital-platform"
    assert (skill / "SKILL.md").read_text() == orbital("skill", "show").stdout
    assert (skill / "references" / "commands.md").is_file()


def test_git_credentials_never_echo_their_secret(orbital, tmp_path):
    """A CI job stores a token from its secret store, through the
    environment: no argument holds it, and no output ever shows it again
    (attaching it to an app is covered by the cluster tier, against a private
    repository; cli/tests/test_contract.py covers the API side)."""
    token = "ghp_" + "l0c4lE2E" * 5
    orbital.env["ORBITAL_GIT_TOKEN"] = token
    try:
        created = orbital("credentials", "create", "ci-token", "--host", "github.com",
                          "--group", "admins")  # fmt: skip
    finally:
        del orbital.env["ORBITAL_GIT_TOKEN"]
    assert created.code == 0, created.stderr
    assert created.json["owner_groups"] == ["admins"]
    listed = orbital("credentials", "list")
    assert [c["name"] for c in listed.json] == ["ci-token"]
    for result in (created, listed, orbital("credentials", "list", "-o", "table")):
        assert token not in result.stdout + result.stderr

    unknown = orbital("apps", "create", "p", "--repo", "https://github.com/a/b",
                      "--git-credential", "nope")  # fmt: skip
    assert unknown.code == 4, unknown.stderr
    assert orbital("credentials", "delete", "ci-token", "--yes").code == 0
    assert orbital("credentials", "list").json == []


FASTAPI_COMMAND = (
    "uvicorn --app-dir e2e/fixtures/python-fastapi main:app --host 127.0.0.1 --port $PORT"
)
GRADIO_COMMAND = (
    "env GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=$PORT "
    "python e2e/fixtures/python-gradio/app.py"
)


def test_python_web_apps(orbital, tmp_path):
    """Python web apps (issue #361): a Gradio and a FastAPI app, through the
    CLI and orbital.toml; a new command rebuilds, a new health path
    restarts, and the server refuses a command it can't split."""
    gradio = orbital(
        "apps", "create", "gradio-demo", "--type", "python", "--repo", "https://github.com/x/y",
        "--start-command", GRADIO_COMMAND, "--wait", "--timeout", "60s",
    )  # fmt: skip
    assert gradio.code == 0, gradio.stderr
    assert (gradio.json["app_type"], gradio.json["state"]) == ("python", "running")
    assert (gradio.json["start_command"], gradio.json["health_path"]) == (GRADIO_COMMAND, "/")

    manifest = tmp_path / "orbital.toml"
    manifest.write_text(
        'slug = "api"\nrepo_url = "https://github.com/x/y"\napp_type = "python"\n'
        f'start_command = "{FASTAPI_COMMAND}"\nhealth_path = "/healthz"\n'
    )
    api = orbital("apply", "-f", str(manifest), "--wait", "--timeout", "60s")
    assert api.code == 0, api.stderr
    assert (api.json["state"], api.json["health_path"]) == ("running", "/healthz")
    build = api.json["current_build_id"]

    restarted = orbital(
        "apps", "update", "api", "--health-path", "/docs", "--wait", "--timeout", "60s"
    )
    assert restarted.code == 0, restarted.stderr
    assert "restart scheduled" in restarted.stderr
    assert restarted.json["current_build_id"] == build  # no rebuild

    rebuilt = orbital(
        "apps", "update", "api", "--start-command", FASTAPI_COMMAND + " --workers 2",
        "--wait", "--timeout", "60s",
    )  # fmt: skip
    assert rebuilt.code == 0, rebuilt.stderr
    assert "rebuild scheduled" in rebuilt.stderr
    assert rebuilt.json["current_build_id"] != build

    bad = orbital("apps", "update", "api", "--start-command", "uvicorn 'main:app")
    assert bad.code == 6
    assert "can't be split into words" in bad.error["message"]
    wrong = orbital("apps", "update", "gradio-demo", "--main-file", "app.py")
    assert wrong.code == 6
    assert "main_file does not apply to python apps" in wrong.error["message"]


def test_the_generated_command_serves_the_fastapi_fixture(orbital, tmp_path):
    """What the image runs: the stored command, split and with $PORT replaced
    exactly as the build does (orbital.schemas.start_command_argv), started
    from the repository root without a shell, answers on the port at the
    health path, with the platform's environment."""
    import os
    import subprocess
    import sys
    import time

    import httpx
    from conftest import ROOT
    from local_platform import free_port

    from orbital.schemas import start_command_argv

    created = orbital(
        "apps", "create", "fastapi-demo", "--type", "python", "--repo", "https://github.com/x/y",
        "--start-command", FASTAPI_COMMAND, "--health-path", "/healthz",
        "--secrets-file", "-", "--wait", "--timeout", "60s",
        input='API_KEY = "s3cr3t"\n',
    )  # fmt: skip
    assert created.code == 0, created.stderr
    app = created.json
    port = free_port()
    argv = start_command_argv(app["start_command"], port)
    assert argv[-2:] == ["--port", str(port)]
    secrets = tmp_path / "secrets.toml"
    secrets.write_text(orbital("secrets", "get", "fastapi-demo").stdout)
    env = {
        **os.environ,
        "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
        "PORT": str(port),
        "ORBITAL_SECRETS_FILE": str(secrets),
    }
    server = subprocess.Popen(argv, cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE)  # fmt: skip
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                health = httpx.get(f"http://127.0.0.1:{port}{app['health_path']}", timeout=2)
                break
            except httpx.TransportError:
                assert server.poll() is None, server.stderr.read().decode() if server.stderr else ""
                assert time.monotonic() < deadline, "the app never answered"
                time.sleep(0.2)
        assert health.status_code == 200 and health.json() == {"ok": True}
        index = httpx.get(f"http://127.0.0.1:{port}/", timeout=5).json()
        assert index["app"] == "orbital-e2e-python-fastapi"
        assert (index["port"], index["secret_keys"]) == (str(port), ["API_KEY"])
    finally:
        server.terminate()
        server.wait(timeout=10)


def test_the_local_platform_inspects_made_up_repositories(local_platform):
    """Repository inspection (issue #400) on the simulated git hosts
    (simulated_git.py), which the console's New app dialog calls in the
    browser tests and the documentation screenshots."""
    import httpx

    def inspect(repo_url: str, **extra) -> dict:
        r = httpx.post(
            f"{local_platform.url}/api/v1/repos/inspect",
            json={"repo_url": repo_url, **extra},
            timeout=10,
        )
        assert r.status_code == 200, r.text
        return r.json()

    forecast = inspect("https://github.com/acme/forecast")
    assert forecast["reachable"] and not forecast["needs_credential"]
    assert forecast["default_branch"] == "main" and forecast["detected_type"] == "streamlit"
    assert forecast["main_file_candidates"] == ["app.py"]
    assert forecast["dependency_file"] == "requirements.txt"
    assert inspect("https://github.com/acme/sales-dashboard")["main_file_candidates"] == [
        "dashboard.py"
    ]
    assert inspect("https://github.com/acme/handbook")["detected_type"] == "static"
    pricing = inspect("https://github.com/acme/pricing-api")
    assert pricing["detected_type"] == "python" and pricing["main_file_candidates"] == ["app.py"]
    internal = "https://gitlab.internal.example.com/finance/sales-dashboard"
    private = inspect(internal)
    assert not private["reachable"] and private["needs_credential"]
    assert private["error_code"] == "auth"
    assert inspect("https://github.com/acme/forecast", branch="missing-x")["error_code"] == "branch"
    assert inspect("https://git.invalid/acme/forecast")["error_code"] == "host"

    created = httpx.post(
        f"{local_platform.url}/api/v1/git-credentials",
        json={"name": "internal", "kind": "https_token", "host": "gitlab.internal.example.com",
              "token": "glpat-" + "x" * 20, "scope": "group", "owner_groups": ["x"]},
        timeout=10,
    )  # fmt: skip
    assert created.status_code == 201, created.text
    with_credential = inspect(internal, git_credential_id=created.json()["id"])
    assert with_credential["reachable"] and with_credential["needs_credential"]
    assert with_credential["detected_type"] == "streamlit"
