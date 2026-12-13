"""The demo control plane (demo_app.py) for the demo film (film_platform.py):
a running build's log grows with the build's age, as BuildKit's output
would, instead of appearing whole."""

from __future__ import annotations

import os
from datetime import UTC, datetime

import demo_app
from demo_app import app  # noqa: F401 - what uvicorn serves

from orbital import db
from orbital.k8s import inspect
from orbital.models import Build, BuildPhase, ensure_aware

BUILD_SECONDS = float(os.environ.get("ORBITAL_FILM_BUILD_SECONDS", "12"))


def build_log_tail(build_id: str, settings, tail: int = 200) -> str:
    text = demo_app.build_log_tail(build_id, settings, tail)
    with db.session_scope() as session:
        build = session.get(Build, build_id)
        if build is None or build.phase != BuildPhase.running:
            return text
        age = (datetime.now(UTC) - ensure_aware(build.created_at)).total_seconds()
    lines = text.split("\n")
    shown = max(3, round(len(lines) * min(age / BUILD_SECONDS, 0.95)))
    return "\n".join(lines[:shown])


inspect.build_log_tail = build_log_tail
