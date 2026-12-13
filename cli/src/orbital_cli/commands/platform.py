"""`orbital platform`: what the platform offers apps (GET /api/v1/platform)."""

from __future__ import annotations

from typing import Any

import typer

from ..output import emit
from ..state import get_state


def _storage(p: dict) -> str:
    s = p["storage"]
    return f"up to {s['max_size']}" if s["enabled"] else "not offered"


def _resource(kind: str) -> Any:
    def show(p: dict) -> str:
        r = p["app_resources"]
        return f"{r[kind + '_request']} (limit {r[kind + '_limit']})"

    return show


def _hibernation(p: dict) -> str:
    h = p["hibernation"]
    return f"{h['default_seconds']}s by default (max {h['max_seconds']}s)"


def _git_poll(p: dict) -> str:
    g = p["git_poll"]
    return f"{g['default_interval_seconds']}s by default (min {g['min_interval_seconds']}s)"


FIELDS: list[tuple[str, Any]] = [
    ("version", "version"),
    ("app types", lambda p: ", ".join(p["app_types"])),
    ("python", lambda p: ", ".join(p["python_versions"])),
    ("default python", "default_python_version"),
    ("app URLs", "app_url_template"),
    ("storage", _storage),
    ("cpu", _resource("cpu")),
    ("memory", _resource("memory")),
    ("hibernate after", _hibernation),
    ("git poll every", _git_poll),
]


def platform() -> None:
    """What the platform offers apps: Python versions, app URLs, storage,
    resources, hibernation and git-poll limits. Read it before writing an
    orbital.toml."""
    s = get_state()
    emit(s.client.get("/platform"), s.fmt, fields=FIELDS, name_key="version")


def register(app: typer.Typer) -> None:
    app.command("platform")(platform)
