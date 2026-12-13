"""`orbital mcp` end to end: an MCP client starts the real `orbital mcp`
binary over stdio, as an agent's client would, against a real control
plane (the local platform, see conftest.py). The tools' details are
covered by cli/tests/test_mcp.py; this checks the whole path works."""

from __future__ import annotations

import json
from typing import Any

import anyio
import pytest
from conftest import orbital_executable

mcp = pytest.importorskip("mcp", reason="the mcp extra is not installed (make cli-install)")

MANIFEST = """
slug = "agent-app"
repo_url = "https://github.com/acme/agent-app"
branch = "main"
main_file = "app.py"
"""


class Session:
    """Calls tools on a running `orbital mcp`; each returns (is_error, JSON)."""

    def __init__(self, client: Any):
        self.client = client

    async def __call__(self, name: str, **arguments: Any) -> tuple[bool, Any]:
        result = await self.client.call_tool(name, arguments)
        text = result.content[0].text
        if result.is_error:
            return True, json.loads(text.split(": ", 1)[1])["error"]
        return False, json.loads(text)

    async def ok(self, name: str, **arguments: Any) -> Any:
        is_error, value = await self(name, **arguments)
        assert not is_error, value
        return value

    async def settle(self, app: str) -> dict:
        """orbital_wait until done, as an agent loops on it."""
        for _ in range(10):
            result = await self.ok("orbital_wait", app=app)
            if result["done"]:
                return result
        raise AssertionError(f"{app} never settled")


def run_agent(local_platform, tmp_path, scenario, *args: str) -> None:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    params = mcp.StdioServerParameters(
        command=orbital_executable(),
        args=["mcp", *args],
        env={
            "ORBITAL_URL": local_platform.url,
            "HOME": str(home),
            "ORBITAL_CONFIG": str(home / "c"),
        },
        cwd=str(tmp_path),
    )

    async def main() -> None:
        async with mcp.Client(params) as client:
            await scenario(client, Session(client))

    anyio.run(main)


def test_an_agent_deploys_breaks_and_rolls_back(local_platform, tmp_path):
    async def scenario(client: Any, call: Session) -> None:
        assert client.server_info.name == "orbital-platform"
        assert "orbital_plan_manifest" in (client.instructions or "")
        assert "Versions" not in client.instructions  # same release

        me = await call.ok("orbital_whoami")
        assert me["version_check"]["match"] is True
        facts = await call.ok("orbital_platform")
        assert facts["default_python_version"] in facts["python_versions"]

        # plan, show, apply, wait: the first deploy
        (tmp_path / "orbital.toml").write_text(MANIFEST)
        plan = await call.ok("orbital_plan_manifest", path="orbital.toml")
        assert plan["action"] == "create"
        is_error, error = await call("orbital_apply_manifest", path="orbital.toml", plan_id="x")
        assert is_error and plan["plan_id"] in error["message"]
        await call.ok("orbital_apply_manifest", path="orbital.toml", plan_id=plan["plan_id"])
        live = await call.settle("agent-app")
        assert live["app"]["state"] == "running"
        good = live["app"]["current_build_id"]

        # a branch whose build fails (a branch change rebuilds by itself): the
        # wait says so, and points to the log
        await call.ok("orbital_update_app", app="agent-app", settings={"branch": "broken"})
        failed = await call.settle("agent-app")
        assert failed["app"]["state"] == "build_failed"
        assert "orbital_build_log" in failed["next"]
        log = await call.ok("orbital_build_log", app="agent-app")
        assert log["build"] == failed["app"]["current_build_id"]

        # roll back to the good build: it pins the app...
        await call.ok("orbital_rollback", app="agent-app", build=good)
        back = await call.settle("agent-app")
        assert (back["app"]["state"], back["app"]["current_build_id"]) == ("running", good)
        assert back["app"]["pinned_commit"]

        # ... so a plain deploy is refused until the user agrees to unpin
        before = await call.ok("orbital_list_builds", app="agent-app")
        is_error, error = await call("orbital_deploy", app="agent-app")
        assert is_error and "unpin=true" in error["message"]
        after = await call.ok("orbital_list_builds", app="agent-app")
        assert after == before  # no build was started

        # no delete tool unless the server was started with --allow-delete
        names = {t.name for t in (await client.list_tools()).tools}
        assert "orbital_delete_app" not in names
        unknown = await client.call_tool("orbital_delete_app", {"app": "agent-app"})
        assert unknown.is_error

    run_agent(local_platform, tmp_path, scenario)


def test_a_read_only_agent(local_platform, tmp_path):
    async def scenario(client: Any, call: Session) -> None:
        names = {t.name for t in (await client.list_tools()).tools}
        assert "orbital_get_app" in names and "orbital_deploy" not in names
        assert "read-only" in client.instructions
        assert (await call.ok("orbital_list_apps"))["apps"] == []

    run_agent(local_platform, tmp_path, scenario, "--read-only")


def test_an_agent_deletes_only_when_allowed(local_platform, tmp_path):
    async def scenario(client: Any, call: Session) -> None:
        (tmp_path / "orbital.toml").write_text(MANIFEST.replace("agent-app", "doomed"))
        plan = await call.ok("orbital_plan_manifest", path="orbital.toml")
        await call.ok("orbital_apply_manifest", path="orbital.toml", plan_id=plan["plan_id"])
        await call.settle("doomed")
        is_error, error = await call("orbital_delete_app", app="doomed", confirm_slug="other")
        assert is_error and error["code"] == 2
        await call.ok("orbital_delete_app", app="doomed", confirm_slug="doomed")
        gone = await call.ok("orbital_wait", app="doomed", until="deleted")
        assert gone == {"done": True, "app": "doomed", "state": "deleted"}

    run_agent(local_platform, tmp_path, scenario, "--allow-delete")
