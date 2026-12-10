"""`orbital mcp`: serve Orbital's tools to an AI agent over MCP (stdio)."""

from __future__ import annotations

import typer

from ..errors import CliError, ExitCode
from ..output import info
from ..state import get_state
from ..versioncheck import check

INSTALL_HINT = "pipx install 'orbital-client[mcp]'"


def mcp(
    read_only: bool = typer.Option(
        False, "--read-only", help="Serve the read tools only: look and diagnose, change nothing"
    ),
    allow_delete: bool = typer.Option(
        False, "--allow-delete", help="Also serve orbital_delete_app (off by default)"
    ),
) -> None:
    """Serve Orbital to an AI agent as MCP tools, on stdin/stdout.

    \b
    Your agent's MCP client starts this command; it uses this CLI's URL and
    token (ORBITAL_URL, ORBITAL_TOKEN, or --profile) and opens no port.
    Needs the mcp extra: pipx install 'orbital-client[mcp]'.
    Claude Code: claude mcp add orbital-platform -- orbital mcp
    """
    try:
        from ..mcpserver import build_server
    except ImportError as e:  # the mcp extra isn't installed
        raise CliError(f"the MCP server needs the mcp extra: {INSTALL_HINT}", ExitCode.USAGE) from e
    s = get_state()
    versions = check(s.client)
    warning = versions.warning()
    if warning:
        info(warning)  # stderr: stdout carries the protocol
    server = build_server(s.client, versions, read_only=read_only, allow_delete=allow_delete)
    server.run("stdio")


def register(app: typer.Typer) -> None:
    app.command("mcp")(mcp)
