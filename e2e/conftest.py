"""End-to-end fixtures.

Local tier (always runs): the installed `orbital` executable, driven as a
subprocess exactly like a CI job would, against a real control plane
(uvicorn, real HTTP, SQLite). Kubernetes is replaced by `SimulatedReconciler`,
which moves apps through the same state machine as the real reconciler
(SPEC §6) by writing to the control plane's database (`local_platform.py`,
shared with the console's browser tests).

Cluster tier (`test_cli_cluster.py`): only runs when ORBITAL_E2E_URL points
at a real platform (see e2e/README.md and .github/workflows/e2e.yml).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from local_platform import LocalPlatform
from local_platform import local_platform as start_local_platform

ROOT = Path(__file__).resolve().parent.parent


def orbital_executable() -> str:
    # ORBITAL_E2E_CLI: another CLI build, e.g. a previous release's (upgrade job)
    exe = (
        os.environ.get("ORBITAL_E2E_CLI")
        or shutil.which("orbital", path=str(Path(sys.executable).parent))
        or shutil.which("orbital")
    )
    if exe is None:
        pytest.exit("the `orbital` CLI is not installed: run `make cli-install`", returncode=2)
    return exe


@dataclass
class Result:
    code: int
    stdout: str
    stderr: str

    @property
    def json(self):
        return json.loads(self.stdout)

    @property
    def error(self) -> dict:
        """The JSON error object the CLI prints last on stderr."""
        return json.loads(self.stderr.strip().splitlines()[-1])["error"]


class Orbital:
    """Runs the real CLI binary with an isolated config and environment."""

    def __init__(self, url: str, home: Path, token: str | None = None):
        self.exe = orbital_executable()
        self.env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(home),
            "ORBITAL_URL": url,
            "ORBITAL_CONFIG": str(home / "orbital.toml"),
            "CI": "true",  # like a CI runner: never prompt
        }
        if token:
            self.env["ORBITAL_TOKEN"] = token

    def __call__(self, *args: str, input: str | None = None, timeout: float = 900) -> Result:
        proc = subprocess.run(
            [self.exe, *args],
            input=input,
            capture_output=True,
            text=True,
            env=self.env,
            timeout=timeout,
        )
        return Result(proc.returncode, proc.stdout, proc.stderr)


# -- local tier ----------------------------------------------------------------------


@pytest.fixture
def local_platform(tmp_path) -> Iterator[LocalPlatform]:
    pytest.importorskip("orbital.k8s", reason="control plane not installed (make cli-install)")
    try:
        with start_local_platform(tmp_path) as platform:
            yield platform
            assert not platform.reconciler.errors, platform.reconciler.errors
    except RuntimeError as e:  # the control plane didn't start
        pytest.fail(str(e))


@pytest.fixture
def orbital(local_platform, tmp_path) -> Orbital:
    home = tmp_path / "home"
    home.mkdir()
    return Orbital(local_platform.url, home)
