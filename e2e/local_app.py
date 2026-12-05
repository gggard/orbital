"""The control plane as `local_platform.py` serves it (without `--demo`):
orbital.main's app, with the git hosts that repository inspection talks to
simulated (simulated_git.py), so the console's New app dialog can inspect
the made-up repositories of the browser tests without any network."""

from __future__ import annotations

import simulated_git

from orbital.main import app

simulated_git.install()

__all__ = ["app"]
