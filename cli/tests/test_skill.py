"""The orbital-platform agent skill agrees with the CLI it ships in.

An agent follows the skill to the letter, so a command, an option, an exit
code, an app state or an orbital.toml key that the skill names and the CLI
doesn't have is a bug. These tests read the skill's files and check each
against the code (docs/proposals/AGENT-SUPPORT.md §6).
"""

from __future__ import annotations

import json
import re
import shlex
import tomllib
from pathlib import Path

import pytest

from orbital_cli import __version__, manifest, skilldoc
from orbital_cli.commands.skill import SKILL_NAME, source
from orbital_cli.errors import ExitCode

SKILL = Path(str(source()))
OPENAPI = Path(__file__).resolve().parents[2] / "ui" / "openapi.json"
GLOBAL_OPTIONS = {"--url", "--profile", "--token", "--token-stdin", "-o", "--output"}
GLOBAL_OPTIONS |= {"--no-input", "-q", "--quiet", "-v", "--verbose", "-h", "--help"}

FENCE = re.compile(r"^```(\w*)\n(.*?)^```", re.M | re.S)
INLINE = re.compile(r"(?<!`)`(orbital [^`]+)`")


def skill_files() -> list[Path]:
    return sorted(SKILL.rglob("*.md"))


def read(name: str) -> str:
    return (SKILL / name).read_text()


def frontmatter() -> tuple[dict[str, str], str]:
    """The fields this skill's frontmatter uses (a flat reading of its YAML:
    `name`, a folded `description`, `metadata.version`) and the body."""
    text = read("SKILL.md")
    assert text.startswith("---\n")
    head, body = text[4:].split("\n---\n", 1)
    fields: dict[str, str] = {}
    key = None
    for line in head.splitlines():
        top = re.match(r"^(\w[\w-]*):\s*(.*)$", line)
        nested = re.match(r"^\s+(\w+):\s*(.+)$", line)
        if top:
            key = top[1]
            fields[key] = "" if top[2] in (">-", ">", "|") else top[2]
        elif nested and key == "metadata":
            fields[f"metadata.{nested[1]}"] = nested[2]
        elif key:
            fields[key] = (fields[key] + " " + line.strip()).strip()
    return fields, body


# -- the skill's format ---------------------------------------------------------------


def test_frontmatter_follows_the_skill_format():
    fields, body = frontmatter()
    assert fields["name"] == SKILL_NAME == SKILL.name
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", fields["name"]) and len(fields["name"]) <= 64
    assert 0 < len(fields["description"]) <= 1024
    assert "Use when" in fields["description"]  # says when to load it
    assert len(read("SKILL.md").splitlines()) < 500
    assert body.strip()


def test_version_is_the_clis():
    assert frontmatter()[0]["metadata.version"] == __version__


def test_every_reference_is_linked_and_exists():
    body = read("SKILL.md")
    linked = set(re.findall(r"references/[\w-]+\.md", body))
    present = {f"references/{p.name}" for p in (SKILL / "references").glob("*.md")}
    assert linked == present
    for path in skill_files():  # and the references link only to existing files
        for target in re.findall(r"references/[\w-]+\.md", path.read_text()):
            assert (SKILL / target).is_file(), f"{path.name} links to missing {target}"


def test_command_reference_is_current():
    assert (SKILL / "references" / "commands.md").read_text() == skilldoc.render_markdown(), (
        "the skill's references/commands.md is stale: run `make skill-doc`"
    )


# -- every command line parses --------------------------------------------------------


def command_lines() -> list[tuple[str, str]]:
    """(file, command) for every `orbital ...` the skill writes: in its shell
    code blocks, and in inline code."""
    found = []
    for path in skill_files():
        if path.name == "commands.md":  # generated from the CLI itself
            continue
        text = path.read_text()
        for lang, block in FENCE.findall(text):
            if lang in ("bash", "sh", ""):
                found += [(path.name, c) for c in _commands_in(block)]
        prose = FENCE.sub("", text)
        found += [(path.name, m) for m in INLINE.findall(prose)]
    return found


def _commands_in(block: str) -> list[str]:
    commands = []
    for line in block.splitlines():
        line = line.split(" #", 1)[0]
        for segment in re.split(r"\|\||&&|[|;]|\$\(|\)", line):
            words = segment.split()
            # an environment assignment may come first: NAME=value orbital ...
            while words and re.match(r"^[A-Z_]+=", words[0]):
                words.pop(0)
            if words and words[0] == "orbital":
                commands.append(" ".join(words))
    return commands


def _resolve(words: list[str]) -> tuple[object, list[str]]:
    """The command the words name, and the words after its name."""
    command = skilldoc.root()
    rest = list(words[1:])
    while rest and skilldoc.is_group(command) and rest[0] in command.commands:
        command = command.commands[rest.pop(0)]
    return command, rest


def _option_names(command: object) -> set[str]:
    names = set(GLOBAL_OPTIONS)
    for param in skilldoc.options(command):
        names.update(param.opts)
        names.update(param.secondary_opts)
    return names


@pytest.mark.parametrize(("source_file", "line"), command_lines())
def test_command_exists_with_its_options(source_file, line):
    words = shlex.split(line)
    command, rest = _resolve(words)
    assert not skilldoc.is_group(command), f"{source_file}: `{line}` names no command"
    known = _option_names(command)
    for word in rest:
        if word.startswith("-") and word != "-":
            assert word.split("=", 1)[0] in known, f"{source_file}: `{line}`: no option {word}"


def test_the_skill_names_commands():
    # the parametrized test above can't pass by finding nothing
    names = {" ".join(shlex.split(c)[:3]) for _, c in command_lines()}
    assert {"orbital apply -f", "orbital deploy APP", "orbital rollback APP"} <= names


def test_commands_are_found_in_every_form():
    block = "\n".join(
        [
            "X=1 orbital deploy a --wait  # note",
            "orbital logs a | tail -n 5",
            "T=$(orbital tokens create t)",
        ]
    )
    assert _commands_in(block) == [
        "orbital deploy a --wait",
        "orbital logs a",
        "orbital tokens create t",
    ]
    command, rest = _resolve(["orbital", "apps", "create", "x", "--repo", "u"])
    assert command.name == "create" and rest == ["x", "--repo", "u"]
    assert "--repo" in _option_names(command) and "--nope" not in _option_names(command)


# -- facts the skill states -------------------------------------------------------------


def test_every_tool_named_exists():
    """The MCP tools the skill names are the server's."""
    from orbital_cli.mcpserver import tool_names

    named = set()
    for path in skill_files():
        named |= set(re.findall(r"`(orbital_\w+)", path.read_text()))
    assert len(named) > 15
    assert named <= set(tool_names(allow_delete=True))
    assert set(tool_names(allow_delete=True)) <= named  # and it names every one


def test_exit_codes_are_the_clis():
    rows = re.findall(r"^\| (\d+) \|", read("SKILL.md"), re.M)
    assert sorted(int(r) for r in rows) == sorted(int(c) for c in ExitCode)


def test_app_states_are_the_apis():
    states = set(json.loads(OPENAPI.read_text())["components"]["schemas"]["AppState"]["enum"])
    sentence = re.search(r"An app's `state` is one of (.*?)\.", read("SKILL.md"), re.S)
    assert sentence, "SKILL.md must list the app states"
    assert set(re.findall(r"`(\w+)`", sentence[1])) == states
    guide = read("references/troubleshooting.md")
    named = set(re.findall(r"^## `(\w+)`", guide, re.M))  # a section per failed state
    other = guide.split("## Other states", 1)[1].split("\n## ", 1)[0]
    for first_cell in re.findall(r"^\| ([^|]+) \|", other, re.M):
        named |= set(re.findall(r"`(\w+)`", first_cell))
    assert named == states, "troubleshooting.md must say what to do in every state"


def test_every_manifest_example_is_valid():
    blocks = [b for lang, b in FENCE.findall(read("references/manifest.md")) if lang == "toml"]
    assert len(blocks) >= 4
    for block in blocks:
        spec = manifest.parse(block, "manifest.md")
        assert spec["slug"]


def test_type_specific_keys_are_the_clis():
    rows = re.findall(r"^\| `(\w+)` \| ([\w, ]+) \|", read("references/manifest.md"), re.M)
    table = {key: tuple(sorted(t.strip() for t in types.split(","))) for key, types in rows}
    assert table == {k: tuple(sorted(v)) for k, v in manifest.TYPE_KEYS.items()}


def test_manifest_keys_are_known():
    """Every key the manifest examples use is one `orbital apply` accepts:
    manifest.parse refuses unknown ones, this checks the examples cover them."""
    used: set[str] = set()
    for lang, block in FENCE.findall(read("references/manifest.md")):
        if lang == "toml":
            used |= set(tomllib.loads(block))
    assert {"slug", "repo_url", "app_type", "start_command", "build_command"} <= used
