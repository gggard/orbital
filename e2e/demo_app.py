"""The control plane with demo data, for the documentation screenshots
(ui/screenshots/, `make docs-screenshots`). `local_platform.py --demo` serves
this instead of `orbital.main:app`; with no cluster behind it, it fills in
what a real install would show:

- a named signed-in user, instead of auth-disabled mode's `dev@localhost`;
- build logs and app logs, as a real build and a Streamlit app print them;
- CPU and memory samples for running apps, with their full history.

Everything else is the real API on the simulated reconciler.
"""

from __future__ import annotations

import hashlib
import math
import threading
import time

from sqlalchemy import select

from orbital import db
from orbital.api.security import User, get_current_user
from orbital.k8s import inspect, metrics
from orbital.main import app
from orbital.models import App, AppState, Build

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
    image = f"registry.example.com/apps/{app_id}:{build_id}"
    if static:
        detect = "[detect] npm build: npm run build (output: dist)"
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
        "--- fetch ---",
        f"[fetch] cloning {repo} (branch {branch})",
        f"[fetch] at commit {commit}",
        detect,
        "--- buildkit ---",
        f"[build] building and pushing {image}",
        "#1 [internal] load build definition from Dockerfile.orbital",
        "#1 DONE 0.0s",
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
    cpu = 0.08 + (seed % 7) / 100 + 0.05 * math.sin(ts / 900 + phase) + 0.02 * jitter
    mem_mib = 190 + seed % 90 + 25 * math.sin(ts / 1800 + phase) + 6 * jitter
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
                if app_id not in seen:  # the full history at once
                    for k in range(metrics.MAX_SAMPLES - 1, 0, -1):
                        metrics.store.add(app_id, _sample(app_id, now - k * STEP))
                    seen.add(app_id)
                metrics.store.add(app_id, _sample(app_id, now))
        except Exception:  # noqa: BLE001 - demo data only; try again next round
            pass
        time.sleep(2)


threading.Thread(target=_feed_metrics, daemon=True, name="demo-metrics").start()
