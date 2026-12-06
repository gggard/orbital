"""The demo platform at a film's pace, for the landing page's demo film
(ui/screenshots/film.spec.ts, `make docs-film`).

`local_platform.py --demo` moves an app through a build in one tick (0.3 s),
too fast for a viewer to see it building. This runs the same platform with
two changes, so the film can show a build as it happens:

- builds take `ORBITAL_FILM_BUILD_SECONDS` (default 12) and rollouts
  `ORBITAL_FILM_ROLLOUT_SECONDS` (default 3): while a build is younger, or
  an app has been deploying for less, the simulated reconciler skips its
  tick. A finished build's times are the real ones;
- a running build's log grows with its age (film_app.py), as BuildKit's
  output would.

    python e2e/film_platform.py --port 8766
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import types
from datetime import UTC, datetime

import local_platform

BUILD_SECONDS = float(os.environ.setdefault("ORBITAL_FILM_BUILD_SECONDS", "12"))
ROLLOUT_SECONDS = float(os.environ.setdefault("ORBITAL_FILM_ROLLOUT_SECONDS", "3"))


class FilmReconciler(local_platform.SimulatedReconciler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.deploying_since: dict[str, float] = {}

    def _hold(self) -> bool:
        """Whether a build or a rollout still has time to run."""
        from sqlalchemy import select

        from orbital.models import App, AppState, Build, ensure_aware

        now = time.monotonic()
        with self.Session() as session:
            apps = session.scalars(select(App)).all()
            deploying = {a.id for a in apps if a.state == AppState.deploying}
            for gone in self.deploying_since.keys() - deploying:
                del self.deploying_since[gone]
            for app in apps:
                if app.state == AppState.building and app.current_build_id:
                    build = session.get(Build, app.current_build_id)
                    age = datetime.now(UTC) - ensure_aware(build.created_at)
                    if age.total_seconds() < BUILD_SECONDS:
                        return True
                if app.id in deploying:
                    since = self.deploying_since.setdefault(app.id, now)
                    if now - since < ROLLOUT_SECONDS:
                        return True
        return False

    def step(self) -> None:
        if self._hold():
            return
        super().step()
        # the demo dates builds as long as a real one; the film's took this long
        from sqlalchemy import select

        from orbital.models import App, Build, ensure_aware

        now = datetime.now(UTC)
        with self.Session.begin() as session:
            for build in session.scalars(select(Build).where(Build.finished_at.is_not(None))):
                if ensure_aware(build.finished_at) > now:
                    build.finished_at = now
                    serving = select(App).where(App.deployed_build_id == build.id)
                    for app in session.scalars(serving):
                        app.deployed_at = now


def _popen(args, **kwargs):
    """local_platform's control plane, serving film_app instead of demo_app."""
    args = ["film_app:app" if a == "demo_app:app" else a for a in args]
    return subprocess.Popen(args, **kwargs)


if __name__ == "__main__":
    local_platform.SimulatedReconciler = FilmReconciler
    local_platform.subprocess = types.SimpleNamespace(Popen=_popen, STDOUT=subprocess.STDOUT)
    sys.argv.append("--demo")
    sys.exit(local_platform.main())
