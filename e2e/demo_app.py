"""The control plane with demo data, for the documentation screenshots
(ui/screenshots/, `make docs-screenshots`). `local_platform.py --demo` serves
this instead of `orbital.main:app`; with no cluster behind it, it fills in
what a real install would show:

- a named signed-in user, instead of auth-disabled mode's `dev@localhost`;
- the git hosts: `git ls-remote` (a git credential's access test) and
  repository inspection (simulated_git.py) answer for the demo's made-up
  repositories;
- build logs and app logs, as a real build and a Streamlit app print them:
  a failed build (local_platform.py's demo failing branch) fails resolving
  its dependencies, a running one (its slow branch) is installing them;
- CPU and memory samples for running apps, with their full history, and
  their restart counts (none).

Everything else is the real API on the simulated reconciler.
"""

from __future__ import annotations

import hashlib
import math
import threading
import time

import simulated_git
from sqlalchemy import select

from orbital import db, gitutil
from orbital.api.security import User, get_current_user
from orbital.k8s import inspect, metrics
from orbital.main import app
from orbital.models import App, AppState, Build, BuildPhase

DEMO_USER = User(email="dana@example.com", groups=["data-science"], role="admin")
app.dependency_overrides[get_current_user] = lambda: DEMO_USER


def _seed(*parts: str) -> int:
    return int(hashlib.sha256("/".join(parts).encode()).hexdigest()[:8], 16)


def _digest(*parts: str) -> str:
    return "sha256:" + hashlib.sha256("/".join(parts).encode()).hexdigest()


# -- logs --------------------------------------------------------------------------


def build_log_tail(build_id: str, settings, tail: int = 200) -> str:
    with db.session_scope() as session:
        build = session.get(Build, build_id)
        target = build and session.get(App, build.app_id)
        if build is None or target is None:
            return ""
        repo, branch, commit = target.repo_url, target.branch, build.commit_sha or ""
        app_id, static = target.id, target.app_type.value == "static"
        start_command = target.start_command if target.app_type.value == "python" else None
        phase = build.phase
    image = f"registry.example.com/apps/{app_id}:{build_id}"
    head = [
        "--- fetch ---",
        f"[fetch] cloning {repo} (branch {branch})",
        f"[fetch] at commit {commit}",
        "--- detect ---",
    ]
    build_start = [
        "--- buildkit ---",
        f"[build] building and pushing {image}",
        "#1 [internal] load build definition from Dockerfile.orbital",
        "#1 DONE 0.0s",
    ]
    install = "uv pip install --system -r /tmp/deps/requirements.txt"
    if phase == BuildPhase.failed:  # the demo's failing branch: pandas 3 doesn't resolve
        lines = [
            *head,
            "[detect] using ./requirements.txt",
            *build_start,
            "#6 [3/5] COPY ./requirements.txt /tmp/deps/requirements.txt",
            "#6 DONE 0.0s",
            f"#7 [4/5] RUN {install}",
            "#7 0.388   × No solution found when resolving dependencies:",
            "#7 0.388   ╰─▶ Because streamlit==1.51.0 depends on pandas>=1.4.0,<3 and you",
            "#7 0.388       require streamlit==1.51.0, we can conclude that you require",
            "#7 0.388       pandas>=1.4.0,<3.",
            "#7 0.388       And because you require pandas==3.0.0, we can conclude that",
            "#7 0.388       your requirements are unsatisfiable.",
            f'#7 ERROR: process "/bin/sh -c {install}" did not complete successfully: exit code: 1',
            "------",
            f" > [4/5] RUN {install}:",
            "------",
            f'ERROR: failed to solve: process "/bin/sh -c {install}" did not complete '
            "successfully: exit code: 1",
        ]
        return "\n".join(lines[-tail:])
    if phase == BuildPhase.running:  # the demo's slow branch: installing, for now
        lines = [
            *head,
            "[detect] using ./requirements.txt",
            *build_start,
            "#6 [3/5] COPY ./requirements.txt /tmp/deps/requirements.txt",
            "#6 DONE 0.0s",
            f"#7 [4/5] RUN {install}",
            "#7 0.241 Resolved 72 packages in 230ms",
            "#7 1.907 Downloading prophet (12.4MiB)",
            "#7 2.513 Downloading cmdstanpy (89.1MiB)",
        ]
        return "\n".join(lines[-tail:])
    if static:
        detect = "[detect] npm build: npm run build (output: dist, on node:24-alpine)"
        steps = [
            "#6 [build 4/5] RUN npm ci || npm install",
            "#6 4.112 added 214 packages in 4s",
            "#7 [build 5/5] RUN sh .orbital-build-command.sh",
            "#7 0.402 > handbook@1.4.0 build",
            "#7 0.402 > vite build",
            "#7 2.871 ✓ 38 modules transformed.",
            "#7 3.006 dist/index.html  1.21 kB │ gzip: 0.58 kB",
            "#8 [stage-1 2/3] COPY --from=build --chown=1000:1000 /src/dist /usr/share/nginx/html",
        ]
    elif start_command is not None:
        import json
        import shlex

        argv = [w.replace("$PORT", "8501") for w in shlex.split(start_command)]
        detect = f"[detect] using ./requirements.txt\n[detect] start command: {json.dumps(argv)}"
        steps = [
            "#6 [3/5] COPY ./requirements.txt /tmp/deps/requirements.txt",
            "#7 [4/5] RUN uv pip install --system -r /tmp/deps/requirements.txt",
            "#7 0.231 Resolved 64 packages in 203ms",
            "#7 6.418 Installed 41 packages in 402ms",
            "#7 6.418  + gradio==5.49.1",
            "#8 [5/5] COPY --chown=1000:1000 . /app",
        ]
    else:
        detect = "[detect] using ./requirements.txt"
        steps = [
            "#6 [3/5] COPY ./requirements.txt /tmp/deps/requirements.txt",
            "#7 [4/5] RUN uv pip install --system -r /tmp/deps/requirements.txt",
            "#7 0.214 Resolved 38 packages in 187ms",
            "#7 2.904 Prepared 6 packages in 2.61s",
            "#7 3.032 Installed 6 packages in 118ms",
            "#7 3.032  + altair==5.5.0",
            "#7 3.032  + plotly==6.2.0",
            "#8 [5/5] COPY --chown=1000:1000 . /app",
        ]
    lines = [
        *head,
        detect,
        *build_start,
        *steps,
        "#9 exporting to image",
        "#9 pushing layers 1.4s done",
        f"[build] pushed {image} ({_digest(build_id)})",
    ]
    return "\n".join(lines[-tail:])


def app_log_tail(app_id: str, settings, tail: int = 500) -> str:
    lines = [
        "",
        "  You can now view your Streamlit app in your browser.",
        "",
        "  URL: http://0.0.0.0:8501",
        "",
        "2026-11-30 09:12:04.318 INFO  loading data from s3://acme-analytics/sales/2026-11.parquet",
        "2026-11-30 09:12:05.902 INFO  loaded 184,212 rows in 1.58s",
        "2026-11-30 09:41:37.114 INFO  cache hit: weekly_revenue(region='EMEA')",
        "2026-11-30 10:03:52.640 INFO  cache hit: weekly_revenue(region='AMER')",
        "2026-11-30 10:18:09.027 WARNING  slow query (2.3s): pipeline_by_owner",
    ]
    return "\n".join(lines[-tail:])


def app_log_stream(app_id: str, settings, tail: int = 100):
    yield (app_log_tail(app_id, settings, tail) + "\n").encode()


# -- git hosts ---------------------------------------------------------------------


def resolve_branch_head(repo_url: str, branch: str, timeout: int = 30, auth=None) -> str:
    """The demo's repositories don't exist: every branch has a head."""
    return hashlib.sha1(f"{repo_url}#{branch}".encode()).hexdigest()


gitutil.resolve_branch_head = resolve_branch_head
simulated_git.install()

inspect.build_log_tail = build_log_tail
inspect.app_log_tail = app_log_tail
inspect.app_log_stream = app_log_stream


# -- metrics -----------------------------------------------------------------------

STEP = metrics.SAMPLE_INTERVAL  # as the real sampler: ~30 minutes of history


def _sample(app_id: str, ts: float) -> metrics.Sample:
    """A plausible, repeatable usage curve per app: a slow wave plus a
    little deterministic jitter, around an app-specific baseline."""
    seed = _seed(app_id)
    phase = (seed % 628) / 100
    jitter = (_seed(app_id, str(int(ts // STEP))) % 1000) / 1000 - 0.5
    cpu = 0.08 + (seed % 7) / 100 + 0.05 * math.sin(ts / 900 + phase) + 0.04 * jitter
    mem_mib = 190 + seed % 90 + 25 * math.sin(ts / 1800 + phase) + 14 * jitter
    return metrics.Sample(ts=ts, cpu=max(cpu, 0.01), mem=mem_mib * 1024 * 1024)


def _feed_metrics() -> None:
    # the app's startup prepares the database: don't race it (two schema
    # preparations at once lock SQLite)
    while db._SessionLocal is None:
        time.sleep(0.5)
    seen: set[str] = set()
    while True:
        try:
            with db.session_scope() as session:
                running = session.scalars(select(App.id).where(App.state == AppState.running)).all()
            now = time.time()
            for app_id in running:
                # no container restarted (the Live card's "Restarts")
                metrics.restart_counts.set(app_id, metrics.RestartInfo(0, None, None))
                if app_id not in seen:  # the full history at once
                    for k in range(metrics.MAX_SAMPLES - 1, 0, -1):
                        metrics.store.add(app_id, _sample(app_id, now - k * STEP))
                    seen.add(app_id)
                metrics.store.add(app_id, _sample(app_id, now))
        except Exception:  # noqa: BLE001 - demo data only; try again next round
            pass
        time.sleep(2)


threading.Thread(target=_feed_metrics, daemon=True, name="demo-metrics").start()


# -- the reconciler's metrics (orbital.telemetry) -----------------------------------
# The simulated reconciler (local_platform.py) runs in another process and
# moves apps along in a fraction of a second; this records what the real one
# would, for the monitoring screenshots (docs/ADMIN.md, "Monitoring"): each
# finished build with its (demo) duration, each rollout and wake with a
# realistic one, and the reconciler's passes.


def _feed_telemetry() -> None:
    from orbital import telemetry
    from orbital.models import BuildPhase

    while db._SessionLocal is None:
        time.sleep(0.5)
    telemetry.RECONCILER_LEADER.set(1)
    seen_builds: set[str] = set()
    last_state: dict[str, AppState] = {}
    before_deploying: dict[str, AppState] = {}
    rounds = 0
    while True:
        rounds += 1
        try:
            with db.session_scope() as session:
                apps = session.scalars(select(App)).all()
                finished = session.scalars(
                    select(Build).where(Build.phase.in_([BuildPhase.succeeded, BuildPhase.failed]))
                ).all()
                for build in finished:
                    if build.id not in seen_builds:
                        seen_builds.add(build.id)
                        target = session.get(App, build.app_id)
                        if target is not None:
                            telemetry.observe_build(build, target.app_type)
                for target in apps:
                    previous = last_state.get(target.id)
                    if target.state == AppState.deploying and previous != AppState.deploying:
                        before_deploying[target.id] = previous or AppState.building
                    arrived = previous not in (None, AppState.running)
                    if target.state == AppState.running and arrived:
                        came_from = before_deploying.pop(target.id, previous)
                        kind = {AppState.sleeping: "wake", AppState.building: "deploy"}.get(
                            came_from, "restart"
                        )
                        base = {"wake": 7, "deploy": 12, "restart": 9}[kind]
                        seconds = base + _seed(target.id, str(time.time() // 60)) % 20
                        telemetry.ROLLOUT_DURATION.labels(kind, "running").observe(seconds)
                    last_state[target.id] = target.state
            if rounds % 10 == 0:  # a pass every 2 s, like reconcileInterval
                pass_seconds = 0.04 + 0.01 * len(apps) + (_seed(str(time.time())) % 100) / 2000
                telemetry.TICK_DURATION.observe(pass_seconds)
                telemetry.LAST_TICK.set(time.time())
        except Exception:  # noqa: BLE001 - demo data only; try again next round
            pass
        time.sleep(0.2)  # often enough to see the simulated deploying state


threading.Thread(target=_feed_telemetry, daemon=True, name="demo-telemetry").start()
