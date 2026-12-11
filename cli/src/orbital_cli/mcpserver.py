"""`orbital mcp`: Orbital as tools for AI agents, over the Model Context Protocol.

A local server on stdin/stdout (docs/proposals/AGENT-SUPPORT.md §4): the
agent's client starts `orbital mcp`, which talks to the platform with the
CLI's own client, configuration and token. No port is opened. Nothing in a
tool's arguments is a credential.

The tools are task-shaped rather than one per command, and they enforce the
safety rules the skill states, where code can:

- applying an orbital.toml takes the `plan_id` of a plan of the same
  manifest against the app as it is now (`_plan_id`), so an agent can't
  apply a change nobody was shown;
- a deploy, an update or an apply that would unpin a pinned app needs
  `unpin=true`;
- deleting an app needs `--allow-delete` and the slug repeated;
- `--read-only` serves the read tools only;
- secrets are set from a file, never from a value in the arguments, and no
  tool reads them; no tool creates or revokes tokens or git credentials.

Needs the `mcp` extra: `pipx install 'orbital-client[mcp]'`.
"""

from __future__ import annotations

import functools
import hashlib
import inspect
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import anyio
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import __version__, manifest
from .client import Client
from .commands.apply import api_body
from .commands.apps import previous_build
from .commands.secrets import read_secrets
from .errors import CliError, ExitCode
from .resolve import find_app, resolve_app, resolve_credential
from .versioncheck import VersionCheck

SERVER_NAME = "orbital-platform"
WAIT_MAX_SECONDS = 60
LOG_LINES_MAX = 2000
SEVERITIES = ["critical", "high", "medium", "low", "unknown"]
FAILED_STATES = frozenset({"build_failed", "deploy_failed"})
SETTLED_STATES = frozenset({"running", "sleeping"}) | FAILED_STATES
# settings whose change moves a pinned app off its commit (AGENTS.md, "Pinned apps")
UNPINNING_FIELDS = ("branch", "repo_url")
_NO_LOGS = "[no logs available]"
WAIT_NEXT = "call orbital_wait"

# indirection so tests can run the wait loop without real time passing
sleep: Callable[[float], Any] = anyio.sleep
monotonic: Callable[[], float] = time.monotonic

INSTRUCTIONS = """\
Orbital builds apps (Streamlit, Python web apps, static sites) from git
repositories and runs them. These tools act on the user's Orbital platform
with the user's token.

Start with orbital_whoami (your role, and whether this server matches the
platform's version) and orbital_platform (Python versions, app URLs,
storage, limits: use these facts, not assumptions).

Look, change, verify: orbital_get_app; then orbital_plan_manifest, show the
plan to the user, and orbital_apply_manifest with its plan_id (or
orbital_deploy, orbital_update_app...); then orbital_wait until the app has
settled, and orbital_get_app. Write tools return at once: the work goes on
server-side. On build_failed read orbital_build_log; on deploy_failed read
orbital_runtime_log.

Safety: delete only when the user asked for that deletion. Tell the user
before unpinning an app (pinned_commit set: someone rolled back on purpose).
Never put a secret's value in a tool argument: orbital_set_secrets reads a
file the user edits. Don't make an app public or change its groups unless
asked.
"""

# what to do next, by exit code: in every tool error
NEXT = {
    ExitCode.ERROR: "unexpected: retry once, then report the message to the user",
    ExitCode.USAGE: "fix the arguments",
    ExitCode.AUTH: "the token is missing, expired or lacks the role: tell the user",
    ExitCode.NOT_FOUND: "check the name with orbital_list_apps (an app you can't see is not found)",
    ExitCode.CONFLICT: "something is already in progress: call orbital_wait, then decide again",
    ExitCode.VALIDATION: "the platform refused a value: read the message, check orbital_platform",
    ExitCode.TIMEOUT: "still in progress server-side: call orbital_wait again",
    ExitCode.FAILED: "it failed: read orbital_build_log or orbital_runtime_log",
}

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=True)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)
REPLACES = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True)


def tool_error(error: CliError) -> ToolError:
    """A CLI error as a tool error: the CLI's JSON error, and what to do next."""
    body = error.to_dict()
    body["error"]["next"] = NEXT.get(error.code, NEXT[ExitCode.ERROR])
    return ToolError(json.dumps(body))


def refuse(message: str) -> ToolError:
    return tool_error(CliError(message, ExitCode.USAGE))


def _tail(text: str, lines: int) -> list[str]:
    kept = [line for line in text.splitlines() if line.strip() != _NO_LOGS]
    return kept[-max(1, min(lines, LOG_LINES_MAX)) :]


def _plan_id(plan: manifest.Plan, spec: dict[str, Any]) -> str:
    """A fingerprint of a plan and the manifest it came from: the same only
    while neither the manifest nor the app changed."""
    data = json.dumps([plan.to_dict(), spec], sort_keys=True, default=str)
    return hashlib.sha256(data.encode()).hexdigest()[:16]


def _read_manifest(text: str | None, path: str | None) -> dict[str, Any]:
    if (text is None) == (path is None):
        raise refuse("give the manifest either as text or as a path, not both")
    if path is not None:
        try:
            text = Path(path).read_text()
        except OSError as e:
            raise refuse(f"cannot read {path}: {e.strerror}") from e
    return manifest.parse(text or "", path or "orbital.toml")


def _check_pin(app: dict, unpin: bool, what: str) -> None:
    if app.get("pinned_commit") and not unpin:
        raise refuse(
            f"app {app['slug']} is pinned to commit {app['pinned_commit']} (a rollback or a "
            f"deploy of a given commit, maybe on purpose); {what} would unpin it. Tell the "
            "user, and call again with unpin=true if they agree"
        )


def _settled(app: dict) -> bool:
    return (
        app.get("pending_action") in (None, "none")
        and not app.get("restart_pending")
        and app["state"] in SETTLED_STATES
    )


class Tools:
    """The tools, over one CLI client. Each method is one tool; errors from
    the platform become tool errors (`OrbitalServer._wrap`)."""

    def __init__(self, client: Client, versions: VersionCheck):
        self.client = client
        self.versions = versions

    # -- read ----------------------------------------------------------------------------

    def whoami(self) -> dict:
        """Your identity, groups and role (viewer: look only; creator: create and
        manage your groups' apps), and whether this server's version matches the
        platform's."""
        return {**self.client.get("/me"), "version_check": self.versions.to_dict()}

    def platform(self) -> dict:
        """What the platform offers apps: Python versions, the app URL template,
        storage, CPU and memory, hibernation and git-poll limits."""
        return self.client.get("/platform")

    def list_apps(self, tag: str | None = None, state: str | None = None) -> dict:
        """The apps you can see: slug, type, state, URL, pin and error. Filter by
        a tag or a state (e.g. build_failed)."""
        keys = ("slug", "app_type", "state", "url", "pinned_commit", "error", "tags")
        apps = [
            {k: a.get(k) for k in keys}
            for a in self.client.get("/apps")
            if (tag is None or tag in a.get("tags", []))
            and (state is None or a.get("state") == state)
        ]
        return {"apps": apps}

    def get_app(self, app: str) -> dict:
        """One app: its settings, state, error, URL, current build, the commit it's
        pinned to (if any) and its last webhook delivery."""
        return self.client.get(f"/apps/{resolve_app(self.client, app)['id']}")

    def list_builds(self, app: str) -> dict:
        """An app's builds, newest first: phase, commit and message, trigger, and
        whether orbital_rollback can redeploy it."""
        target = resolve_app(self.client, app)
        builds = list(reversed(self.client.get(f"/apps/{target['id']}/builds")))
        return {"app": target["slug"], "builds": builds}

    def build_log(self, app: str, build: str | None = None, lines: int = 200) -> dict:
        """The last lines of a build's log (default: the latest build). Lines are
        prefixed by the step: [fetch], [detect], then the image build."""
        target = resolve_app(self.client, app)
        if build is None:
            builds = self.client.get(f"/apps/{target['id']}/builds")
            if not builds:
                raise tool_error(
                    CliError(f"app {target['slug']} has no builds yet", ExitCode.NOT_FOUND)
                )
            build = builds[-1]["id"]
        text = self.client.get_text(f"/apps/{target['id']}/builds/{build}/logs")
        return {"app": target["slug"], "build": build, "lines": _tail(text, lines)}

    def runtime_log(self, app: str, lines: int = 200) -> dict:
        """The last lines of the running app's log (its stdout and stderr):
        tracebacks, missing modules, missing secrets."""
        target = resolve_app(self.client, app)
        count = max(1, min(lines, LOG_LINES_MAX))
        text = self.client.get_text(f"/apps/{target['id']}/logs", tail=count)
        return {"app": target["slug"], "lines": _tail(text, count)}

    def metrics(self, app: str) -> dict:
        """CPU and memory now against the app's limits, and its restart count."""
        return self.client.get(f"/apps/{resolve_app(self.client, app)['id']}/metrics")

    def inspect_repo(
        self, repo_url: str, branch: str | None = None, git_credential: str | None = None
    ) -> dict:
        """What the build would find in a repository, before creating an app:
        reachable or not, the default branch, the app type it looks like, the main
        file and dependency files. git_credential: a credential's name, for a
        private repository."""
        body: dict[str, Any] = {"repo_url": repo_url}
        if branch:
            body["branch"] = branch
        if git_credential:
            body["git_credential_id"] = resolve_credential(self.client, git_credential)["id"]
        return self.client.post("/repos/inspect", json=body)

    def plan_manifest(self, manifest_toml: str | None = None, path: str | None = None) -> dict:
        """What applying an orbital.toml would do (create, update which settings,
        redeploy or not), changing nothing. Give its text or its path. Show the plan
        to the user, then pass its plan_id to orbital_apply_manifest."""
        spec = _read_manifest(manifest_toml, path)
        plan = manifest.plan(spec, find_app(self.client, spec["slug"]), redeploy=True)
        return {**plan.to_dict(), "plan_id": _plan_id(plan, spec)}

    def list_credentials(self) -> dict:
        """The git credentials you can use for private repositories: name, kind,
        host, scope and the apps using them. Never their secret."""
        return {"credentials": self.client.get("/git-credentials")}

    def scan_findings(self, app: str, min_severity: str = "low") -> dict:
        """Vulnerabilities in the app's latest scan, at or above min_severity
        (critical, high, medium, low, unknown), most severe first."""
        if min_severity not in SEVERITIES:
            raise refuse(f"min_severity: one of {', '.join(SEVERITIES)}")
        target = resolve_app(self.client, app)
        scans = self.client.get(f"/apps/{target['id']}/scans")
        if not scans:
            raise tool_error(CliError(f"app {target['slug']} has no scans yet", ExitCode.NOT_FOUND))
        scan = scans[0]
        vulns = self.client.get(f"/apps/{target['id']}/scans/{scan['id']}/vulnerabilities")
        allowed = SEVERITIES[: SEVERITIES.index(min_severity) + 1]
        kept = [v for v in vulns if v.get("severity", "unknown") in allowed]
        kept.sort(key=lambda v: SEVERITIES.index(v.get("severity", "unknown")))
        return {"app": target["slug"], "scan": scan, "vulnerabilities": kept}

    # -- write ---------------------------------------------------------------------------

    def apply_manifest(
        self,
        plan_id: str,
        manifest_toml: str | None = None,
        path: str | None = None,
        unpin: bool = False,
    ) -> dict:
        """Create or update the app an orbital.toml describes, then redeploy. Needs
        the plan_id orbital_plan_manifest returned for the same manifest: if the
        manifest or the app changed since, nothing is done and the new plan is
        returned. Then call orbital_wait."""
        spec = _read_manifest(manifest_toml, path)
        app = find_app(self.client, spec["slug"])
        plan = manifest.plan(spec, app, redeploy=True)
        current = _plan_id(plan, spec)
        if plan_id != current:
            raise refuse(
                "this plan is not the one shown (the manifest or the app changed): show the "
                f"user this plan and call again with plan_id {current}: "
                + json.dumps(plan.to_dict())
            )
        if app is not None and any(f in plan.changes for f in UNPINNING_FIELDS):
            _check_pin(app, unpin, "changing its branch or repository")
        if plan.action == "create":
            return self._applied(self.client.post("/apps", json=api_body(self.client, spec)))
        assert app is not None
        result = app
        if plan.action == "update":
            payload = {k: c["to"] for k, c in plan.changes.items()}
            result = self.client.patch(f"/apps/{app['id']}", json=api_body(self.client, payload))
        if plan.redeploy and not plan.rebuild_by_patch:
            self.client.post(f"/apps/{app['id']}/deploy")
        return self._applied(result)

    def _applied(self, app: dict) -> dict:
        return {"app": app, "next": "call orbital_wait until it has settled"}

    def deploy(self, app: str, commit: str | None = None, unpin: bool = False) -> dict:
        """Rebuild from the head of the app's branch and redeploy, or build a given
        commit (its full 40-character id), which pins the app to it. A deploy
        without a commit unpins a pinned app: that needs unpin=true. Then call
        orbital_wait."""
        target = resolve_app(self.client, app)
        if commit is None:
            _check_pin(target, unpin, "a deploy of the branch head")
        body = {"commit": commit} if commit is not None else None
        result = self.client.post(f"/apps/{target['id']}/deploy", json=body)
        return {**result, "app": target["slug"], "next": WAIT_NEXT}

    def rollback(self, app: str, build: str | None = None) -> dict:
        """Redeploy an earlier build without rebuilding (default: the succeeded
        build before the current one; see orbital_list_builds), and pin the app to
        its commit: pushes no longer redeploy it until a deploy unpins it. Then call
        orbital_wait."""
        target = resolve_app(self.client, app)
        if build is None:
            builds = self.client.get(f"/apps/{target['id']}/builds")
            build = previous_build(builds, target.get("current_build_id"))["id"]
        result = self.client.post(f"/apps/{target['id']}/rollback", json={"build_id": build})
        return {**result, "app": target["slug"], "build": build, "next": WAIT_NEXT}

    def reboot(self, app: str) -> dict:
        """Restart the app without rebuilding (clears in-memory caches). Then call
        orbital_wait."""
        target = resolve_app(self.client, app)
        result = self.client.post(f"/apps/{target['id']}/reboot")
        return {**result, "app": target["slug"], "next": WAIT_NEXT}

    def wake(self, app: str) -> dict:
        """Wake a sleeping (hibernated) app. Then call orbital_wait."""
        target = resolve_app(self.client, app)
        result = self.client.post(f"/apps/{target['id']}/wake")
        return {**result, "app": target["slug"], "next": WAIT_NEXT}

    def update_app(
        self,
        app: str,
        settings: dict[str, Any],
        git_credential: str | None = None,
        unpin: bool = False,
    ) -> dict:
        """Change an app's settings: the API's fields (branch, repo_url, main_file,
        python_version, start_command, health_path, build_command, output_dir,
        public, allowed_groups, owner_groups, tags, hibernate_enabled,
        hibernate_after_seconds, poll_enabled, poll_interval_seconds,
        storage_size). git_credential: a credential's name, "" to detach it. A
        change of branch or repo_url unpins a pinned app: that needs unpin=true.
        Some changes rebuild or restart the app: then call orbital_wait."""
        if "git_credential_id" in settings or "secrets_toml" in settings:
            raise refuse("set the credential with git_credential, secrets with orbital_set_secrets")
        target = resolve_app(self.client, app)
        if any(f in settings for f in UNPINNING_FIELDS):
            _check_pin(target, unpin, "changing its branch or repository")
        payload = dict(settings)
        if git_credential is not None:
            payload["git_credential"] = git_credential
        if not payload:
            raise refuse("nothing to update: give at least one setting")
        updated = self.client.patch(f"/apps/{target['id']}", json=api_body(self.client, payload))
        return {"app": updated, "next": "call orbital_wait if it rebuilds or restarts"}

    def set_secrets(self, app: str, path: str) -> dict:
        """Replace all of the app's secrets with a TOML file the user wrote (path
        on this machine). The app restarts with them, without a rebuild. The
        content is never returned."""
        if path == "-":
            raise refuse("give the path of a file")
        text = read_secrets(Path(path))
        target = resolve_app(self.client, app)
        result = self.client.put(f"/apps/{target['id']}/secrets", json={"secrets_toml": text})
        return {**result, "app": target["slug"], "next": WAIT_NEXT}

    def delete_app(self, app: str, confirm_slug: str) -> dict:
        """Delete an app and everything it has, including its persistent volume
        and the data on it. Only when the user asked for this deletion; repeat the
        app's slug in confirm_slug. Then orbital_wait with until=deleted."""
        target = resolve_app(self.client, app)
        if confirm_slug != target["slug"]:
            raise refuse(f"confirm_slug must be the app's slug, {target['slug']!r}")
        result = self.client.delete(f"/apps/{target['id']}")
        return {**result, "app": target["slug"], "next": "call orbital_wait with until=deleted"}

    # -- waiting -------------------------------------------------------------------------

    async def wait(
        self,
        app: str,
        ctx: Context,
        until: Literal["settled", "deleted"] = "settled",
        max_seconds: int = WAIT_MAX_SECONDS,
    ) -> dict:
        """Wait (at most 60 seconds per call) until the app has settled: running,
        sleeping, build_failed or deploy_failed, with nothing pending; or, with
        until=deleted, until it's gone. done=false means it's still in progress:
        call again. A failed build returns the last lines of its log."""
        target = await anyio.to_thread.run_sync(resolve_app, self.client, app)
        deadline = monotonic() + max(1, min(max_seconds, WAIT_MAX_SECONDS))
        interval = 1.0
        while True:
            current = await self._poll(target, until)
            if current is None:
                return {"done": True, "app": target["slug"], "state": "deleted"}
            await ctx.report_progress(0, None, f"{target['slug']}: {current['state']}")
            if until == "settled" and _settled(current):
                return await self._settled_result(current)
            remaining = deadline - monotonic()
            if remaining <= 0:
                return {"done": False, "app": current, "next": "call orbital_wait again"}
            await sleep(min(interval, remaining))
            interval = min(interval * 1.5, 5.0)

    async def _poll(self, target: dict, until: str) -> dict | None:
        """The app now, or None once it's gone (when waiting for that)."""
        try:
            return await anyio.to_thread.run_sync(self.client.get, f"/apps/{target['id']}")
        except CliError as e:
            if until == "deleted" and e.code == ExitCode.NOT_FOUND:
                return None
            raise

    async def _settled_result(self, app: dict) -> dict:
        result: dict[str, Any] = {"done": True, "app": app}
        if app["state"] == "build_failed" and app.get("current_build_id"):
            path = f"/apps/{app['id']}/builds/{app['current_build_id']}/logs"
            try:
                text = await anyio.to_thread.run_sync(self.client.get_text, path)
            except CliError:
                text = ""
            result["build_log_tail"] = _tail(text, 50)
            result["next"] = NEXT[ExitCode.FAILED]
        elif app["state"] == "deploy_failed":
            result["next"] = NEXT[ExitCode.FAILED]
        return result


def _wrap(method: Callable[..., Any]) -> Callable[..., Any]:
    """The tool function: the method, with platform errors as tool errors."""
    if inspect.iscoroutinefunction(method):

        @functools.wraps(method)
        async def run_async(*args: Any, **kwargs: Any) -> Any:
            try:
                return await method(*args, **kwargs)
            except CliError as e:
                raise tool_error(e) from e

        return run_async

    @functools.wraps(method)
    def run(*args: Any, **kwargs: Any) -> Any:
        try:
            return method(*args, **kwargs)
        except CliError as e:
            raise tool_error(e) from e

    return run


# (tool name, method name, annotations); the order is the order clients list them
READ_TOOLS = [
    ("orbital_whoami", "whoami", READ),
    ("orbital_platform", "platform", READ),
    ("orbital_list_apps", "list_apps", READ),
    ("orbital_get_app", "get_app", READ),
    ("orbital_list_builds", "list_builds", READ),
    ("orbital_build_log", "build_log", READ),
    ("orbital_runtime_log", "runtime_log", READ),
    ("orbital_metrics", "metrics", READ),
    ("orbital_inspect_repo", "inspect_repo", READ),
    ("orbital_plan_manifest", "plan_manifest", READ),
    ("orbital_list_credentials", "list_credentials", READ),
    ("orbital_scan_findings", "scan_findings", READ),
    ("orbital_wait", "wait", READ),
]
WRITE_TOOLS = [
    ("orbital_apply_manifest", "apply_manifest", WRITE),
    ("orbital_deploy", "deploy", WRITE),
    ("orbital_rollback", "rollback", REPLACES),
    ("orbital_reboot", "reboot", WRITE),
    ("orbital_wake", "wake", WRITE),
    ("orbital_update_app", "update_app", WRITE),
    ("orbital_set_secrets", "set_secrets", REPLACES),
]
DELETE_TOOLS = [("orbital_delete_app", "delete_app", REPLACES)]


def tool_names(*, read_only: bool = False, allow_delete: bool = False) -> list[str]:
    tools = READ_TOOLS + ([] if read_only else WRITE_TOOLS)
    if allow_delete and not read_only:
        tools += DELETE_TOOLS
    return [name for name, _, _ in tools]


def instructions(versions: VersionCheck, *, read_only: bool) -> str:
    text = INSTRUCTIONS
    if read_only:
        text += "\nThis server is read-only: it can look and diagnose, not change anything.\n"
    warning = versions.warning()
    if warning:
        text += f"\nVersions: {warning}. Tell the user before relying on a field or tool.\n"
    return text


def build_server(
    client: Client, versions: VersionCheck, *, read_only: bool = False, allow_delete: bool = False
) -> MCPServer:
    server = MCPServer(
        SERVER_NAME,
        title="Orbital",
        version=__version__,
        instructions=instructions(versions, read_only=read_only),
        log_level="WARNING",  # stderr, which the client may show: errors only
    )
    tools = Tools(client, versions)
    wanted = set(tool_names(read_only=read_only, allow_delete=allow_delete))
    for name, method, hints in READ_TOOLS + WRITE_TOOLS + DELETE_TOOLS:
        if name in wanted:
            fn = getattr(tools, method)
            # Python 3.13 dedents docstrings when it compiles them, 3.12 does
            # not: clean them so every version describes the tools alike.
            description = inspect.cleandoc(fn.__doc__ or "")
            server.add_tool(_wrap(fn), name=name, description=description, annotations=hints)
    return server
