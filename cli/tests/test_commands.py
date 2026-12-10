"""Command behaviour against a scripted fake API."""

import json
import tomllib

import pytest
from conftest import make_app

from orbital_cli import __version__

APPS = "/api/v1/apps"
APP = f"{APPS}/a1b2c3d4e5f6"


@pytest.fixture
def one_app(api):
    api.on(
        "GET",
        APPS,
        [make_app(), make_app(id="ffffffffffff", slug="other", state="sleeping", tags=["ML"])],
    )
    return api


# -- global behaviour ----------------------------------------------------------------


def test_no_args_shows_help(cli):
    result = cli()
    assert "Usage: orbital" in result.output


def test_json_is_the_default_when_not_a_tty(cli, one_app):
    result = cli("apps", "list")
    assert result.exit_code == 0
    assert [a["slug"] for a in json.loads(result.stdout)] == ["demo", "other"]


def test_table_and_name_output(cli, one_app):
    table = cli("-o", "table", "apps", "list").stdout.splitlines()
    assert table[0].split() == ["SLUG", "TYPE", "STATE", "URL", "UPDATED"]
    assert table[1].startswith("demo")
    assert cli("-o", "name", "apps", "list").stdout == "demo\nother\n"


def test_output_from_env(cli, one_app):
    assert cli("apps", "list", env={"ORBITAL_OUTPUT": "name"}).stdout == "demo\nother\n"


def test_list_filters(cli, one_app):
    assert cli("-o", "name", "apps", "list", "--tag", "ml").stdout == "other\n"
    assert cli("-o", "name", "apps", "list", "--state", "running").stdout == "demo\n"


def test_errors_are_json_on_stderr_with_exit_code(cli, one_app):
    result = cli("apps", "get", "missing")
    assert result.exit_code == 4
    assert result.stdout == ""
    assert json.loads(result.stderr) == {
        "error": {"code": 4, "http_status": 404, "message": "app 'missing' not found"}
    }
    result = cli("-o", "table", "apps", "get", "missing")
    assert result.stderr.strip() == "error: app 'missing' not found"


def test_token_and_url_are_sent(cli, one_app):
    cli("--url", "https://orb.example", "apps", "list", env={"ORBITAL_TOKEN": "orbpat_x"})
    req = one_app.requests[0]
    assert str(req.url) == "https://orb.example/api/v1/apps"
    assert req.headers["Authorization"] == "Bearer orbpat_x"


def test_token_stdin(cli, one_app):
    cli("--token-stdin", "apps", "list", input="orbpat_piped\n")
    assert one_app.requests[0].headers["Authorization"] == "Bearer orbpat_piped"


def test_unknown_profile(cli):
    result = cli("--profile", "nope", "apps", "list")
    assert result.exit_code == 2
    assert "profile 'nope' not found" in result.stderr


def test_invalid_output_format(cli):
    result = cli("-o", "yaml", "apps", "list")
    assert result.exit_code == 2


# -- apps ----------------------------------------------------------------------------


def test_get_by_slug_or_id(cli, one_app):
    assert json.loads(cli("apps", "get", "demo").stdout)["id"] == "a1b2c3d4e5f6"
    assert json.loads(cli("apps", "get", "ffffffffffff").stdout)["slug"] == "other"
    table = cli("-o", "table", "status", "demo").stdout
    assert "state" in table and "running" in table


def test_create(cli, api):
    api.on(
        "POST",
        APPS,
        (201, make_app(state="created", pending_action="deploy", current_build_id=None)),
    )
    result = cli(
        "apps",
        "create",
        "demo",
        "--repo",
        "https://github.com/x/y",
        "--private",
        "--tag",
        "a",
        "--tag",
        "b",
        "--hibernate-after-seconds",
        "600",
    )
    assert result.exit_code == 0, result.output
    assert api.body("POST", APPS) == {
        "slug": "demo",
        "repo_url": "https://github.com/x/y",
        "app_type": "streamlit",
        "public": False,
        "tags": ["a", "b"],
        "hibernate_after_seconds": 600,
    }
    assert "created demo" in result.stderr


def test_create_with_storage(cli, api):
    api.on("POST", APPS, (201, make_app(state="created", storage_size="1Gi")))
    result = cli("apps", "create", "demo", "--repo", "r", "--storage-size", "1Gi")
    assert result.exit_code == 0, result.output
    assert api.body("POST", APPS)["storage_size"] == "1Gi"
    table = cli("-o", "table", "apps", "create", "demo", "--repo", "r", "--storage-size", "1Gi")
    assert "storage" in table.stdout and "1Gi" in table.stdout


def test_create_a_python_app(cli, api):
    command = "uvicorn main:app --host 0.0.0.0 --port $PORT"
    created = make_app(state="created", app_type="python", main_file=None,
                       start_command=command, health_path="/healthz")  # fmt: skip
    api.on("POST", APPS, (201, created))
    args = ("apps", "create", "demo", "--repo", "r", "--type", "python",
            "--start-command", command, "--health-path", "/healthz")  # fmt: skip
    result = cli(*args)
    assert result.exit_code == 0, result.output
    body = api.body("POST", APPS)
    assert (body["app_type"], body["start_command"], body["health_path"]) == (
        "python", command, "/healthz")  # fmt: skip
    table = cli("-o", "table", *args)
    assert "start command" in table.stdout and "--port $PORT" in table.stdout


def test_update_start_command_rebuilds(cli, one_app):
    one_app.on("PATCH", APP, make_app(app_type="python", start_command="gradio app.py",
                                      pending_action="deploy"))  # fmt: skip
    result = cli("apps", "update", "demo", "--start-command", "gradio app.py")
    assert result.exit_code == 0, result.output
    assert one_app.body("PATCH", APP) == {"start_command": "gradio app.py"}
    assert "rebuild scheduled" in result.stderr


def test_update_repo_rebuilds(cli, one_app):
    moved = "git@github.com:x/z.git"
    one_app.on("PATCH", APP, make_app(repo_url=moved, pending_action="deploy"))
    result = cli("apps", "update", "demo", "--repo", moved, "--no-git-credential")
    assert result.exit_code == 0, result.output
    assert one_app.body("PATCH", APP) == {"repo_url": moved, "git_credential_id": None}
    assert "rebuild scheduled" in result.stderr


def test_update_health_path_restarts(cli, one_app):
    one_app.on("PATCH", APP, make_app(app_type="python", health_path="/ok",
                                      restart_pending=True))  # fmt: skip
    result = cli("apps", "update", "demo", "--health-path", "/ok")
    assert result.exit_code == 0, result.output
    assert "restart scheduled" in result.stderr


def test_create_with_secrets_and_wait(cli, api, tmp_path):
    secrets = tmp_path / "s.toml"
    secrets.write_text('API_KEY = "x"\n')
    api.on(
        "POST",
        APPS,
        (201, make_app(state="created", pending_action="deploy", current_build_id=None)),
    )
    api.on(
        "GET",
        APP,
        make_app(state="building", current_build_id="b1"),
        make_app(state="running", current_build_id="b1"),
    )
    result = cli("apps", "create", "demo", "--repo", "r", "--secrets-file", str(secrets), "--wait")
    assert result.exit_code == 0, result.output
    assert api.body("POST", APPS)["secrets_toml"] == 'API_KEY = "x"\n'
    assert json.loads(result.stdout)["current_build_id"] == "b1"


def test_create_static_rejected_by_server(cli, api):
    api.on("POST", APPS, (422, {"detail": "main_file is only valid for streamlit apps"}))
    result = cli("apps", "create", "s", "--repo", "r", "--type", "static", "--main-file", "a.py")
    assert result.exit_code == 6


def test_clone(cli, one_app):
    clone_path = f"{APP}/clone"
    one_app.on("POST", clone_path, (201, make_app(id="cccccccccccc", slug="copy",
                                                  app_type="static", state="created")))  # fmt: skip
    result = cli("apps", "clone", "demo", "copy", "--type", "static", "--branch", "dev",
                 "--no-secrets", "--no-storage", "--tag", "staging")  # fmt: skip
    assert result.exit_code == 0, result.output
    assert one_app.body("POST", clone_path) == {
        "slug": "copy",
        "app_type": "static",
        "branch": "dev",
        "tags": ["staging"],
        "storage_size": None,
        "secrets_toml": None,
    }
    assert "cloned demo to copy" in result.stderr
    assert json.loads(result.stdout)["slug"] == "copy"


def test_clone_sends_only_what_is_given(cli, one_app, tmp_path):
    clone_path = f"{APP}/clone"
    one_app.on("POST", clone_path, (201, make_app(slug="copy", state="created")))
    assert cli("apps", "clone", "demo", "copy").exit_code == 0
    assert one_app.body("POST", clone_path) == {"slug": "copy"}
    secrets = tmp_path / "s.toml"
    secrets.write_text('K = "v"\n')
    args = ("--secrets-file", str(secrets), "--no-git-credential", "--repo", "https://h/x/y")
    assert cli("apps", "clone", "demo", "copy", *args).exit_code == 0
    assert one_app.body("POST", clone_path) == {
        "slug": "copy",
        "repo_url": "https://h/x/y",
        "secrets_toml": 'K = "v"\n',
        "git_credential_id": None,
    }


@pytest.mark.parametrize(
    "args",
    [
        ("--no-secrets", "--secrets-file", "-"),
        ("--no-storage", "--storage-size", "1Gi"),
        ("--no-git-credential", "--git-credential", "gh"),
    ],
)
def test_clone_exclusive_options(cli, one_app, args):
    assert cli("apps", "clone", "demo", "copy", *args).exit_code == 2


def test_update_requires_a_setting(cli, one_app):
    assert cli("apps", "update", "demo").exit_code == 2


def test_update_with_rebuild_waits(cli, one_app):
    one_app.on("PATCH", APP, make_app(branch="dev", pending_action="deploy"))
    one_app.on(
        "GET",
        APP,
        make_app(branch="dev", state="building", current_build_id="b2"),
        make_app(branch="dev", current_build_id="b2"),
    )
    result = cli("apps", "update", "demo", "--branch", "dev", "--wait")
    assert result.exit_code == 0, result.output
    assert one_app.body("PATCH", APP) == {"branch": "dev"}
    assert "rebuild scheduled" in result.stderr
    assert json.loads(result.stdout)["current_build_id"] == "b2"


def test_update_without_rebuild_does_not_wait(cli, one_app):
    one_app.on("PATCH", APP, make_app(public=False))
    result = cli("apps", "update", "demo", "--private", "--allowed-group", "g", "--wait")
    assert result.exit_code == 0
    assert one_app.body("PATCH", APP) == {"public": False, "allowed_groups": ["g"]}
    assert one_app.calls("GET", APP) == []


def test_update_storage_restarts_and_waits(cli, one_app):
    """Growing the volume restarts the app without a rebuild; --wait waits
    for the restart."""
    one_app.on("PATCH", APP, make_app(storage_size="2Gi", restart_pending=True))
    one_app.on(
        "GET",
        APP,
        make_app(storage_size="2Gi", restart_pending=True),
        make_app(storage_size="2Gi", state="deploying"),
        make_app(storage_size="2Gi"),
    )
    result = cli("apps", "update", "demo", "--storage-size", "2Gi", "--wait")
    assert result.exit_code == 0, result.output
    assert one_app.body("PATCH", APP) == {"storage_size": "2Gi"}
    assert "restart scheduled" in result.stderr
    assert json.loads(result.stdout)["state"] == "running"
    assert len(one_app.calls("GET", APP)) == 3


def test_update_storage_of_a_sleeping_app_does_not_wait(cli, one_app):
    """A sleeping app gets its volume when it wakes: nothing to wait for."""
    one_app.on("PATCH", APP, make_app(state="sleeping", storage_size="1Gi"))
    result = cli("apps", "update", "demo", "--storage-size", "1Gi", "--wait")
    assert result.exit_code == 0, result.output
    assert "scheduled" not in result.stderr
    assert one_app.calls("GET", APP) == []


def test_delete_names_the_volume(cli, api, monkeypatch):
    """The confirmation says the volume and its data go too."""
    from orbital_cli.state import State

    monkeypatch.setattr(State, "interactive", property(lambda self: True))
    api.on("GET", APPS, [make_app(storage_size="5Gi")])
    result = cli("apps", "delete", "demo", input="n\n")
    assert result.exit_code == 1
    assert "including its 5Gi volume and the data on it?" in result.stderr
    assert api.calls("DELETE", APP) == []


def test_delete_requires_yes_when_non_interactive(cli, one_app):
    result = cli("apps", "delete", "demo")
    assert result.exit_code == 2
    assert "--yes" in result.stderr
    assert one_app.calls("DELETE", APP) == []


def test_delete_and_wait(cli, one_app):
    one_app.on("DELETE", APP, (202, {"status": "deleting"}))
    one_app.on("GET", APP, make_app(state="deleting"), (404, {"detail": "app not found"}))
    result = cli("apps", "delete", "demo", "--yes", "--wait")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["state"] == "deleted"


def test_open_prints_url_when_non_interactive(cli, one_app):
    assert cli("apps", "open", "demo").stdout.strip() == "https://demo.apps.example.com"


# -- lifecycle -----------------------------------------------------------------------


def test_deploy_without_wait(cli, one_app):
    one_app.on("POST", f"{APP}/deploy", (202, {"status": "deploy scheduled"}))
    result = cli("deploy", "demo")
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {"status": "deploy scheduled"}


def test_deploy_conflict(cli, one_app):
    one_app.on("POST", f"{APP}/deploy", (409, {"detail": "a build is already in progress"}))
    result = cli("deploy", "demo")
    assert result.exit_code == 5
    assert "already in progress" in result.stderr


def test_deploy_wait_follow_success(cli, one_app):
    one_app.on("POST", f"{APP}/deploy", (202, {"status": "deploy scheduled"}))
    one_app.on(
        "GET",
        APP,
        make_app(pending_action="deploy"),
        make_app(state="building", current_build_id="b2"),
        make_app(state="running", current_build_id="b2"),
    )
    one_app.on("GET", f"{APP}/builds/b2/logs", "#1 resolving\n", "#1 resolving\n#2 done\n")
    result = cli("deploy", "demo", "--follow", "--timeout", "2m")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["state"] == "running"  # only the final state on stdout
    assert "#2 done" in result.stderr


def test_deploy_wait_failure_exit_8(cli, one_app):
    one_app.on("POST", f"{APP}/deploy", (202, {"status": "deploy scheduled"}))
    one_app.on("GET", APP, make_app(state="build_failed", current_build_id="b2", error="boom"))
    one_app.on("GET", f"{APP}/builds/b2/logs", "Traceback: boom\n")
    result = cli("deploy", "demo", "--wait")
    assert result.exit_code == 8
    assert "Traceback: boom" in result.stderr
    assert json.loads(result.stderr.strip().splitlines()[-1])["error"]["code"] == 8


def test_deploy_wait_timeout_exit_7(cli, one_app):
    one_app.on("POST", f"{APP}/deploy", (202, {"status": "deploy scheduled"}))
    one_app.on("GET", APP, make_app(state="building", current_build_id="b2"))
    result = cli("deploy", "demo", "--wait", "--timeout", "30s")
    assert result.exit_code == 7


def test_invalid_timeout(cli, one_app):
    assert cli("deploy", "demo", "--wait", "--timeout", "soon").exit_code == 2


def test_deploy_a_commit(cli, one_app):
    one_app.on("POST", f"{APP}/deploy", (202, {"status": "deploy of commit abc scheduled"}))
    sha = "ab" * 20
    assert cli("deploy", "demo", "--commit", sha).exit_code == 0
    assert one_app.body("POST", f"{APP}/deploy") == {"commit": sha}
    # without --commit: no body (the branch head; unpins)
    assert cli("deploy", "demo").exit_code == 0
    assert one_app.calls("POST", f"{APP}/deploy")[-1].content == b""


ROLLBACK_BUILDS = [
    {"id": "b1", "phase": "succeeded", "redeployable": False},
    {"id": "b2", "phase": "succeeded", "redeployable": True},
    {"id": "b3", "phase": "failed", "redeployable": False},
    {"id": "b4", "phase": "succeeded", "redeployable": True},
    {"id": "b5", "phase": "failed", "redeployable": False},
]


@pytest.mark.parametrize(
    ("current", "expected"),
    [("b4", "b2"), ("b5", "b4"), ("b3", "b2"), (None, "b4"), ("gone", "b4")],
)
def test_rollback_defaults_to_the_succeeded_build_before_the_current_one(current, expected):
    from orbital_cli.commands.apps import previous_build

    assert previous_build(ROLLBACK_BUILDS, current)["id"] == expected


def test_rollback_with_nothing_to_roll_back_to(cli, api):
    api.on("GET", APPS, [make_app(current_build_id="b2")])
    api.on("GET", f"{APP}/builds", ROLLBACK_BUILDS[:2])  # b1 is no longer redeployable
    result = cli("rollback", "demo")
    assert result.exit_code == 4
    assert "no earlier build to roll back to" in result.stderr
    assert api.calls("POST", f"{APP}/rollback") == []


def test_rollback_wait(cli, one_app):
    one_app.on("GET", f"{APP}/builds", ROLLBACK_BUILDS)
    one_app.on("POST", f"{APP}/rollback", (202, {"status": "rollback to build b4 scheduled"}))
    one_app.on(
        "GET",
        APP,
        make_app(pending_action="rollback", current_build_id="b4", pinned_commit="a" * 40),
        make_app(state="deploying", current_build_id="b4", pinned_commit="a" * 40),
        make_app(current_build_id="b4", pinned_commit="a" * 40),
    )
    result = cli("rollback", "demo", "--wait")
    assert result.exit_code == 0, result.output
    # the current build (build000001) isn't listed: the latest redeployable one
    assert one_app.body("POST", f"{APP}/rollback") == {"build_id": "b4"}
    assert json.loads(result.stdout)["pinned_commit"] == "a" * 40


def test_rollback_wait_failure_and_replacement(cli, one_app):
    one_app.on("POST", f"{APP}/rollback", (202, {"status": "rollback to build b2 scheduled"}))
    one_app.on(
        "GET", APP, make_app(state="deploy_failed", current_build_id="b2", error="ImagePullBackOff")
    )
    result = cli("rollback", "demo", "b2", "--wait")
    assert result.exit_code == 8
    assert "ImagePullBackOff" in result.stderr
    assert one_app.calls("GET", f"{APP}/builds") == []  # a build named: no lookup

    one_app.routes[("GET", APP)].clear()
    one_app.on("GET", APP, make_app(state="building", current_build_id="b9"))
    result = cli("rollback", "demo", "b2", "--wait")
    assert result.exit_code == 8
    assert "another deploy or rollback replaced it" in result.stderr


def test_rollback_refused(cli, one_app):
    one_app.on("POST", f"{APP}/rollback", (409, {"detail": "a build is in progress"}))
    result = cli("rollback", "demo", "b2")
    assert result.exit_code == 5
    assert "a build is in progress" in result.stderr


def test_reboot_and_wake(cli, one_app):
    one_app.on("POST", f"{APP}/reboot", (202, {"status": "reboot scheduled"}))
    one_app.on("GET", APP, make_app(pending_action="reboot"), make_app())
    assert cli("reboot", "demo", "--wait").exit_code == 0

    one_app.on("POST", "/api/v1/apps/ffffffffffff/wake", (202, {"status": "waking"}))
    result = cli("wake", "other")
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {"status": "waking"}

    one_app.on("POST", f"{APP}/wake", (409, {"detail": "app is not sleeping (state=running)"}))
    assert cli("wake", "demo").exit_code == 5


def test_wait_command(cli, one_app):
    one_app.on("GET", APP, make_app(state="building"), make_app())
    assert cli("wait", "demo").exit_code == 0


# -- logs, builds --------------------------------------------------------------------


def test_logs(cli, one_app):
    one_app.on("GET", f"{APP}/logs", "hello\nworld")
    result = cli("logs", "demo", "--tail", "10")
    assert result.stdout == "hello\nworld\n"
    assert one_app.calls("GET", f"{APP}/logs")[0].url.params["tail"] == "10"
    result = cli("logs", "demo", "-f")
    assert result.stdout == "hello\nworld"
    assert one_app.calls("GET", f"{APP}/logs")[-1].url.params["follow"] == "true"


BUILDS = [
    {
        "id": "b1",
        "app_id": "a",
        "commit_sha": "aaaaaaaaaaaaaaaa",
        "image": None,
        "phase": "succeeded",
        "error": None,
        "created_at": "2026-11-28T09:00:00Z",
        "finished_at": "2026-11-28T09:02:00Z",
    },
    {
        "id": "b2",
        "app_id": "a",
        "commit_sha": "bbbbbbbbbbbbbbbb",
        "image": None,
        "phase": "failed",
        "error": "pip failed\nmore",
        "created_at": "2026-11-28T10:00:00Z",
        "finished_at": None,
    },
]


def test_builds_list_newest_first(cli, one_app):
    one_app.on("GET", f"{APP}/builds", BUILDS)
    assert cli("-o", "name", "builds", "list", "demo").stdout == "b2\nb1\n"
    table = cli("-o", "table", "builds", "list", "demo").stdout
    assert "bbbbbbbbbb " in table and "pip failed" in table and "more" not in table


def test_builds_logs_defaults_to_latest(cli, one_app):
    one_app.on("GET", f"{APP}/builds", BUILDS)
    one_app.on("GET", f"{APP}/builds/b2/logs", "the log")
    assert cli("builds", "logs", "demo").stdout == "the log\n"


def test_builds_logs_no_builds(cli, one_app):
    one_app.on("GET", f"{APP}/builds", [])
    assert cli("builds", "logs", "demo").exit_code == 4


def test_builds_logs_follow_until_failed(cli, one_app):
    running = [{**BUILDS[1], "phase": "running"}]
    one_app.on("GET", f"{APP}/builds", running, running, BUILDS)
    one_app.on("GET", f"{APP}/builds/b2/logs", "a\n", "a\nb\n", "a\nb\nERROR\n")
    result = cli("builds", "logs", "demo", "b2", "-f")
    assert result.exit_code == 8
    assert result.stderr.count("a\n") == 1 and "ERROR" in result.stderr


# -- secrets -------------------------------------------------------------------------


def test_secrets_get(cli, one_app):
    one_app.on("GET", f"{APP}/secrets", 'K = "v"\n')
    assert cli("secrets", "get", "demo").stdout == 'K = "v"\n'


def test_secrets_set_from_stdin(cli, one_app):
    one_app.on("PUT", f"{APP}/secrets", (202, {"status": "secrets updated; app will restart"}))
    result = cli("secrets", "set", "demo", "-f", "-", input='K = "v"\n')
    assert result.exit_code == 0, result.output
    assert one_app.body("PUT", f"{APP}/secrets") == {"secrets_toml": 'K = "v"\n'}


def test_secrets_set_wait_blocks_until_restarted(cli, one_app):
    one_app.on("PUT", f"{APP}/secrets", (202, {"status": "secrets updated; app will restart"}))
    one_app.on("GET", APP, make_app(restart_pending=True), make_app(state="deploying"), make_app())
    result = cli("secrets", "set", "demo", "-f", "-", "--wait", input='K = "v"\n')
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["state"] == "running"


def test_secrets_set_wait_fails_when_the_restart_fails(cli, one_app):
    one_app.on("PUT", f"{APP}/secrets", (202, {"status": "secrets updated; app will restart"}))
    one_app.on("GET", APP, make_app(restart_pending=True), make_app(state="deploy_failed"))
    one_app.on("GET", f"{APP}/builds/build000001/logs", "log")
    result = cli("secrets", "set", "demo", "-f", "-", "--wait", input='K = "v"\n')
    assert result.exit_code == 8, result.output


def test_secrets_set_invalid_toml_is_not_sent_or_echoed(cli, one_app):
    result = cli("secrets", "set", "demo", "-f", "-", input="PASSWORD = hunter2\n")
    assert result.exit_code == 2
    assert "hunter2" not in result.stderr
    assert one_app.calls("PUT", f"{APP}/secrets") == []


def test_secrets_set_missing_file(cli, one_app, tmp_path):
    assert cli("secrets", "set", "demo", "-f", str(tmp_path / "nope")).exit_code == 2


# -- metrics, analytics, scans ---------------------------------------------------------


def test_metrics_table(cli, one_app):
    one_app.on(
        "GET",
        f"{APP}/metrics",
        {
            "available": True,
            "limits": {"cpu": 1.0, "mem": 1073741824},
            "current": {"t": 0, "cpu": 0.25, "mem": 268435456},
            "series": [],
            "restarts": {"count": 2, "last_reason": "OOMKilled", "last_at": "2026-11-28T10:00:00Z"},
        },
    )
    out = cli("-o", "table", "metrics", "demo").stdout
    assert "0.250 cores / 1.000 cores" in out
    assert "256 MiB / 1024 MiB" in out
    assert "OOMKilled" in out


def test_metrics_unavailable(cli, one_app):
    one_app.on(
        "GET",
        f"{APP}/metrics",
        {
            "available": False,
            "limits": {"cpu": 1, "mem": 1},
            "current": None,
            "series": [],
            "restarts": None,
        },
    )
    result = cli("-o", "table", "metrics", "demo")
    assert "No metrics yet" in result.stderr
    assert json.loads(cli("metrics", "demo").stdout)["available"] is False


def test_analytics(cli, one_app):
    one_app.on(
        "GET",
        f"{APP}/analytics",
        {
            "total_views": 42,
            "unique_viewers_1d": 1,
            "unique_viewers_7d": 5,
            "unique_viewers_30d": 9,
            "last_viewed_at": None,
            "daily": [],
            "viewers": [],
        },
    )
    assert "42" in cli("-o", "table", "analytics", "demo").stdout


def _scan(sid, status="succeeded", **counts):
    return {
        "id": sid,
        "app_id": "a",
        "build_id": "b1",
        "image": "img",
        "status": status,
        "trivy_version": "0.60",
        "critical_count": 0,
        "high_count": 0,
        "medium_count": 0,
        "low_count": 0,
        "unknown_count": 0,
        "error": None,
        "created_at": "2026-11-28T10:00:00Z",
        "finished_at": None,
        **counts,
    }


def test_scans_list_and_show(cli, one_app):
    one_app.on("GET", f"{APP}/scans", [_scan("s2", high_count=1), _scan("s1")])
    one_app.on(
        "GET",
        f"{APP}/scans/s2/vulnerabilities",
        [
            {
                "vuln_id": "CVE-2",
                "pkg_name": "b",
                "installed_version": "1",
                "fixed_version": None,
                "severity": "low",
                "title": None,
                "target": None,
            },
            {
                "vuln_id": "CVE-1",
                "pkg_name": "a",
                "installed_version": "1",
                "fixed_version": "2",
                "severity": "high",
                "title": "bad",
                "target": None,
            },
        ],
    )
    assert cli("-o", "name", "scans", "list", "demo").stdout == "s2\ns1\n"
    assert cli("-o", "name", "scans", "show", "demo").stdout == "CVE-1\nCVE-2\n"
    assert cli("-o", "name", "scans", "show", "demo", "--severity", "high").stdout == "CVE-1\n"


def test_scans_show_no_scans(cli, one_app):
    one_app.on("GET", f"{APP}/scans", [])
    assert cli("scans", "show", "demo").exit_code == 4


def test_scans_run_fail_on(cli, one_app):
    one_app.on(
        "GET",
        f"{APP}/scans",
        [_scan("s1")],
        [_scan("s1")],
        [_scan("s2", "succeeded", critical_count=1)],
    )
    one_app.on("POST", f"{APP}/scan", (202, {"status": "scan scheduled"}))
    result = cli("scans", "run", "demo", "--fail-on", "high")
    assert result.exit_code == 8
    assert "1 vulnerability at or above high" in result.stderr
    assert json.loads(result.stdout)["id"] == "s2"


def test_scans_run_passes_gate(cli, one_app):
    one_app.on("GET", f"{APP}/scans", [], [_scan("s1", low_count=3)])
    one_app.on("POST", f"{APP}/scan", (202, {"status": "scan scheduled"}))
    assert cli("scans", "run", "demo", "--fail-on", "high").exit_code == 0


def test_scans_run_no_wait(cli, one_app):
    one_app.on("GET", f"{APP}/scans", [])
    one_app.on("POST", f"{APP}/scan", (409, {"detail": "app has no deployed image yet"}))
    assert cli("scans", "run", "demo").exit_code == 5


# -- tokens, admin -------------------------------------------------------------------


def test_tokens(cli, api):
    api.on(
        "GET",
        "/api/v1/me/tokens",
        [
            {
                "id": "t1",
                "name": "ci",
                "created_at": "2026-11-01",
                "expires_at": "2026-12-01T00:00:00Z",
                "last_used_at": None,
                "revoked_at": None,
            }
        ],
    )
    assert "ci" in cli("-o", "table", "tokens", "list").stdout

    api.on(
        "POST",
        "/api/v1/me/tokens",
        (
            201,
            {
                "id": "t2",
                "name": "gh",
                "token": "orbpat_new",
                "created_at": "x",
                "expires_at": "2026-12-28T00",
            },
        ),
    )
    result = cli("-o", "table", "tokens", "create", "gh", "--ttl-days", "30")
    assert result.stdout == "orbpat_new\n"  # only the secret on stdout: pipeable
    assert "won't be shown again" in result.stderr
    assert api.body("POST", "/api/v1/me/tokens") == {"name": "gh", "ttl_days": 30}

    assert cli("tokens", "revoke", "t2").exit_code == 2
    api.on("DELETE", "/api/v1/me/tokens/t2", (202, {"status": "revoked"}))
    assert cli("tokens", "revoke", "t2", "--yes").exit_code == 0


def test_admin(cli, api):
    api.on(
        "GET",
        "/api/v1/admin/overview",
        {
            "totals": {"app_count": 1, "running_count": 1, "cpu": 0.5, "mem": 2**30},
            "apps": [
                {
                    **make_app(),
                    "cpu": 0.5,
                    "mem": 2**29,
                    "restarts": 0,
                    "cpu_series": [],
                    "mem_series": [],
                }
            ],
        },
    )
    result = cli("-o", "table", "admin", "overview")
    assert "1 apps, 1 running" in result.stderr and "demo" in result.stdout
    assert cli("-o", "name", "admin", "overview").stdout == "demo\n"

    api.on(
        "GET",
        "/api/v1/admin/activity",
        [
            {
                "id": "e",
                "slug": "demo",
                "text": "created",
                "level": "info",
                "actor": "me",
                "created_at": "2026-11-28T10:00:00Z",
            }
        ],
    )
    assert "created" in cli("-o", "table", "admin", "activity", "--limit", "5").stdout
    assert api.calls("GET", "/api/v1/admin/activity")[0].url.params["limit"] == "5"

    api.on("GET", "/api/v1/admin/logs", "cp log")
    assert cli("admin", "logs").stdout == "cp log\n"

    api.on("GET", "/api/v1/admin/scans", (403, {"detail": "admin role required"}))
    assert cli("admin", "scans").exit_code == 3


# -- auth ------------------------------------------------------------------------------

ME = {
    "authenticated": True,
    "auth_enabled": True,
    "email": "alice@example.com",
    "groups": ["devs"],
    "role": "creator",
    "can_create": True,
    "can_publish": True,
}


def test_login_stores_token(cli, api, isolated_env):
    api.on("GET", "/api/v1/me", ME)
    result = cli(
        "--url",
        "https://orb.example",
        "--profile",
        "prod",
        "-o",
        "table",
        "login",
        "--token-stdin",
        input="orbpat_abc\n",
    )
    assert result.exit_code == 0, result.output
    assert "Logged in as alice@example.com (creator)" in result.stderr
    assert api.requests[0].headers["Authorization"] == "Bearer orbpat_abc"
    data = tomllib.loads(isolated_env.read_text())
    assert data["profiles"]["prod"] == {"url": "https://orb.example", "token": "orbpat_abc"}

    # later commands use the stored profile
    api.on("GET", APPS, [])
    cli("apps", "list")
    assert api.requests[-1].headers["Authorization"] == "Bearer orbpat_abc"
    assert str(api.requests[-1].url).startswith("https://orb.example/")

    assert cli("logout").exit_code == 0
    assert "token" not in tomllib.loads(isolated_env.read_text())["profiles"]["prod"]


def test_login_bad_token_is_not_saved(cli, api, isolated_env):
    api.on("GET", "/api/v1/me", (401, {"detail": "invalid or expired token"}))
    result = cli("login", "--token-stdin", input="orbpat_bad\n")
    assert result.exit_code == 3
    assert not isolated_env.exists()


def test_login_needs_a_terminal_or_stdin(cli):
    assert cli("login").exit_code == 2


def test_login_rejects_global_token_stdin(cli):
    assert cli("--token-stdin", "login", input="x\n").exit_code == 2


def test_login_auth_disabled_platform(cli, api, isolated_env):
    api.on("GET", "/api/v1/me", {**ME, "auth_enabled": False, "role": "admin"})
    result = cli("-o", "table", "login", "--token-stdin", input="\n")
    assert result.exit_code == 0
    assert "auth disabled" in result.stderr
    assert "token" not in tomllib.loads(isolated_env.read_text())["profiles"]["default"]


def test_whoami(cli, api):
    api.on("GET", "/api/v1/me", ME)
    assert json.loads(cli("whoami").stdout)["email"] == "alice@example.com"
    assert "creator" in cli("-o", "table", "whoami").stdout


# -- misc ------------------------------------------------------------------------------


def test_version_and_health(cli, api):
    api.on("GET", "/healthz", {"status": "ok", "version": "0.1.0"})
    result = cli("version")
    assert json.loads(result.stdout) == {
        "cli": __version__,
        "platform": "0.1.0",
        "match": False,
        "url": "http://localhost:8000",
    }
    assert "warning: this CLI is" in result.stderr and "orbital-client==0.1.*" in result.stderr
    assert "ok" in cli("-o", "table", "health").stdout


def test_version_when_unreachable(cli, api):
    api.on("GET", "/healthz", (503, {"detail": "down"}))
    assert "unreachable" in cli("-o", "table", "version").stdout
    assert cli("health").exit_code == 1


def test_completion(cli):
    result = cli("completion", "bash")
    assert result.exit_code == 0
    assert "_ORBITAL_COMPLETE" in result.stdout


def test_version_flag(cli):
    result = cli("--version")
    assert result.exit_code == 0
    assert result.stdout == f"orbital-client {__version__}\n"


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["apps", "list", "-o", "name"], ["-o", "name", "apps", "list"]),
        (["apps", "list", "--output=name", "-q"], ["--output=name", "-q", "apps", "list"]),
        (["apps", "list", "-oname"], ["-oname", "apps", "list"]),
        (["--url", "u", "logs", "x", "-f", "-v"], ["--url", "u", "-v", "logs", "x", "-f"]),
        (["login", "--token-stdin"], ["login", "--token-stdin"]),  # login's own flag
        (["apps", "get", "--", "-o"], ["apps", "get", "--", "-o"]),
    ],
)
def test_hoist_global_options(args, expected):
    from orbital_cli.main import hoist_global_options

    assert hoist_global_options(args) == expected


def test_global_options_after_the_subcommand(cli, one_app):
    assert cli("apps", "list", "-o", "name").stdout == "demo\nother\n"
    result = cli("apps", "get", "missing", "-o", "table")
    assert result.stderr.strip() == "error: app 'missing' not found"


def test_builds_list_shows_the_commit_message_and_trigger(cli, one_app):
    """issue #399; servers before it send neither (BUILDS above)."""
    long = "Read the sales figures from the warehouse instead of the CSV export"
    builds = [
        {**BUILDS[0], "commit_message": "Add the forecast page", "trigger": "create"},
        {**BUILDS[1], "commit_message": long, "commit_author": "Ada", "trigger": "webhook"},
    ]
    one_app.on("GET", f"{APP}/builds", builds)
    table = cli("-o", "table", "builds", "list", "demo").stdout
    assert "MESSAGE" in table and "TRIGGER" in table
    assert "Add the forecast page" in table and "create" in table and "webhook" in table
    assert long[:47] + "..." in table and long not in table


def test_apps_get_says_what_is_deployed_and_the_last_webhook(cli, api):
    app = make_app(
        current_commit="f2777fb0a1" + "0" * 30,
        deployed_at="2026-11-28T10:00:00Z",
        last_webhook={"at": "2026-11-28T10:00:00Z", "outcome": "accepted",
                      "commit": "f2777fb0a1" + "0" * 30},
        last_poll_error="fatal: repository not found",
    )  # fmt: skip
    api.on("GET", APPS, [app])
    table = cli("-o", "table", "apps", "get", "demo").stdout
    assert "deployed" in table and "f2777fb0a1 (" in table and "f2777fb0a10" not in table
    assert "accepted f2777fb0a1 (" in table
    assert "fatal: repository not found" in table


def test_apps_get_shows_a_delivery_without_a_commit(cli, api):
    """A generic sender's, or a refused signature's."""
    last = {"at": "2026-11-28T10:00:00Z", "outcome": "bad_signature", "commit": None}
    api.on("GET", APPS, [make_app(last_webhook=last)])
    table = cli("-o", "table", "apps", "get", "demo").stdout
    assert "last delivery   bad_signature (" in table


def test_apps_get_from_a_server_before_deploy_metadata(cli, one_app):
    table = cli("-o", "table", "apps", "get", "demo").stdout
    assert "f2777" not in table and "accepted" not in table
