"""`orbital credentials list|create|delete`: access to private git
repositories (an HTTPS token or an SSH deploy key). Apps use one with
`apps create/update --git-credential NAME` or `git_credential` in
orbital.toml.

Secrets are read from files or stdin (or a hidden prompt), never from a
command-line argument, where they'd end up in shell history and process
listings; the API never returns them.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import typer

from ..errors import usage
from ..output import Column, ago, col, emit, info
from ..resolve import resolve_credential
from ..state import get_state
from .common import yes_option

credentials_app = typer.Typer(
    help="Manage access to private git repositories (tokens and deploy keys).",
    no_args_is_help=True,
)

KINDS = {"https_token": "token", "ssh_key": "ssh key"}

CREDENTIAL_COLUMNS = [
    col("NAME", "name"),
    Column("KIND", lambda c: KINDS.get(str(c.get("kind")), c.get("kind"))),
    col("HOST", "host"),
    Column(
        "SCOPE",
        lambda c: (
            "group:" + ",".join(c.get("owner_groups") or [])
            if c.get("scope") == "group"
            else c.get("scope")
        ),
    ),
    col("APPS", "apps"),
    col("CREATED BY", "created_by"),
    Column("LAST USED", lambda c: ago(c.get("last_used_at")) if c.get("last_used_at") else None),
]


def _read(path: Path, what: str) -> str:
    if str(path) == "-":
        return sys.stdin.read()
    try:
        return path.read_text()
    except OSError as e:
        raise usage(f"cannot read the {what} file {path}: {e.strerror}") from e


@credentials_app.command("list")
def list_credentials() -> None:
    """List the credentials you can see (their secrets are never shown)."""
    s = get_state()
    emit(
        s.client.get("/git-credentials"),
        s.fmt,
        columns=CREDENTIAL_COLUMNS,
        name_key="name",
        empty="No git credentials.",
    )


@credentials_app.command("create")
def create_credential(
    name: str = typer.Argument(..., help="Unique name, used by --git-credential NAME"),
    host: str = typer.Option(
        ..., "--host", help="Git host it's for, e.g. github.com; it's only ever sent there"
    ),
    token_file: Path | None = typer.Option(
        None,
        "--token-file",
        help="HTTPS token: a file holding it, or '-' for stdin [default: prompt]",
        allow_dash=True,
    ),
    username: str | None = typer.Option(
        None,
        "--username",
        help="User name sent with the token [default: x-access-token; GitLab: oauth2]",
    ),
    private_key_file: Path | None = typer.Option(
        None,
        "--private-key-file",
        help="SSH deploy key: the unencrypted private key file ('-' for stdin)",
        allow_dash=True,
    ),
    known_hosts_file: Path | None = typer.Option(
        None,
        "--known-hosts-file",
        help="SSH deploy key: the host's known_hosts lines (ssh-keyscan HOST > FILE)",
    ),
    group: list[str] = typer.Option(
        None,
        "--group",
        metavar="GROUP",
        help="Share with the apps of this group (repeatable) "
        "[default: for one app, attached by you]",
    ),
    platform: bool = typer.Option(False, "--platform", help="Usable by every app (admins only)"),
) -> None:
    """Create a credential: an HTTPS token (--token-file, or a prompt) or an
    SSH deploy key (--private-key-file and --known-hosts-file)."""
    s = get_state()
    if group and platform:
        raise usage("--group and --platform are exclusive")
    payload: dict[str, Any] = {"name": name, "host": host}
    if private_key_file is not None:
        if token_file is not None or username is not None:
            raise usage("--token-file/--username are for HTTPS tokens, not SSH deploy keys")
        if known_hosts_file is None:
            raise usage("an SSH deploy key needs --known-hosts-file (ssh-keyscan HOST > FILE)")
        if str(private_key_file) == "-" and str(known_hosts_file) == "-":
            raise usage("only one of the files can be read from stdin")
        payload |= {
            "kind": "ssh_key",
            "private_key": _read(private_key_file, "private key"),
            "known_hosts": _read(known_hosts_file, "known_hosts"),
        }
    else:
        if known_hosts_file is not None:
            raise usage("--known-hosts-file is for SSH deploy keys (with --private-key-file)")
        if token_file is not None:
            token = _read(token_file, "token")
        elif s.interactive:
            token = typer.prompt("Token", hide_input=True, err=True)
        else:
            raise usage("pass the token with --token-file FILE (or '-' for stdin)")
        payload |= {"kind": "https_token", "token": token.strip()}
        if username is not None:
            payload["username"] = username
    if platform:
        payload["scope"] = "platform"
    elif group:
        payload |= {"scope": "group", "owner_groups": group}
    created = s.client.post("/git-credentials", json=payload)
    if s.fmt == "json":
        emit(created, "json")
    elif s.fmt == "name":
        print(created["name"])
    else:
        emit(created, s.fmt, fields=[(c.header.lower(), c.get) for c in CREDENTIAL_COLUMNS])
        if not s.quiet:
            info(f"use it with: orbital apps create|update ... --git-credential {name}")


@credentials_app.command("delete")
def delete_credential(
    credential: str = typer.Argument(..., metavar="NAME", help="Credential name or id"),
    yes: bool = yes_option(),
) -> None:
    """Delete a credential. Refused (exit 5) while an app uses it."""
    s = get_state()
    target = resolve_credential(s.client, credential)
    s.confirm(f"Delete git credential {target['name']}?", yes)
    result = s.client.delete(f"/git-credentials/{target['id']}")
    if s.fmt == "json":
        emit(result, "json")
    elif s.fmt == "name":
        print(target["name"])
    elif not s.quiet:
        info(f"git credential {target['name']} deleted")


def register(app: typer.Typer) -> None:
    app.add_typer(credentials_app, name="credentials")
