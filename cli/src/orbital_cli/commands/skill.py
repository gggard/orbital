"""`orbital skill`: the agent skill shipped with this CLI.

The `orbital-platform` skill (SKILL.md and its references) teaches an AI
agent to drive Orbital through this CLI. It's package data, so it always
describes this very version of the CLI; `install` copies it where agents
look for skills, `show` prints it for agents that don't read skills.
"""

from __future__ import annotations

import re
import shutil
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path

import typer

from .. import __version__
from ..errors import usage
from ..output import emit, info, write_text
from ..state import get_state
from ..versioncheck import check

SKILL_NAME = "orbital-platform"
_NAME_LINE = re.compile(rf"^name:\s*{re.escape(SKILL_NAME)}\s*$", re.M)

skill_app = typer.Typer(
    help="The agent skill for this CLI: install it for an AI agent, or print it.",
    no_args_is_help=True,
)


def source() -> Traversable:
    """The packaged skill directory."""
    return files("orbital_cli") / "skills" / SKILL_NAME


def _copy(src: Traversable, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        if item.is_dir():
            _copy(item, dest / item.name)
        else:
            (dest / item.name).write_bytes(item.read_bytes())


def _is_ours(target: Path) -> bool:
    skill_md = target / "SKILL.md"
    return skill_md.is_file() and bool(_NAME_LINE.search(skill_md.read_text(errors="replace")))


def _target(user: bool, directory: Path | None) -> Path:
    if user and directory is not None:
        raise usage("--user and --dir can't be combined")
    if directory is not None:
        return directory / SKILL_NAME
    base = Path.home() if user else Path.cwd()
    return base / ".claude" / "skills" / SKILL_NAME


def install(
    user: bool = typer.Option(
        False,
        "--user",
        help="Install for every project: ~/.claude/skills/ (default: ./.claude/skills/)",
    ),
    directory: Path | None = typer.Option(
        None,
        "--dir",
        metavar="DIR",
        help="Install into DIR/orbital-platform, for an agent that reads skills from elsewhere",
        file_okay=False,
    ),
) -> None:
    """Install the orbital-platform skill where agents find it.

    \b
    Replaces an earlier copy of the skill (after a CLI upgrade, run it again),
    never anything else. Warns when the platform's version differs from this
    CLI's: the skill follows the CLI.
    """
    s = get_state()
    target = _target(user, directory)
    if target.is_symlink() or (target.exists() and not _is_ours(target)):
        raise usage(f"{target} exists and isn't the {SKILL_NAME} skill: not replacing it")
    if target.exists():
        shutil.rmtree(target)
    _copy(source(), target)

    versions = check(s.client)
    warning = versions.warning()
    if warning:
        info(warning)
    result = {
        "skill": SKILL_NAME,
        "version": __version__,
        "path": str(target),
        "version_check": versions.to_dict(),
    }
    emit(
        result,
        s.fmt,
        name_key="path",
        text=lambda r: f"{SKILL_NAME} {__version__} installed in {r['path']}",
    )


def show(
    file: str = typer.Argument(
        "SKILL.md", help="A file of the skill, e.g. references/troubleshooting.md"
    ),
) -> None:
    """Print the skill (SKILL.md), or one of its reference files.

    For an agent that doesn't read skills: have it run `orbital skill show`
    first, then the references it points to as it needs them.
    """
    parts = Path(file).parts
    if not parts or Path(file).is_absolute() or ".." in parts:
        raise usage(f"not a file of the skill: {file}")
    item = source().joinpath(*parts)
    if not item.is_file():
        raise usage(f"not a file of the skill: {file} (see `orbital skill show`)")
    write_text(item.read_text())


def path() -> None:
    """Print where the packaged skill is, e.g. to link it into an agent's
    configuration."""
    print(source())


def register(app: typer.Typer) -> None:
    skill_app.command("install")(install)
    skill_app.command("show")(show)
    skill_app.command("path")(path)
    app.add_typer(skill_app, name="skill")
