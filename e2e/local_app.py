"""The control plane as `local_platform.py` serves it (without `--demo`):
orbital.main's app, with what needs a cluster or the network simulated:

- the git hosts that repository inspection talks to (simulated_git.py), so
  the console's New app dialog can inspect the made-up repositories of the
  browser tests without any network;
- build logs (`GET /apps/{id}/builds/{build_id}/logs`): a short log in the
  format k8s/inspect.py writes (a `--- fetch ---`, `--- detect ---` and
  `--- buildkit ---` section), ending as the build did: pushed, failed
  (SimulatedReconciler fails a branch named "broken") or still running.
  Without it the endpoint would try to reach a cluster and answer 500.
"""

from __future__ import annotations

import simulated_git

from orbital import db
from orbital.k8s import inspect
from orbital.main import app
from orbital.models import App, Build, BuildPhase

simulated_git.install()


def build_log_tail(build_id: str, settings, tail: int = 200) -> str:
    with db.session_scope() as session:
        build = session.get(Build, build_id)
        target = build and session.get(App, build.app_id)
        if build is None or target is None:
            return ""
        repo, branch = build.repo_url or target.repo_url, target.branch
        commit, phase = build.commit_sha or "", build.phase
        image = f"registry.local/app-{target.id}:{build.id}"
    lines = [
        "--- fetch ---",
        f"[fetch] cloning {repo} (branch {branch})",
        f"[fetch] at commit {commit}",
        "--- detect ---",
        "[detect] simulated: no dependency detection on the local platform",
        "--- buildkit ---",
        f"[build] building and pushing {image}",
        "#1 [internal] load build definition from Dockerfile.orbital",
    ]
    if phase == BuildPhase.failed:
        lines += [
            "#7 [4/5] RUN uv pip install --system -r /tmp/deps/requirements.txt",
            "#7 ERROR: simulated: pip install failed: exit code: 1",
        ]
    elif phase == BuildPhase.succeeded:
        lines += [
            "#8 [5/5] COPY --chown=1000:1000 . /app",
            f"[build] pushed {image}",
        ]
    return "\n".join(lines[-tail:])


inspect.build_log_tail = build_log_tail

__all__ = ["app"]
