"""`orbital apps ...` and the top-level lifecycle verbs (deploy, rollback,
reboot, wake, wait, status)."""

from __future__ import annotations

import webbrowser
from enum import StrEnum
from pathlib import Path
from typing import Any

import typer

from .. import wait as waiting
from ..errors import CliError, ExitCode, usage
from ..output import Column, ago, col, emit, info
from ..resolve import resolve_app, resolve_credential
from ..state import get_state
from .common import APP_ARG, timeout_option, wait_option, yes_option

apps_app = typer.Typer(help="Create, inspect, update and delete apps.", no_args_is_help=True)


class AppType(StrEnum):
    streamlit = "streamlit"
    static = "static"
    python = "python"


class WaitTarget(StrEnum):
    running = "running"
    deleted = "deleted"


APP_COLUMNS = [
    col("SLUG", "slug"),
    col("TYPE", "app_type"),
    col("STATE", "state"),
    col("URL", "url"),
    Column("UPDATED", lambda a: ago(a.get("updated_at"))),
]


def _deployed(app: dict) -> str | None:
    """The commit the app serves and when it was rolled out (issue #399)."""
    commit = app.get("current_commit")
    return f"{commit[:10]} ({ago(app.get('deployed_at'))})" if commit else None


def _delivery(last: dict | None) -> str | None:
    """The app's last webhook delivery: "accepted f2777fb0a1 (2h ago)"."""
    if not last:
        return None
    commit = (last.get("commit") or "")[:10]
    return " ".join(p for p in (last.get("outcome"), commit, f"({ago(last.get('at'))})") if p)


APP_FIELDS: list[tuple[str, Any]] = [
    ("slug", "slug"),
    ("id", "id"),
    ("type", "app_type"),
    ("state", "state"),
    (
        "pending",
        lambda a: None if a.get("pending_action") in (None, "none") else a["pending_action"],
    ),
    ("error", "error"),
    ("url", "url"),
    ("repo", "repo_url"),
    ("git credential", "git_credential_name"),
    ("branch", "branch"),
    ("main file", "main_file"),
    ("python", "python_version"),
    ("storage", "storage_size"),
    ("build command", "build_command"),
    ("output dir", "output_dir"),
    ("start command", "start_command"),
    ("health path", "health_path"),
    ("public", "public"),
    ("allowed groups", "allowed_groups"),
    ("owner groups", "owner_groups"),
    ("tags", "tags"),
    ("current build", "current_build_id"),
    # what serves, and since when (issue #399): a failed build doesn't change it
    ("deployed", _deployed),
    ("pinned to", "pinned_commit"),
    (
        "hibernate",
        lambda a: (
            f"after {a['hibernate_after_seconds']}s"
            if a.get("hibernate_enabled") and a.get("hibernate_after_seconds")
            else a.get("hibernate_enabled")
        ),
    ),
    (
        "git poll",
        lambda a: (
            f"every {a['poll_interval_seconds']}s"
            if a.get("poll_enabled") and a.get("poll_interval_seconds")
            else a.get("poll_enabled")
        ),
    ),
    ("poll error", "last_poll_error"),
    ("webhook", "webhook_path"),
    ("last delivery", lambda a: _delivery(a.get("last_webhook"))),
    ("updated", lambda a: ago(a.get("updated_at"))),
]


def show_app(app: dict) -> None:
    emit(app, get_state().fmt, fields=APP_FIELDS, name_key="slug")


def _report(message: str) -> None:
    if not get_state().quiet:
        info(message)


# -- settings payload shared by create/update ---------------------------------


def settings_payload(
    *,
    branch: str | None,
    main_file: str | None,
    python_version: str | None,
    build_command: str | None,
    output_dir: str | None,
    start_command: str | None,
    health_path: str | None,
    public: bool | None,
    allowed_groups: list[str] | None,
    owner_groups: list[str] | None,
    tags: list[str] | None,
    hibernate: bool | None,
    hibernate_after_seconds: int | None,
    poll: bool | None,
    poll_interval_seconds: int | None,
    storage_size: str | None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "branch": branch,
        "main_file": main_file,
        "python_version": python_version,
        "build_command": build_command,
        "output_dir": output_dir,
        "start_command": start_command,
        "health_path": health_path,
        "public": public,
        # repeatable options: an empty list means "not given"
        "allowed_groups": allowed_groups or None,
        "owner_groups": owner_groups or None,
        "tags": tags or None,
        "hibernate_enabled": hibernate,
        "hibernate_after_seconds": hibernate_after_seconds,
        "poll_enabled": poll,
        "poll_interval_seconds": poll_interval_seconds,
        "storage_size": storage_size,
    }
    return {k: v for k, v in payload.items() if v is not None}


BRANCH = typer.Option(None, "--branch", help="Git branch to track [create default: main]")
MAIN_FILE = typer.Option(None, "--main-file", help="Streamlit entry point")
PYTHON = typer.Option(None, "--python-version", help="Python version (streamlit, python)")
BUILD_COMMAND = typer.Option(None, "--build-command", help="npm build command (static)")
OUTPUT_DIR = typer.Option(None, "--output-dir", help="Directory served (static)")
START_COMMAND = typer.Option(
    None,
    "--start-command",
    metavar="COMMAND",
    help="Command that starts the app, run from the repository root without a shell; "
    "it must listen on $PORT, all interfaces, e.g. "
    "'uvicorn main:app --host 0.0.0.0 --port $PORT' (python; required)",
)
HEALTH_PATH = typer.Option(
    None, "--health-path", metavar="PATH", help="Path the probes request [default: /] (python)"
)
PUBLIC = typer.Option(
    None, "--public/--private", help="Public, or behind login", show_default=False
)
ALLOWED = typer.Option(None, "--allowed-group", metavar="GROUP", help="Viewer group (repeatable)")
OWNERS = typer.Option(None, "--owner-group", metavar="GROUP", help="Owner group (repeatable)")
TAGS = typer.Option(None, "--tag", metavar="TAG", help="Tag (repeatable)")
HIBERNATE = typer.Option(None, "--hibernate/--no-hibernate", help="Scale to zero when idle")
HIBERNATE_AFTER = typer.Option(None, "--hibernate-after-seconds", min=1)
POLL = typer.Option(None, "--poll/--no-poll", help="Poll the branch for new commits")
POLL_INTERVAL = typer.Option(None, "--poll-interval-seconds", min=1)
STORAGE_SIZE = typer.Option(
    None,
    "--storage-size",
    metavar="SIZE",
    help="Persistent volume at $ORBITAL_DATA_DIR (/data), e.g. 1Gi (streamlit, python; "
    "if the platform offers it). It can grow, never shrink; deleting the app deletes it",
)
FOLLOW = typer.Option(False, "--follow", help="Stream build logs while waiting")
GIT_CREDENTIAL = typer.Option(
    None,
    "--git-credential",
    metavar="NAME",
    help="Credential for a private repository (see `orbital credentials`); "
    "its access to the branch is tested first",
)


# -- apps ---------------------------------------------------------------------


@apps_app.command("list")
def list_apps(
    tag: list[str] = typer.Option(None, "--tag", help="Only apps with this tag (repeatable)"),
    state: list[str] = typer.Option(None, "--state", help="Only apps in this state (repeatable)"),
) -> None:
    """List the apps you can see."""
    s = get_state()
    apps = s.client.get("/apps")
    if tag:
        wanted = {t.lower() for t in tag}
        apps = [a for a in apps if wanted & {t.lower() for t in a.get("tags", [])}]
    if state:
        apps = [a for a in apps if a["state"] in state]
    emit(apps, s.fmt, columns=APP_COLUMNS, name_key="slug", empty="No apps found.")


@apps_app.command("get")
def get_app(app: str = APP_ARG) -> None:
    """Show one app."""
    show_app(resolve_app(get_state().client, app))


@apps_app.command("create")
def create_app(
    slug: str = typer.Argument(..., help="DNS-safe name; the app is served at <slug>.<domain>"),
    repo: str = typer.Option(..., "--repo", help="Git repository URL"),
    app_type: AppType = typer.Option(AppType.streamlit, "--type", help="App type"),
    branch: str | None = BRANCH,
    main_file: str | None = MAIN_FILE,
    python_version: str | None = PYTHON,
    build_command: str | None = BUILD_COMMAND,
    output_dir: str | None = OUTPUT_DIR,
    start_command: str | None = START_COMMAND,
    health_path: str | None = HEALTH_PATH,
    public: bool | None = PUBLIC,
    allowed_group: list[str] = ALLOWED,
    owner_group: list[str] = OWNERS,
    tag: list[str] = TAGS,
    hibernate: bool | None = HIBERNATE,
    hibernate_after_seconds: int | None = HIBERNATE_AFTER,
    poll: bool | None = POLL,
    poll_interval_seconds: int | None = POLL_INTERVAL,
    storage_size: str | None = STORAGE_SIZE,
    git_credential: str | None = GIT_CREDENTIAL,
    secrets_file: Path | None = typer.Option(
        None,
        "--secrets-file",
        help="Secrets TOML to set at creation ('-' for stdin)",
        allow_dash=True,
    ),
    wait: bool = wait_option("the first deploy"),
    follow: bool = FOLLOW,
    timeout: float = timeout_option(),
) -> None:
    """Create an app and start its first build."""
    s = get_state()
    payload: dict[str, Any] = {"slug": slug, "repo_url": repo, "app_type": app_type.value}
    payload.update(
        settings_payload(
            branch=branch,
            main_file=main_file,
            python_version=python_version,
            build_command=build_command,
            output_dir=output_dir,
            start_command=start_command,
            health_path=health_path,
            public=public,
            allowed_groups=allowed_group,
            owner_groups=owner_group,
            tags=tag,
            hibernate=hibernate,
            hibernate_after_seconds=hibernate_after_seconds,
            poll=poll,
            poll_interval_seconds=poll_interval_seconds,
            storage_size=storage_size,
        )
    )
    if secrets_file is not None:
        from .secrets import read_secrets

        payload["secrets_toml"] = read_secrets(secrets_file)
    if git_credential is not None:
        payload["git_credential_id"] = resolve_credential(s.client, git_credential)["id"]
    created = s.client.post("/apps", json=payload)
    _report(f"created {created['slug']} ({created['url']})")
    if wait or follow:
        created = waiting.wait_for_rollout(
            s.client,
            {**created, "current_build_id": None},
            timeout=timeout,
            follow=follow,
            progress=not s.quiet,
        )
    show_app(created)


@apps_app.command("clone")
def clone_app(
    app: str = APP_ARG,
    slug: str = typer.Argument(..., metavar="NEW_SLUG", help="The new app's slug"),
    repo: str | None = typer.Option(None, "--repo", help="Git repository URL"),
    app_type: AppType | None = typer.Option(
        None, "--type", help="App type: a clone is how an app changes type"
    ),
    branch: str | None = BRANCH,
    main_file: str | None = MAIN_FILE,
    python_version: str | None = PYTHON,
    build_command: str | None = BUILD_COMMAND,
    output_dir: str | None = OUTPUT_DIR,
    start_command: str | None = START_COMMAND,
    health_path: str | None = HEALTH_PATH,
    public: bool | None = PUBLIC,
    allowed_group: list[str] = ALLOWED,
    owner_group: list[str] = OWNERS,
    tag: list[str] = TAGS,
    hibernate: bool | None = HIBERNATE,
    hibernate_after_seconds: int | None = HIBERNATE_AFTER,
    poll: bool | None = POLL,
    poll_interval_seconds: int | None = POLL_INTERVAL,
    storage_size: str | None = STORAGE_SIZE,
    no_storage: bool = typer.Option(
        False, "--no-storage", help="No persistent volume (the source's is never copied)"
    ),
    git_credential: str | None = GIT_CREDENTIAL,
    no_git_credential: bool = typer.Option(
        False, "--no-git-credential", help="No credential (a public repository)"
    ),
    secrets_file: Path | None = typer.Option(
        None,
        "--secrets-file",
        help="Secrets TOML instead of the source's ('-' for stdin)",
        allow_dash=True,
    ),
    no_secrets: bool = typer.Option(False, "--no-secrets", help="Don't copy the source's secrets"),
    wait: bool = wait_option("the first deploy"),
    follow: bool = FOLLOW,
    timeout: float = timeout_option(),
) -> None:
    """Create an app from another one's settings, and start its first build.

    The clone gets the source's repository, branch, type and type settings,
    access, tags, hibernation and poll settings, secrets, storage size (a new,
    empty volume) and git credential (an app's own credential is copied);
    each option replaces the source's value. Not its builds, pinned commit,
    webhook or data. To change an app's type, clone it with --type, then
    delete the original; a static clone needs --no-secrets and --no-storage
    if the source has them."""
    s = get_state()
    for given, other, names in (
        (git_credential is not None, no_git_credential, "--git-credential and --no-git-credential"),
        (secrets_file is not None, no_secrets, "--secrets-file and --no-secrets"),
        (storage_size is not None, no_storage, "--storage-size and --no-storage"),
    ):
        if given and other:
            raise usage(f"{names} are exclusive")
    payload: dict[str, Any] = {"slug": slug}
    if repo is not None:
        payload["repo_url"] = repo
    if app_type is not None:
        payload["app_type"] = app_type.value
    payload.update(
        settings_payload(
            branch=branch,
            main_file=main_file,
            python_version=python_version,
            build_command=build_command,
            output_dir=output_dir,
            start_command=start_command,
            health_path=health_path,
            public=public,
            allowed_groups=allowed_group,
            owner_groups=owner_group,
            tags=tag,
            hibernate=hibernate,
            hibernate_after_seconds=hibernate_after_seconds,
            poll=poll,
            poll_interval_seconds=poll_interval_seconds,
            storage_size=storage_size,
        )
    )
    # explicit nulls: not the source's value
    if no_storage:
        payload["storage_size"] = None
    if no_secrets:
        payload["secrets_toml"] = None
    elif secrets_file is not None:
        from .secrets import read_secrets

        payload["secrets_toml"] = read_secrets(secrets_file)
    if git_credential is not None:
        payload["git_credential_id"] = resolve_credential(s.client, git_credential)["id"]
    elif no_git_credential:
        payload["git_credential_id"] = None
    source = resolve_app(s.client, app)
    created = s.client.post(f"/apps/{source['id']}/clone", json=payload)
    _report(f"cloned {source['slug']} to {created['slug']} ({created['url']})")
    if wait or follow:
        created = waiting.wait_for_rollout(
            s.client,
            {**created, "current_build_id": None},
            timeout=timeout,
            follow=follow,
            progress=not s.quiet,
        )
    show_app(created)


REBUILD_FIELDS = (
    "repo_url",
    "branch",
    "main_file",
    "python_version",
    "build_command",
    "output_dir",
    "start_command",
)


@apps_app.command("update")
def update_app(
    app: str = APP_ARG,
    repo: str | None = typer.Option(
        None,
        "--repo",
        help="Another git repository URL: the app is rebuilt from it, and its earlier "
        "builds can no longer be redeployed",
    ),
    branch: str | None = BRANCH,
    main_file: str | None = MAIN_FILE,
    python_version: str | None = PYTHON,
    build_command: str | None = BUILD_COMMAND,
    output_dir: str | None = OUTPUT_DIR,
    start_command: str | None = START_COMMAND,
    health_path: str | None = HEALTH_PATH,
    public: bool | None = PUBLIC,
    allowed_group: list[str] = ALLOWED,
    owner_group: list[str] = OWNERS,
    tag: list[str] = TAGS,
    hibernate: bool | None = HIBERNATE,
    hibernate_after_seconds: int | None = HIBERNATE_AFTER,
    poll: bool | None = POLL,
    poll_interval_seconds: int | None = POLL_INTERVAL,
    storage_size: str | None = STORAGE_SIZE,
    git_credential: str | None = GIT_CREDENTIAL,
    no_git_credential: bool = typer.Option(
        False, "--no-git-credential", help="Detach the credential (a public repository)"
    ),
    wait: bool = wait_option("the rebuild or restart, if one is needed,"),
    follow: bool = FOLLOW,
    timeout: float = timeout_option(),
) -> None:
    """Change an app's settings. Changing the repository, branch, main file,
    Python version, build command, output dir or start command triggers a
    rebuild (a new repository's credential is checked again);
    a new health path restarts the app; adding or
    growing storage restarts the app (with a few seconds of downtime);
    changing the git credential does neither (redeploy to build with it)."""
    s = get_state()
    if git_credential is not None and no_git_credential:
        raise usage("--git-credential and --no-git-credential are exclusive")
    payload = settings_payload(
        branch=branch,
        main_file=main_file,
        python_version=python_version,
        build_command=build_command,
        output_dir=output_dir,
        start_command=start_command,
        health_path=health_path,
        public=public,
        allowed_groups=allowed_group,
        owner_groups=owner_group,
        tags=tag,
        hibernate=hibernate,
        hibernate_after_seconds=hibernate_after_seconds,
        poll=poll,
        poll_interval_seconds=poll_interval_seconds,
        storage_size=storage_size,
    )
    if repo is not None:
        payload["repo_url"] = repo
    if git_credential is not None:
        payload["git_credential_id"] = resolve_credential(s.client, git_credential)["id"]
    elif no_git_credential:
        payload["git_credential_id"] = None  # an explicit null detaches it
    if not payload:
        raise usage("nothing to update: pass at least one setting (see --help)")
    before = resolve_app(s.client, app)
    updated = s.client.patch(f"/apps/{before['id']}", json=payload)
    rebuild = any(updated.get(f) != before.get(f) for f in REBUILD_FIELDS)
    # new storage or a new health path restarts a running app without a rebuild (a sleeping one
    # gets it when it wakes)
    restart = not rebuild and bool(updated.get("restart_pending"))
    if rebuild:
        _report(f"updated {updated['slug']}; rebuild scheduled")
    elif restart:
        _report(f"updated {updated['slug']}; restart scheduled")
    else:
        _report(f"updated {updated['slug']}")
    if rebuild and (wait or follow):
        updated = waiting.wait_for_rollout(
            s.client, before, timeout=timeout, follow=follow, progress=not s.quiet
        )
    elif restart and wait:
        updated = waiting.wait_for_state(
            s.client, updated, target="running", timeout=timeout, progress=not s.quiet
        )
    show_app(updated)


@apps_app.command("delete")
def delete_app(
    app: str = APP_ARG,
    yes: bool = yes_option(),
    wait: bool = wait_option("the app and its resources are gone; it"),
    timeout: float = timeout_option("5m"),
) -> None:
    """Delete an app and all its resources, including its persistent volume
    and the data on it."""
    s = get_state()
    target = resolve_app(s.client, app)
    if target.get("storage_size"):
        question = (
            f"Delete app {target['slug']} and all its resources, including its "
            f"{target['storage_size']} volume and the data on it?"
        )
    else:
        question = f"Delete app {target['slug']} and all its resources?"
    s.confirm(question, yes)
    result = s.client.delete(f"/apps/{target['id']}")
    _report(f"deleting {target['slug']}")
    if wait:
        result = waiting.wait_for_state(
            s.client, target, target="deleted", timeout=timeout, progress=not s.quiet
        )
    if s.fmt == "json":
        emit(result, "json")
    elif s.fmt == "name":
        print(target["slug"])


@apps_app.command("open")
def open_app(app: str = APP_ARG) -> None:
    """Open the app in a browser (prints the URL when non-interactive)."""
    s = get_state()
    target = resolve_app(s.client, app)
    print(target["url"])
    if s.interactive:
        webbrowser.open(target["url"])


# -- lifecycle verbs ------------------------------------------------------------


def deploy(
    app: str = APP_ARG,
    commit: str | None = typer.Option(
        None,
        "--commit",
        metavar="SHA",
        help="Build this commit (its full 40-character id) instead of the branch head, "
        "and pin the app to it",
    ),
    wait: bool = wait_option("the build and rollout"),
    follow: bool = typer.Option(
        False, "--follow", help="Stream build logs to stderr while waiting (implies --wait)"
    ),
    timeout: float = timeout_option(),
) -> None:
    """Rebuild from the head of the tracked branch and redeploy.

    With --commit, build that commit instead: the app is then pinned to it,
    so pushes and the git poll no longer redeploy it. A deploy without
    --commit unpins the app."""
    s = get_state()
    before = resolve_app(s.client, app)
    body = {"commit": commit} if commit is not None else None
    result = s.client.post(f"/apps/{before['id']}/deploy", json=body)
    _report(f"{before['slug']}: {result.get('status', 'deploy scheduled')}")
    if wait or follow:
        show_app(
            waiting.wait_for_rollout(
                s.client, before, timeout=timeout, follow=follow, progress=not s.quiet
            )
        )
    elif s.fmt == "json":
        emit(result, "json")


def previous_build(builds: list[dict], current: str | None) -> dict:
    """The succeeded build before the current one, the one `orbital
    rollback` redeploys by default (`builds` in creation order)."""
    ids = [b["id"] for b in builds]
    earlier = builds[: ids.index(current)] if current in ids else builds
    for build in reversed(earlier):
        if build.get("phase") == "succeeded" and build.get("redeployable", True):
            return build
    raise CliError(
        "no earlier build to roll back to (see `orbital builds list`)", ExitCode.NOT_FOUND
    )


def rollback(
    app: str = APP_ARG,
    build: str | None = typer.Argument(
        None,
        metavar="[BUILD]",
        help="The build to redeploy (`orbital builds list`); "
        "default: the succeeded build before the current one",
        show_default=False,
    ),
    wait: bool = wait_option("the build's image is running; it"),
    timeout: float = timeout_option("5m"),
) -> None:
    """Redeploy an earlier build, without rebuilding, and pin the app to it.

    The app's latest succeeded builds can be redeployed (5 unless the
    platform says otherwise). While pinned, pushes and the git poll don't
    redeploy the app; `orbital deploy` unpins it."""
    s = get_state()
    before = resolve_app(s.client, app)
    if build is None:
        builds = s.client.get(f"/apps/{before['id']}/builds")
        build = previous_build(builds, before.get("current_build_id"))["id"]
    result = s.client.post(f"/apps/{before['id']}/rollback", json={"build_id": build})
    _report(f"{before['slug']}: {result.get('status', 'rollback scheduled')}")
    if wait:
        show_app(
            waiting.wait_for_rollback(
                s.client, before, build, timeout=timeout, progress=not s.quiet
            )
        )
    elif s.fmt == "json":
        emit(result, "json")


def reboot(
    app: str = APP_ARG,
    wait: bool = wait_option("the app is running again; it"),
    timeout: float = timeout_option("5m"),
) -> None:
    """Restart the app without rebuilding (clears in-memory state and caches)."""
    s = get_state()
    before = resolve_app(s.client, app)
    result = s.client.post(f"/apps/{before['id']}/reboot")
    _report(f"{before['slug']}: {result.get('status', 'reboot scheduled')}")
    if wait:
        show_app(waiting.wait_for_reboot(s.client, before, timeout=timeout, progress=not s.quiet))
    elif s.fmt == "json":
        emit(result, "json")


def wake(
    app: str = APP_ARG,
    wait: bool = wait_option("the app is running; it"),
    timeout: float = timeout_option("5m"),
) -> None:
    """Wake a hibernating app."""
    s = get_state()
    target = resolve_app(s.client, app)
    result = s.client.post(f"/apps/{target['id']}/wake")
    _report(f"{target['slug']}: {result.get('status', 'waking')}")
    if wait:
        show_app(
            waiting.wait_for_state(
                s.client, target, target="running", timeout=timeout, progress=not s.quiet
            )
        )
    elif s.fmt == "json":
        emit(result, "json")


def wait_cmd(
    app: str = APP_ARG,
    target: WaitTarget = typer.Option(WaitTarget.running, "--for", help="State to wait for"),
    timeout: float = timeout_option(),
) -> None:
    """Block until the app settles in the given state (exit 8 if it fails)."""
    s = get_state()
    current = resolve_app(s.client, app)
    result = waiting.wait_for_state(
        s.client, current, target=target.value, timeout=timeout, progress=not s.quiet
    )
    if target == WaitTarget.running:
        show_app(result)


def status(app: str = APP_ARG) -> None:
    """Show an app's state, error, URL and current build (alias of `apps get`)."""
    show_app(resolve_app(get_state().client, app))


def register(app: typer.Typer) -> None:
    app.add_typer(apps_app, name="apps")
    app.command("deploy")(deploy)
    app.command("rollback")(rollback)
    app.command("reboot")(reboot)
    app.command("wake")(wake)
    app.command("wait")(wait_cmd)
    app.command("status")(status)
