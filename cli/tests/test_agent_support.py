"""Agent support in the CLI: `orbital platform`, the version check and
`orbital skill` (docs/proposals/AGENT-SUPPORT.md). The skill's content is
checked against the CLI in test_skill.py."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from orbital_cli import __version__, skilldoc
from orbital_cli.commands.skill import SKILL_NAME
from orbital_cli.versioncheck import VersionCheck, release

PLATFORM = {
    "version": "0.6.0",
    "app_types": ["streamlit", "static", "python"],
    "python_versions": ["3.12", "3.13"],
    "default_python_version": "3.12",
    "app_url_template": "https://{slug}.apps.example.com",
    "storage": {"enabled": True, "max_size": "10Gi"},
    "app_resources": {
        "cpu_request": "250m",
        "cpu_limit": "1",
        "memory_request": "512Mi",
        "memory_limit": "2Gi",
    },
    "hibernation": {"default_seconds": 43200, "max_seconds": 604800},
    "git_poll": {"default_interval_seconds": 600, "min_interval_seconds": 60},
}


def _release_like_ours(patch: int = 99) -> str:
    major, minor = release(__version__) or (0, 0)
    return f"{major}.{minor}.{patch}"


# -- orbital platform -----------------------------------------------------------------


def test_platform_json_is_the_api_response(cli, api):
    api.on("GET", "/api/v1/platform", PLATFORM)
    result = cli("platform")
    assert result.exit_code == 0
    assert json.loads(result.stdout) == PLATFORM


def test_platform_table(cli, api):
    api.on("GET", "/api/v1/platform", PLATFORM)
    out = cli("-o", "table", "platform").stdout
    assert "3.12, 3.13" in out
    assert "https://{slug}.apps.example.com" in out
    assert "up to 10Gi" in out
    assert "250m (limit 1)" in out and "512Mi (limit 2Gi)" in out
    assert "43200s by default (max 604800s)" in out
    assert "600s by default (min 60s)" in out


def test_platform_without_storage(cli, api):
    api.on(
        "GET", "/api/v1/platform", {**PLATFORM, "storage": {"enabled": False, "max_size": "1Gi"}}
    )
    assert "not offered" in cli("-o", "table", "platform").stdout


def test_platform_name_format_prints_the_version(cli, api):
    api.on("GET", "/api/v1/platform", PLATFORM)
    assert cli("-o", "name", "platform").stdout == "0.6.0\n"


# -- the version check ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("cli_version", "platform", "match"),
    [
        ("0.6.0", "0.6.0", True),
        ("0.6.0", "0.6.3", True),  # a patch is fine
        ("0.6.0", "v0.6.1", True),
        ("0.6.0", "0.7.0", False),
        ("0.6.0", "1.6.0", False),
        ("0.6.0", None, None),  # unreachable
        ("0.6.0", "dev", None),  # nothing to compare with
    ],
)
def test_versions_match_on_major_and_minor(cli_version, platform, match):
    assert VersionCheck(cli_version, platform).match is match


def test_warning_only_on_a_mismatch():
    assert VersionCheck("0.6.0", "0.6.2").warning() is None
    assert VersionCheck("0.6.0", None).warning() is None
    warning = VersionCheck("0.6.0", "0.7.1").warning()
    assert warning is not None
    assert "0.6.0" in warning and "0.7.1" in warning
    assert "pipx install 'orbital-client==0.7.*'" in warning


def test_release():
    assert release("0.6.0") == (0, 6)
    assert release("v12.3.4rc1") == (12, 3)
    assert release("main") is None


def test_version_matching(cli, api):
    api.on("GET", "/healthz", {"status": "ok", "version": _release_like_ours()})
    result = cli("version")
    assert json.loads(result.stdout)["match"] is True
    assert result.stderr == ""


def test_version_unreachable_has_no_match(cli, api):
    api.on("GET", "/healthz", (503, {"detail": "down"}))
    result = cli("version")
    data = json.loads(result.stdout)
    assert data["platform"] is None and data["match"] is None
    assert result.stderr == ""


def test_version_without_a_version_from_the_platform(cli, api):
    api.on("GET", "/healthz", {"status": "ok"})
    assert json.loads(cli("version").stdout)["platform"] is None


# -- orbital skill ---------------------------------------------------------------------


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.fixture
def project(tmp_path, monkeypatch) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    return project


def _installed(target: Path) -> None:
    assert (target / "SKILL.md").is_file()
    assert (target / "references" / "troubleshooting.md").is_file()
    assert (target / "references" / "commands.md").read_text() == skilldoc.render_markdown()


def test_install_in_the_project_by_default(cli, api, project, home):
    api.on("GET", "/healthz", {"status": "ok", "version": _release_like_ours(0)})
    result = cli("skill", "install")
    assert result.exit_code == 0, result.output
    target = project / ".claude" / "skills" / SKILL_NAME
    _installed(target)
    assert json.loads(result.stdout) == {
        "skill": SKILL_NAME,
        "version": __version__,
        "path": str(target),
        "version_check": {"cli": __version__, "platform": _release_like_ours(0), "match": True},
    }
    assert result.stderr == ""
    assert not (home / ".claude").exists()


def test_install_for_the_user(cli, api, project, home):
    api.on("GET", "/healthz", (503, {}))
    result = cli("-o", "table", "skill", "install", "--user")
    assert result.exit_code == 0, result.output
    target = home / ".claude" / "skills" / SKILL_NAME
    _installed(target)
    assert result.stdout == f"{SKILL_NAME} {__version__} installed in {target}\n"


def test_install_into_a_directory(cli, api, tmp_path, project):
    api.on("GET", "/healthz", (503, {}))
    result = cli("-o", "name", "skill", "install", "--dir", str(tmp_path / "agent-skills"))
    assert result.exit_code == 0, result.output
    target = tmp_path / "agent-skills" / SKILL_NAME
    _installed(target)
    assert result.stdout == f"{target}\n"


def test_install_warns_on_a_version_mismatch_and_installs_anyway(cli, api, project, home):
    api.on("GET", "/healthz", {"status": "ok", "version": "99.0.0"})
    result = cli("skill", "install")
    assert result.exit_code == 0
    assert "warning: this CLI is" in result.stderr and "99.0.0" in result.stderr
    assert json.loads(result.stdout)["version_check"]["match"] is False
    _installed(project / ".claude" / "skills" / SKILL_NAME)


def test_install_replaces_an_earlier_copy(cli, api, project, home):
    api.on("GET", "/healthz", (503, {}))
    target = project / ".claude" / "skills" / SKILL_NAME
    (target / "references").mkdir(parents=True)
    (target / "SKILL.md").write_text("---\nname: orbital-platform\n---\nold\n")
    (target / "references" / "gone.md").write_text("from an older release")
    assert cli("skill", "install").exit_code == 0
    _installed(target)
    assert not (target / "references" / "gone.md").exists()


@pytest.mark.parametrize("content", [None, "---\nname: something-else\n---\n"])
def test_install_never_replaces_anything_else(cli, api, project, home, content):
    api.on("GET", "/healthz", (503, {}))
    target = project / ".claude" / "skills" / SKILL_NAME
    target.mkdir(parents=True)
    (target / "notes.txt").write_text("mine")
    if content is not None:
        (target / "SKILL.md").write_text(content)
    result = cli("skill", "install")
    assert result.exit_code == 2
    assert "isn't the orbital-platform skill" in result.stderr
    assert (target / "notes.txt").read_text() == "mine"


def test_install_never_follows_a_link(cli, api, project, home, tmp_path):
    api.on("GET", "/healthz", (503, {}))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (project / ".claude" / "skills").mkdir(parents=True)
    (project / ".claude" / "skills" / SKILL_NAME).symlink_to(elsewhere)
    assert cli("skill", "install").exit_code == 2
    assert list(elsewhere.iterdir()) == []


def test_install_user_and_dir_are_exclusive(cli, api, project, home, tmp_path):
    result = cli("skill", "install", "--user", "--dir", str(tmp_path))
    assert result.exit_code == 2
    assert "can't be combined" in result.stderr


def test_show_prints_the_skill(cli):
    result = cli("skill", "show")
    assert result.exit_code == 0
    assert result.stdout.startswith("---\nname: orbital-platform\n")


def test_show_prints_a_reference(cli):
    result = cli("skill", "show", "references/troubleshooting.md")
    assert result.exit_code == 0
    assert result.stdout.startswith("# Troubleshooting")


@pytest.mark.parametrize(
    "path", ["references/nope.md", "../__init__.py", "/etc/passwd", "references", ""]
)
def test_show_only_the_skills_files(cli, path):
    result = cli("skill", "show", path)
    assert result.exit_code == 2
    assert "not a file of the skill" in result.stderr


def test_path(cli):
    result = cli("skill", "path")
    assert result.exit_code == 0
    assert (Path(result.stdout.strip()) / "SKILL.md").is_file()


# -- make skill-doc --------------------------------------------------------------------


def test_skill_doc_leaves_out_admin_and_completion():
    rendered = skilldoc.render_markdown()
    assert "## orbital apps create" in rendered
    assert "## orbital admin" not in rendered and "## orbital completion" not in rendered
    assert "| `--type <streamlit\\|static\\|python>` |" in rendered


def test_skill_doc_main(capsys, tmp_path, monkeypatch):
    assert skilldoc.main([]) == 0
    assert capsys.readouterr().out == skilldoc.render_markdown()
    doc = tmp_path / "commands.md"
    monkeypatch.setattr(skilldoc, "DOC_PATH", doc)
    assert skilldoc.main(["--write"]) == 0
    assert doc.read_text() == skilldoc.render_markdown()
    assert skilldoc.main(["--check"]) == 2
