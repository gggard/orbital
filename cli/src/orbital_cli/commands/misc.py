"""`orbital version`, `health`, `completion`."""

from __future__ import annotations

from enum import StrEnum

import typer

from .. import __version__
from ..errors import CliError, ExitCode
from ..output import emit, info
from ..state import get_state
from ..versioncheck import check


class Shell(StrEnum):
    bash = "bash"
    zsh = "zsh"
    fish = "fish"


def version() -> None:
    """Print the CLI version and, if reachable, the platform version, and
    whether they match (same major and minor version)."""
    s = get_state()
    versions = check(s.client)
    warning = versions.warning()
    if warning:
        info(warning)
    if s.fmt == "json":
        emit({**versions.to_dict(), "url": s.settings.url}, "json")
        return
    print(f"orbital-client {__version__}")
    print(f"platform    {versions.platform or 'unreachable'} ({s.settings.url})")


def health() -> None:
    """Check the control plane's /healthz (exit 0 when healthy)."""
    s = get_state()
    data = s.client.get("/healthz")
    if data.get("status") != "ok":
        raise CliError(f"control plane unhealthy: {data}", ExitCode.ERROR)
    if s.fmt == "json":
        emit(data, "json")
    else:
        print(f"ok ({s.settings.url}, version {data.get('version')})")


def completion(shell: Shell = typer.Argument(..., help="Shell to generate the script for")) -> None:
    """Print a shell-completion script.

    \b
    bash:  eval "$(orbital completion bash)"      (add to ~/.bashrc)
    zsh:   eval "$(orbital completion zsh)"       (add to ~/.zshrc)
    fish:  orbital completion fish > ~/.config/fish/completions/orbital.fish
    """
    from typer.completion import get_completion_script

    print(
        get_completion_script(
            prog_name="orbital", complete_var="_ORBITAL_COMPLETE", shell=shell.value
        )
    )


def register(app: typer.Typer) -> None:
    app.command("version")(version)
    app.command("health")(health)
    app.command("completion")(completion)
