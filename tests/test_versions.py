"""Every place that carries the release version agrees.

A release bumps the version in all of these at once, and adds its entry to
docs/CHANGELOG.md (docs/DEVELOPMENT.md, "Releasing"); a missed one fails
here instead of shipping, e.g., a chart whose default image tags point at
the previous release.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _read(path: str) -> str:
    return (ROOT / path).read_text()


def _one(pattern: str, path: str) -> str:
    found = re.findall(pattern, _read(path), re.M)
    assert found, f"no version found in {path} ({pattern})"
    assert len(set(found)) == 1, f"{path} names several versions: {sorted(set(found))}"
    return found[0]


def _latest_changelog_entry() -> str:
    entry = r"^## (\d+\.\d+\.\d+) — \d{4}-\d{2}-\d{2}$"
    found = re.findall(entry, _read("docs/CHANGELOG.md"), re.M)
    assert found, "no release entry (## X.Y.Z — YYYY-MM-DD) in docs/CHANGELOG.md"
    return found[0]


def release_versions() -> dict[str, str]:
    """Where the release version lives -> the version it says."""
    chart = yaml.safe_load(_read("deploy/chart/orbital/Chart.yaml"))
    example = yaml.safe_load(_read("deploy/chart/orbital/examples/minikube-values.yaml"))
    lock = json.loads(_read("ui/package-lock.json"))
    uv_lock = tomllib.loads(_read("uv.lock"))
    return {
        "pyproject.toml": tomllib.loads(_read("pyproject.toml"))["project"]["version"],
        "uv.lock (orbital)": next(
            p["version"] for p in uv_lock["package"] if p["name"] == "orbital"
        ),
        "src/orbital/__init__.py": _one(r'^__version__ = "([^"]+)"', "src/orbital/__init__.py"),
        "cli/src/orbital_cli/__init__.py": _one(
            r'^__version__ = "([^"]+)"', "cli/src/orbital_cli/__init__.py"
        ),
        "the orbital-platform skill (SKILL.md metadata.version)": _one(
            r"^  version: (\S+)$", "cli/src/orbital_cli/skills/orbital-platform/SKILL.md"
        ),
        "ui/package.json": json.loads(_read("ui/package.json"))["version"],
        "ui/package-lock.json": lock["version"],
        "ui/package-lock.json (root package)": lock["packages"][""]["version"],
        "Chart.yaml version": str(chart["version"]),
        "Chart.yaml appVersion": str(chart["appVersion"]),
        "examples/minikube-values.yaml controlPlane tag": str(
            example["image"]["controlPlane"]["tag"]
        ),
        "examples/minikube-values.yaml console tag": str(example["image"]["console"]["tag"]),
        "Makefile TAG": _one(r"^TAG \?= (\S+)$", "Makefile"),
        "docs/INSTALL.md": _one(r"(?:--version |TAG=|tag: )(\d+\.\d+\.\d+)", "docs/INSTALL.md"),
        # the latest release in the changelog: a release adds its entry
        "docs/CHANGELOG.md (latest entry)": _latest_changelog_entry(),
    }


def test_every_place_carries_the_same_release_version():
    versions = release_versions()
    assert len(set(versions.values())) == 1, "\n".join(f"{k}: {v}" for k, v in versions.items())


def test_the_release_version_is_semver():
    version = release_versions()["pyproject.toml"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), version
