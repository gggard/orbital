"""The skill's command reference, generated from the CLI itself.

`references/commands.md` of the orbital-platform skill lists every command
and option, so it can't drift from the CLI: it's rendered here from the
Click command tree, and cli/tests/test_skill.py fails when the file is
stale. Regenerate it with `make skill-doc`
(`python -m orbital_cli.skilldoc --write`).
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import typer.main

from .main import app

DOC_PATH = Path(__file__).parent / "skills" / "orbital-platform" / "references" / "commands.md"

HEADER = """\
# Command reference

Generated from the CLI by `make skill-doc`: don't edit by hand. Every
command also prints its own help with `-h`.

Global options, accepted anywhere on the command line: `--url URL`,
`--profile NAME`, `-o, --output table|json|name`, `--no-input`, `-q,
--quiet`, `-v, --verbose` (and `--token`, `--token-stdin`: prefer
`ORBITAL_TOKEN`).
"""

# Typer builds on its own copy of Click, so Click's classes are told apart by
# what they have (a group has `commands`) and say (`param_type_name`).


# not for agents: admin commands (left out of the skill by design) and
# shell completion
EXCLUDED = frozenset({"admin", "completion"})


def root() -> Any:
    """The root command group, as Click sees it."""
    return typer.main.get_command(app)


def is_group(command: Any) -> bool:
    return isinstance(getattr(command, "commands", None), dict)


def options(command: Any) -> list[Any]:
    return [p for p in command.params if p.param_type_name == "option"]


def leaves(group: Any, prefix: tuple[str, ...] = ()) -> Iterator[tuple[str, Any]]:
    """(full name, command) for every runnable command, in name order."""
    for name in sorted(group.commands):
        command = group.commands[name]
        if command.hidden or (not prefix and name in EXCLUDED):
            continue
        path = (*prefix, name)
        if is_group(command):
            yield from leaves(command, path)
        else:
            yield " ".join(path), command


def _one_line(text: str | None) -> str:
    return " ".join((text or "").split()).replace("|", "\\|")


def _first_paragraph(text: str | None) -> str:
    paragraph = (text or "").strip().split("\n\n", 1)[0]
    return _one_line(paragraph.replace("\b", ""))


def _usage(name: str, command: Any) -> str:
    args = []
    for param in command.params:
        if param.param_type_name == "argument":
            arg = param.name.upper()
            args.append(arg if param.required else f"[{arg}]")
    return " ".join(["orbital", name, *args, "[OPTIONS]"])


def _option_row(param: Any, ctx: Any) -> str:
    """The option as `-h` shows it: its flags and value, its help, default
    and choices."""
    flags, text = param.get_help_record(ctx)
    flags = flags.replace("|", "\\|")
    return f"| `{flags}` | {_one_line(text)} |"


def render_command(name: str, command: Any) -> str:
    lines = [f"## orbital {name}", "", f"`{_usage(name, command)}`", ""]
    summary = _first_paragraph(command.help)
    if summary:
        lines += [summary, ""]
    ctx = command.context_class(command, info_name=name.split()[-1])
    shown = [p for p in options(command) if p.name != "help" and not p.hidden]
    if shown:
        lines += ["| Option | |", "|---|---|", *(_option_row(p, ctx) for p in shown), ""]
    return "\n".join(lines)


def render_markdown() -> str:
    sections = [render_command(name, command) for name, command in leaves(root())]
    return HEADER + "\n" + "\n".join(sections)


def main(argv: list[str]) -> int:
    if argv == ["--write"]:
        DOC_PATH.write_text(render_markdown())
        return 0
    if argv:
        print("usage: python -m orbital_cli.skilldoc [--write]", file=sys.stderr)
        return 2
    sys.stdout.write(render_markdown())
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
