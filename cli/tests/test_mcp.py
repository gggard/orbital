"""`orbital mcp`: the tools, through a real MCP client connected in-process,
against the fake API (conftest.FakeApi). The guardrails the server enforces
(docs/proposals/AGENT-SUPPORT.md §4-5) each have a test here."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import anyio
import pytest
from conftest import make_app
from mcp import Client as McpClient

from orbital_cli import mcpserver
from orbital_cli.client import Client
from orbital_cli.mcpserver import build_server, tool_names
from orbital_cli.versioncheck import VersionCheck

URL = "http://orbital.test"
APPS = "/api/v1/apps"
APP = make_app()
APP_PATH = f"{APPS}/{APP['id']}"
SNAPSHOT = Path(__file__).parent / "snapshots" / "mcp_tools.json"
MANIFEST = """
slug = "demo"
repo_url = "https://github.com/x/y"
branch = "main"
app_type = "streamlit"
main_file = "streamlit_app.py"
public = false
"""
COMMIT = "a" * 40


def server(**options: Any) -> Any:
    versions = options.pop("versions", VersionCheck("0.6.0", "0.6.0"))
    return build_server(Client(URL, "orbpat_x"), versions, **options)


def call(name: str, arguments: dict | None = None, **options: Any) -> tuple[bool, Any]:
    """(is_error, the tool's result: its JSON, or the error's JSON)."""

    async def run() -> Any:
        async with McpClient(server(**options)) as client:
            return await client.call_tool(name, arguments or {})

    result = anyio.run(run)
    text = result.content[0].text if result.content else ""
    if result.is_error:
        return True, json.loads(text.split(": ", 1)[1]) if text.startswith("Error") else text
    return False, json.loads(text)


def ok(name: str, arguments: dict | None = None, **options: Any) -> Any:
    is_error, value = call(name, arguments, **options)
    assert not is_error, value
    return value


def refused(name: str, arguments: dict | None = None, **options: Any) -> dict:
    is_error, value = call(name, arguments, **options)
    assert is_error, value
    return value["error"]


@pytest.fixture
def platform(api):
    """An app `demo` (APP), visible and running."""
    api.on("GET", APPS, [APP])
    api.on("GET", APP_PATH, APP)
    return api


# -- the server ------------------------------------------------------------------------


def _tool_listing(**options: Any) -> list[dict]:
    async def run() -> Any:
        async with McpClient(server(**options)) as client:
            return (await client.list_tools()).tools

    return [
        {
            "name": t.name,
            "description": t.description,
            "annotations": t.annotations.model_dump(exclude_none=True) if t.annotations else {},
            "input_schema": t.input_schema,
        }
        for t in anyio.run(run)
    ]


def test_tools_are_a_reviewed_contract():
    """The tools' names, hints and arguments are what agents depend on: a
    change shows up here. Regenerate with ORBITAL_UPDATE_SNAPSHOTS=1."""
    listing = _tool_listing(allow_delete=True)
    if os.environ.get("ORBITAL_UPDATE_SNAPSHOTS") == "1":
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(json.dumps(listing, indent=2, sort_keys=True) + "\n")
    assert listing == json.loads(SNAPSHOT.read_text())


@pytest.mark.parametrize(
    ("options", "has_write", "has_delete"),
    [({}, True, False), ({"read_only": True}, False, False), ({"allow_delete": True}, True, True)],
)
def test_which_tools_are_served(options, has_write, has_delete):
    names = {t["name"] for t in _tool_listing(**options)}
    assert names == set(tool_names(**options))
    assert "orbital_get_app" in names and "orbital_wait" in names
    assert ("orbital_deploy" in names) is has_write
    assert ("orbital_set_secrets" in names) is has_write
    assert ("orbital_delete_app" in names) is has_delete


def test_read_only_and_delete_never_together():
    assert "orbital_delete_app" not in tool_names(read_only=True, allow_delete=True)


def test_read_tools_say_so():
    for tool in _tool_listing(allow_delete=True):
        writes = tool["name"] in tool_names(allow_delete=True) and tool["name"] not in tool_names(
            read_only=True
        )
        assert tool["annotations"]["read_only_hint"] is not writes, tool["name"]


def test_no_tool_takes_a_secret_or_reads_one():
    for tool in _tool_listing(allow_delete=True):
        arguments = set(tool["input_schema"].get("properties", {}))
        assert not arguments & {"token", "secrets", "secrets_toml", "password", "private_key"}
        assert "secrets" not in tool["name"] or tool["name"] == "orbital_set_secrets"


def test_instructions():
    async def run(**options: Any) -> str:
        async with McpClient(server(**options)) as client:
            return client.instructions or ""

    text = anyio.run(run)
    assert "orbital_plan_manifest" in text and "plan_id" in text
    for name in {w.strip(".,:();") for w in text.split() if w.startswith("orbital_")}:
        assert name in tool_names(allow_delete=True), name
    assert "read-only" in anyio.run(lambda: run(read_only=True))
    mismatch = anyio.run(lambda: run(versions=VersionCheck("0.6.0", "0.7.1")))
    assert "Versions: warning" in mismatch and "0.7.1" in mismatch
    assert "Versions" not in text


def test_platform_errors_are_tool_errors_with_a_next_step(api):
    api.on("GET", APPS, (401, {"detail": "invalid token"}))
    error = refused("orbital_list_apps")
    assert error["code"] == 3 and error["http_status"] == 401
    assert "token" in error["next"]


def test_unknown_app(platform):
    error = refused("orbital_get_app", {"app": "nope"})
    assert error["code"] == 4 and "orbital_list_apps" in error["next"]


# -- read tools -------------------------------------------------------------------------


def test_whoami_has_the_version_check(api):
    api.on("GET", "/api/v1/me", {"email": "a@b", "role": "creator", "groups": []})
    me = ok("orbital_whoami")
    assert me["role"] == "creator"
    assert me["version_check"] == {"cli": "0.6.0", "platform": "0.6.0", "match": True}


def test_platform(api):
    api.on("GET", "/api/v1/platform", {"python_versions": ["3.12"]})
    assert ok("orbital_platform") == {"python_versions": ["3.12"]}


def test_list_apps_is_compact_and_filters(api):
    other = make_app(id="b2", slug="other", state="build_failed", tags=["team:x"])
    api.on("GET", APPS, [APP, other])
    rows = ok("orbital_list_apps")["apps"]
    assert [r["slug"] for r in rows] == ["demo", "other"]
    assert set(rows[0]) == {"slug", "app_type", "state", "url", "pinned_commit", "error", "tags"}
    assert [r["slug"] for r in ok("orbital_list_apps", {"state": "build_failed"})["apps"]] == [
        "other"
    ]
    assert [r["slug"] for r in ok("orbital_list_apps", {"tag": "team:x"})["apps"]] == ["other"]


def test_get_app_by_slug(platform):
    assert ok("orbital_get_app", {"app": "demo"})["id"] == APP["id"]


def test_list_builds_newest_first(platform):
    platform.on("GET", f"{APP_PATH}/builds", [{"id": "b1"}, {"id": "b2"}])
    builds = ok("orbital_list_builds", {"app": "demo"})["builds"]
    assert [b["id"] for b in builds] == ["b2", "b1"]


def test_build_log_of_the_latest_build(platform):
    platform.on("GET", f"{APP_PATH}/builds", [{"id": "b1"}, {"id": "b2"}])
    platform.on("GET", f"{APP_PATH}/builds/b2/logs", "\n".join(f"line {i}" for i in range(300)))
    log = ok("orbital_build_log", {"app": "demo", "lines": 3})
    assert log == {"app": "demo", "build": "b2", "lines": ["line 297", "line 298", "line 299"]}


def test_build_log_of_a_given_build_and_none(platform):
    platform.on("GET", f"{APP_PATH}/builds/b1/logs", "[no logs available]\n")
    assert ok("orbital_build_log", {"app": "demo", "build": "b1"})["lines"] == []
    platform.on("GET", f"{APP_PATH}/builds", [])
    assert refused("orbital_build_log", {"app": "demo"})["code"] == 4


def test_runtime_log_asks_for_the_tail(platform):
    platform.on("GET", f"{APP_PATH}/logs", "Traceback\nModuleNotFoundError: pandas\n")
    log = ok("orbital_runtime_log", {"app": "demo", "lines": 50000})
    assert log["lines"][-1] == "ModuleNotFoundError: pandas"
    assert platform.calls("GET", f"{APP_PATH}/logs")[0].url.params["tail"] == "2000"


def test_metrics(platform):
    platform.on("GET", f"{APP_PATH}/metrics", {"available": True, "restarts": 3})
    assert ok("orbital_metrics", {"app": "demo"})["restarts"] == 3


def test_inspect_repo_names_the_credential(api):
    api.on("GET", "/api/v1/git-credentials", [{"id": "c1", "name": "gh"}])
    api.on("POST", "/api/v1/repos/inspect", {"reachable": True})
    result = ok("orbital_inspect_repo", {"repo_url": "https://h/o/r", "git_credential": "gh"})
    assert result == {"reachable": True}
    assert api.body("POST", "/api/v1/repos/inspect") == {
        "repo_url": "https://h/o/r",
        "git_credential_id": "c1",
    }
    ok("orbital_inspect_repo", {"repo_url": "https://h/o/r", "branch": "dev"})
    assert api.body("POST", "/api/v1/repos/inspect") == {
        "repo_url": "https://h/o/r",
        "branch": "dev",
    }


def test_list_credentials(api):
    api.on("GET", "/api/v1/git-credentials", [{"name": "gh", "host": "github.com"}])
    assert ok("orbital_list_credentials") == {"credentials": [{"name": "gh", "host": "github.com"}]}


def test_scan_findings_by_severity(platform):
    platform.on("GET", f"{APP_PATH}/scans", [{"id": "s2"}, {"id": "s1"}])
    platform.on(
        "GET",
        f"{APP_PATH}/scans/s2/vulnerabilities",
        [{"vuln_id": "L", "severity": "low"}, {"vuln_id": "C", "severity": "critical"}],
    )
    found = ok("orbital_scan_findings", {"app": "demo"})
    assert [v["vuln_id"] for v in found["vulnerabilities"]] == ["C", "L"]
    high = ok("orbital_scan_findings", {"app": "demo", "min_severity": "high"})
    assert [v["vuln_id"] for v in high["vulnerabilities"]] == ["C"]
    assert refused("orbital_scan_findings", {"app": "demo", "min_severity": "bad"})["code"] == 2


def test_scan_findings_without_scans(platform):
    platform.on("GET", f"{APP_PATH}/scans", [])
    assert refused("orbital_scan_findings", {"app": "demo"})["code"] == 4


# -- plan, then apply ------------------------------------------------------------------


def test_plan_of_a_new_app(api):
    api.on("GET", APPS, [])
    plan = ok("orbital_plan_manifest", {"manifest_toml": MANIFEST})
    assert plan["action"] == "create" and len(plan["plan_id"]) == 16
    assert api.calls("POST", APPS) == []  # nothing changed


def test_plan_from_a_path(platform, tmp_path):
    path = tmp_path / "orbital.toml"
    path.write_text(MANIFEST)
    plan = ok("orbital_plan_manifest", {"path": str(path)})
    assert plan["action"] == "update" and set(plan["changes"]) == {"public"}
    assert refused("orbital_plan_manifest", {"path": str(tmp_path / "nope.toml")})["code"] == 2


@pytest.mark.parametrize("arguments", [{}, {"manifest_toml": MANIFEST, "path": "orbital.toml"}])
def test_plan_takes_text_or_path(api, arguments):
    assert "not both" in refused("orbital_plan_manifest", arguments)["message"]


def test_plan_refuses_an_invalid_manifest(api):
    error = refused("orbital_plan_manifest", {"manifest_toml": 'slug = "x"\nsecrets = "k"'})
    assert error["code"] == 2


def test_apply_needs_the_plan_shown(platform):
    plan = ok("orbital_plan_manifest", {"manifest_toml": MANIFEST})
    error = refused("orbital_apply_manifest", {"manifest_toml": MANIFEST, "plan_id": "made-up"})
    assert plan["plan_id"] in error["message"] and "show the user" in error["message"]
    assert platform.calls("PATCH", APP_PATH) == []


def test_apply_refuses_a_plan_the_app_outgrew(api):
    api.on("GET", APPS, [APP])
    plan = ok("orbital_plan_manifest", {"manifest_toml": MANIFEST})
    # someone made the app private in the console meanwhile: nothing left to change
    api.routes[("GET", APPS)].clear()
    api.on("GET", APPS, [{**APP, "public": False}])
    error = refused(
        "orbital_apply_manifest", {"manifest_toml": MANIFEST, "plan_id": plan["plan_id"]}
    )
    assert '"action": "none"' in error["message"]
    assert api.calls("PATCH", APP_PATH) == []


def test_apply_creates(api):
    api.on("GET", APPS, [])
    api.on("POST", APPS, (201, {**APP, "state": "created"}))
    plan_id = ok("orbital_plan_manifest", {"manifest_toml": MANIFEST})["plan_id"]
    result = ok("orbital_apply_manifest", {"manifest_toml": MANIFEST, "plan_id": plan_id})
    assert result["app"]["state"] == "created" and "orbital_wait" in result["next"]
    assert api.body("POST", APPS)["slug"] == "demo"


def test_apply_updates_then_deploys(platform):
    platform.on("PATCH", APP_PATH, {**APP, "public": False})
    platform.on("POST", f"{APP_PATH}/deploy", (202, {"status": "deploy scheduled"}))
    plan_id = ok("orbital_plan_manifest", {"manifest_toml": MANIFEST})["plan_id"]
    result = ok("orbital_apply_manifest", {"manifest_toml": MANIFEST, "plan_id": plan_id})
    assert result["app"]["public"] is False
    assert platform.body("PATCH", APP_PATH) == {"public": False}
    assert len(platform.calls("POST", f"{APP_PATH}/deploy")) == 1


def test_apply_moving_a_pinned_app_needs_unpin(api):
    pinned = {**APP, "pinned_commit": COMMIT}
    api.on("GET", APPS, [pinned])
    api.on("PATCH", APP_PATH, {**pinned, "branch": "dev", "pinned_commit": None})
    moved = MANIFEST.replace('branch = "main"', 'branch = "dev"').replace("public = false", "")
    plan_id = ok("orbital_plan_manifest", {"manifest_toml": moved})["plan_id"]
    error = refused("orbital_apply_manifest", {"manifest_toml": moved, "plan_id": plan_id})
    assert "pinned" in error["message"] and "unpin=true" in error["message"]
    assert api.calls("PATCH", APP_PATH) == []
    ok("orbital_apply_manifest", {"manifest_toml": moved, "plan_id": plan_id, "unpin": True})
    assert api.body("PATCH", APP_PATH) == {"branch": "dev"}


# -- other write tools ------------------------------------------------------------------


def test_deploy(platform):
    platform.on("POST", f"{APP_PATH}/deploy", (202, {"status": "deploy scheduled"}))
    result = ok("orbital_deploy", {"app": "demo"})
    assert result == {"status": "deploy scheduled", "app": "demo", "next": "call orbital_wait"}
    assert platform.calls("POST", f"{APP_PATH}/deploy")[0].content == b""


def test_deploy_of_a_pinned_app(api):
    pinned = {**APP, "pinned_commit": COMMIT}
    api.on("GET", APPS, [pinned])
    api.on("POST", f"{APP_PATH}/deploy", (202, {"status": "deploy scheduled"}))
    error = refused("orbital_deploy", {"app": "demo"})
    assert COMMIT in error["message"] and "unpin=true" in error["message"]
    assert api.calls("POST", f"{APP_PATH}/deploy") == []
    ok("orbital_deploy", {"app": "demo", "unpin": True})
    # a given commit keeps it pinned (to that commit): no unpin needed
    ok("orbital_deploy", {"app": "demo", "commit": "b" * 40})
    assert api.body("POST", f"{APP_PATH}/deploy") == {"commit": "b" * 40}


def test_rollback_to_the_previous_build(platform):
    builds = [
        {"id": "b1", "phase": "succeeded"},
        {"id": "b2", "phase": "failed"},
        {"id": APP["current_build_id"], "phase": "succeeded"},
    ]
    platform.on("GET", f"{APP_PATH}/builds", builds)
    platform.on("POST", f"{APP_PATH}/rollback", (202, {"status": "rollback scheduled"}))
    assert ok("orbital_rollback", {"app": "demo"})["build"] == "b1"
    assert platform.body("POST", f"{APP_PATH}/rollback") == {"build_id": "b1"}
    ok("orbital_rollback", {"app": "demo", "build": "b9"})
    assert platform.body("POST", f"{APP_PATH}/rollback") == {"build_id": "b9"}


@pytest.mark.parametrize(
    ("tool", "action"), [("orbital_reboot", "reboot"), ("orbital_wake", "wake")]
)
def test_reboot_and_wake(platform, tool, action):
    platform.on("POST", f"{APP_PATH}/{action}", (202, {"status": f"{action} scheduled"}))
    assert ok(tool, {"app": "demo"})["status"] == f"{action} scheduled"


def test_update_app(platform):
    platform.on("GET", "/api/v1/git-credentials", [{"id": "c1", "name": "gh"}])
    platform.on("PATCH", APP_PATH, {**APP, "python_version": "3.13"})
    result = ok(
        "orbital_update_app",
        {"app": "demo", "settings": {"python_version": "3.13"}, "git_credential": "gh"},
    )
    assert result["app"]["python_version"] == "3.13"
    assert platform.body("PATCH", APP_PATH) == {"python_version": "3.13", "git_credential_id": "c1"}
    ok("orbital_update_app", {"app": "demo", "settings": {}, "git_credential": ""})
    assert platform.body("PATCH", APP_PATH) == {"git_credential_id": None}


@pytest.mark.parametrize("field", ["git_credential_id", "secrets_toml"])
def test_update_app_takes_no_ids_or_secrets(platform, field):
    assert refused("orbital_update_app", {"app": "demo", "settings": {field: "x"}})["code"] == 2


def test_update_app_needs_a_change(platform):
    assert (
        "nothing to update"
        in refused("orbital_update_app", {"app": "demo", "settings": {}})["message"]
    )


@pytest.mark.parametrize("field", ["branch", "repo_url"])
def test_update_moving_a_pinned_app_needs_unpin(api, field):
    pinned = {**APP, "pinned_commit": COMMIT}
    api.on("GET", APPS, [pinned])
    api.on("PATCH", APP_PATH, pinned)
    settings = {field: "dev"}
    assert (
        "unpin=true"
        in refused("orbital_update_app", {"app": "demo", "settings": settings})["message"]
    )
    ok("orbital_update_app", {"app": "demo", "settings": settings, "unpin": True})
    ok("orbital_update_app", {"app": "demo", "settings": {"public": False}})  # no pin involved


def test_set_secrets_from_a_file(platform, tmp_path):
    secret = tmp_path / "secrets.toml"
    secret.write_text('API_KEY = "s3cr3t"\n')
    platform.on("PUT", f"{APP_PATH}/secrets", {"status": "secrets updated"})
    result = ok("orbital_set_secrets", {"app": "demo", "path": str(secret)})
    assert "s3cr3t" not in json.dumps(result)
    assert platform.body("PUT", f"{APP_PATH}/secrets") == {"secrets_toml": 'API_KEY = "s3cr3t"\n'}


def test_set_secrets_refuses_bad_input(platform, tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text('API_KEY = "s3cr3t\n')
    error = refused("orbital_set_secrets", {"app": "demo", "path": str(bad)})
    assert error["code"] == 2 and "s3cr3t" not in error["message"]
    assert refused("orbital_set_secrets", {"app": "demo", "path": "-"})["code"] == 2
    assert (
        refused("orbital_set_secrets", {"app": "demo", "path": str(tmp_path / "no")})["code"] == 2
    )
    assert platform.calls("PUT", f"{APP_PATH}/secrets") == []


def test_delete_needs_the_slug_repeated(platform):
    platform.on("DELETE", APP_PATH, (202, {"status": "deleting"}))
    arguments = {"app": "demo", "confirm_slug": "dem"}
    assert refused("orbital_delete_app", arguments, allow_delete=True)["code"] == 2
    assert platform.calls("DELETE", APP_PATH) == []
    result = ok("orbital_delete_app", {"app": "demo", "confirm_slug": "demo"}, allow_delete=True)
    assert result["status"] == "deleting" and "until=deleted" in result["next"]


def test_write_tools_are_absent_when_read_only(platform):
    is_error, message = call("orbital_deploy", {"app": "demo"}, read_only=True)
    assert is_error and "orbital_deploy" in str(message)
    assert platform.calls("POST", f"{APP_PATH}/deploy") == []


def test_a_conflict_says_to_wait(platform):
    platform.on("POST", f"{APP_PATH}/deploy", (409, {"detail": "a build is already in progress"}))
    error = refused("orbital_deploy", {"app": "demo"})
    assert error["code"] == 5 and "orbital_wait" in error["next"]


# -- waiting ----------------------------------------------------------------------------


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]

    async def fake_sleep(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr(mcpserver, "sleep", fake_sleep)
    monkeypatch.setattr(mcpserver, "monotonic", lambda: now[0])
    return now


def test_wait_until_running(platform, clock):
    building = {**APP, "state": "building", "pending_action": "none"}
    platform.routes[("GET", APP_PATH)].clear()
    platform.on("GET", APP_PATH, {**APP, "pending_action": "deploy"}, building, APP)
    result = ok("orbital_wait", {"app": "demo"})
    assert result["done"] is True and result["app"]["state"] == "running"
    assert len(platform.calls("GET", APP_PATH)) == 3


def test_wait_reports_progress(platform, clock):
    seen = []

    async def progress(progress: float, total: float | None, message: str | None) -> None:
        seen.append(message)

    async def run() -> Any:
        async with McpClient(server()) as client:
            return await client.call_tool(
                "orbital_wait", {"app": "demo"}, progress_callback=progress
            )

    assert not anyio.run(run).is_error
    assert seen == ["demo: running"]


def test_wait_returns_while_still_building(platform, clock):
    platform.routes[("GET", APP_PATH)].clear()
    platform.on("GET", APP_PATH, {**APP, "state": "building"})
    result = ok("orbital_wait", {"app": "demo", "max_seconds": 600})
    assert result["done"] is False and "again" in result["next"]
    assert clock[0] == 60  # never more than a minute per call


def test_wait_waits_for_a_restart(platform, clock):
    platform.routes[("GET", APP_PATH)].clear()
    platform.on("GET", APP_PATH, {**APP, "restart_pending": True}, APP)
    assert ok("orbital_wait", {"app": "demo"})["done"] is True
    assert len(platform.calls("GET", APP_PATH)) == 2


def test_wait_on_a_failed_build_returns_its_log(platform, clock):
    failed = {**APP, "state": "build_failed", "error": "build failed"}
    platform.routes[("GET", APP_PATH)].clear()
    platform.on("GET", APP_PATH, failed)
    platform.on(
        "GET",
        f"{APP_PATH}/builds/{APP['current_build_id']}/logs",
        "[detect] ERROR: main file 'app.py' not found in repository\n",
    )
    result = ok("orbital_wait", {"app": "demo"})
    assert result["app"]["state"] == "build_failed"
    assert result["build_log_tail"] == [
        "[detect] ERROR: main file 'app.py' not found in repository"
    ]
    assert "orbital_build_log" in result["next"]


def test_wait_on_a_failed_build_without_its_log(platform, clock):
    platform.routes[("GET", APP_PATH)].clear()
    platform.on("GET", APP_PATH, {**APP, "state": "build_failed"})
    assert ok("orbital_wait", {"app": "demo"})["build_log_tail"] == []


def test_wait_on_a_failed_rollout(platform, clock):
    platform.routes[("GET", APP_PATH)].clear()
    platform.on("GET", APP_PATH, {**APP, "state": "deploy_failed", "error": "CrashLoopBackOff"})
    result = ok("orbital_wait", {"app": "demo"})
    assert "build_log_tail" not in result and "orbital_runtime_log" in result["next"]


def test_wait_until_deleted(platform, clock):
    platform.routes[("GET", APP_PATH)].clear()
    platform.on("GET", APP_PATH, {**APP, "state": "deleting"}, (404, {"detail": "not found"}))
    assert ok("orbital_wait", {"app": "demo", "until": "deleted"}) == {
        "done": True,
        "app": "demo",
        "state": "deleted",
    }


def test_wait_reports_other_errors(platform, clock):
    platform.routes[("GET", APP_PATH)].clear()
    platform.on("GET", APP_PATH, (404, {"detail": "not found"}))
    assert refused("orbital_wait", {"app": "demo"})["code"] == 4


# -- orbital mcp -----------------------------------------------------------------------


def test_command_serves_over_stdio(cli, api, monkeypatch):
    api.on("GET", "/healthz", {"status": "ok", "version": "99.0.0"})
    served = {}

    def fake_run(self, transport="stdio", **kwargs):
        served["transport"] = transport
        served["tools"] = sorted(t.name for t in anyio.run(self.list_tools))

    monkeypatch.setattr(mcpserver.MCPServer, "run", fake_run)
    result = cli("mcp", "--read-only")
    assert result.exit_code == 0, result.output
    assert served == {"transport": "stdio", "tools": sorted(tool_names(read_only=True))}
    assert result.stdout == ""  # stdout is the protocol's
    assert "warning: this CLI is" in result.stderr


def test_command_without_the_extra(cli, monkeypatch):
    monkeypatch.setitem(sys.modules, "orbital_cli.mcpserver", None)
    result = cli("mcp")
    assert result.exit_code == 2
    assert "pipx install 'orbital-client[mcp]'" in result.stderr
