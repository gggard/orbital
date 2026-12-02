"""`orbital credentials list|create|delete`: access to private git
repositories (an HTTPS token or an SSH deploy key). Apps use one with
`apps create/update --git-credential NAME` or `git_credential` in
orbital.toml.

Secrets come from environment variables (ORBITAL_GIT_TOKEN,
ORBITAL_GIT_PRIVATE_KEY, ORBITAL_GIT_KNOWN_HOSTS: what a CI secret store
provides), files or stdin, or a hidden prompt - never from a command-line
argument, where they'd end up in shell history and process listings. The
API never returns them.
"""

from __future__ import annotations

import os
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

# where a new credential's secret comes from when no file is given
TOKEN_ENV = "ORBITAL_GIT_TOKEN"
PRIVATE_KEY_ENV = "ORBITAL_GIT_PRIVATE_KEY"
KNOWN_HOSTS_ENV = "ORBITAL_GIT_KNOWN_HOSTS"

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


def _env(name: str) -> str | None:
    """An environment variable's value; set but empty counts as unset."""
    return os.environ.get(name) or None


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
        help=f"HTTPS token: a file holding it, or '-' for stdin "
        f"[default: ${TOKEN_ENV}, else a prompt]",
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
        help=f"SSH deploy key: the unencrypted private key file ('-' for stdin) "
        f"[default: ${PRIVATE_KEY_ENV}]",
        allow_dash=True,
    ),
    known_hosts_file: Path | None = typer.Option(
        None,
        "--known-hosts-file",
        help=f"SSH deploy key: the host's known_hosts lines (ssh-keyscan HOST > FILE) "
        f"[default: ${KNOWN_HOSTS_ENV}]",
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
    """Create a credential: an HTTPS token ($ORBITAL_GIT_TOKEN, --token-file
    or a prompt) or an SSH deploy key ($ORBITAL_GIT_PRIVATE_KEY or
    --private-key-file, with $ORBITAL_GIT_KNOWN_HOSTS or --known-hosts-file).
    A file given explicitly wins over the environment."""
    s = get_state()
    if group and platform:
        raise usage("--group and --platform are exclusive")
    payload: dict[str, Any] = {"name": name, "host": host}
    if _wants_deploy_key(token_file, private_key_file):
        if token_file is not None or username is not None:
            raise usage("--token-file/--username are for HTTPS tokens, not SSH deploy keys")
        payload |= _deploy_key(private_key_file, known_hosts_file)
    else:
        if known_hosts_file is not None:
            raise usage("--known-hosts-file is for SSH deploy keys (with --private-key-file)")
        payload |= {"kind": "https_token", "token": _token(token_file, s.interactive)}
        if username is not None:
            payload["username"] = username
    if platform:
        payload["scope"] = "platform"
    elif group:
        payload |= {"scope": "group", "owner_groups": group}
    _show_created(s.client.post("/git-credentials", json=payload))


def _from_file_or_env(path: Path | None, what: str, env: str) -> str | None:
    """The file's content if one is given (wins), else the variable's."""
    return _read(path, what) if path is not None else _env(env)


def _deploy_key(private_key_file: Path | None, known_hosts_file: Path | None) -> dict[str, Any]:
    if str(private_key_file) == str(known_hosts_file) == "-":
        raise usage("only one of the files can be read from stdin")
    known_hosts = _from_file_or_env(known_hosts_file, "known_hosts", KNOWN_HOSTS_ENV)
    if known_hosts is None:
        raise usage(
            f"an SSH deploy key needs the host's known_hosts lines: set {KNOWN_HOSTS_ENV} "
            "or pass --known-hosts-file (ssh-keyscan HOST > FILE)"
        )
    private_key = _from_file_or_env(private_key_file, "private key", PRIVATE_KEY_ENV)
    return {"kind": "ssh_key", "private_key": private_key, "known_hosts": known_hosts}


def _token(token_file: Path | None, interactive: bool) -> str:
    token = _from_file_or_env(token_file, "token", TOKEN_ENV)
    if token is None and interactive:
        token = typer.prompt("Token", hide_input=True, err=True)
    if token is None:
        raise usage(f"pass the token in {TOKEN_ENV}, or with --token-file FILE ('-' for stdin)")
    return token.strip()


def _show_created(created: dict) -> None:
    s = get_state()
    if s.fmt == "json":
        emit(created, "json")
    elif s.fmt == "name":
        print(created["name"])
    else:
        emit(created, s.fmt, fields=[(c.header.lower(), c.get) for c in CREDENTIAL_COLUMNS])
        if not s.quiet:
            info(f"use it with: orbital apps create|update ... --git-credential {created['name']}")


def _wants_deploy_key(token_file: Path | None, private_key_file: Path | None) -> bool:
    """A deploy key or a token? The file given says; without one, the
    environment variable that's set (not both: that's ambiguous)."""
    if private_key_file is not None or token_file is not None:
        return private_key_file is not None
    has_key, has_token = _env(PRIVATE_KEY_ENV) is not None, _env(TOKEN_ENV) is not None
    if has_key and has_token:
        raise usage(
            f"both {TOKEN_ENV} and {PRIVATE_KEY_ENV} are set: unset one, "
            "or pass --token-file or --private-key-file"
        )
    return has_key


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
