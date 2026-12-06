"""A local Orbital platform: a real control plane (uvicorn, real HTTP, SQLite)
with Kubernetes replaced by `SimulatedReconciler`, which moves apps through
the same state machine as the real reconciler (SPEC §6) by writing to the
control plane's database.

Git hosts are simulated too, for repository inspection (simulated_git.py:
which made-up repository URLs give which answer).

Used by the local e2e tier (`conftest.py`'s `local_platform` fixture) and,
run as a script, by the console's browser tests (ui/playwright.config.ts):

    python e2e/local_platform.py --port 8765

serves until interrupted (SIGINT/SIGTERM). With `--demo`, the documentation
screenshots' platform (ui/screenshots/): realistic commits, build durations,
logs, metrics and a named user (demo_app.py).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class SimulatedReconciler(threading.Thread):
    """Stands in for orbital.k8s.reconciler (which needs a cluster), writing
    the same state transitions to the database:

    pending deploy -> building (new Build row, of the pinned commit if the
    app has one, with the deploy's trigger) -> deploying (the build's commit
    message and author recorded, the app's deployed build set) -> running,
    or build_failed when the branch is named "broken"; pending rollback (the
    API set the earlier build's image) -> deploying (deployed build: that
    one) -> running; pending reboot or
    new secrets or storage (restart_pending) -> deploying -> running; wake request on
    a sleeping app -> deploying -> running; pending delete -> row removed.
    Apps whose slug starts with "frozen" are never touched (to exercise
    --wait timeouts).

    In demo mode (the documentation screenshots), builds take as long as
    real ones do (their recorded durations), and two branch names stand for
    what a real fleet has at any time: a branch in `DEMO_FAILING_BRANCHES`
    fails like "broken" (a dependency that doesn't resolve: demo_app.py
    prints its log), and a build of a branch in `DEMO_SLOW_BRANCHES` never
    finishes (a build in progress, for the "Needs attention" section).
    """

    FAILING_BRANCHES = frozenset({"broken"})
    DEMO_FAILING_BRANCHES = frozenset({"pandas-3"})
    DEMO_SLOW_BRANCHES = frozenset({"prophet"})

    def __init__(self, db_url: str, tick: float = 0.3, demo: bool = False):
        super().__init__(daemon=True)
        self.demo = demo
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        engine = create_engine(db_url, connect_args={"timeout": 30})
        self.Session = sessionmaker(engine)
        self.tick = tick
        self.stopped = threading.Event()
        self.errors: list[BaseException] = []

    def run(self) -> None:
        while not self.stopped.wait(self.tick):
            try:
                self.step()
            except Exception as e:  # surfaced by the fixture teardown
                self.errors.append(e)

    def step(self) -> None:
        from datetime import UTC, datetime, timedelta

        from sqlalchemy import select

        from orbital.models import (
            App,
            AppState,
            Build,
            BuildPhase,
            BuildTrigger,
            PendingAction,
            ensure_aware,
        )

        # the builds a person queues (reconciler._PERSON_TRIGGERS)
        person = {BuildTrigger.create, BuildTrigger.manual, BuildTrigger.settings,
                  BuildTrigger.repo_change}  # fmt: skip

        with self.Session.begin() as session:
            for app in session.scalars(select(App)).all():
                if app.slug.startswith("frozen"):
                    continue
                if app.pending_action == PendingAction.delete:
                    session.delete(app)
                elif app.pending_action == PendingAction.deploy and app.state != AppState.building:
                    build = Build(
                        app_id=app.id,
                        commit_sha=self._commit(app),
                        phase=BuildPhase.running,
                        repo_url=app.repo_url,
                        trigger=app.deploy_trigger,
                        requested_by=app.requested_by if app.deploy_trigger in person else None,
                    )
                    session.add(build)
                    session.flush()
                    app.current_build_id = build.id
                    app.deploy_trigger = None
                    app.state, app.pending_action, app.error = (
                        AppState.building,
                        PendingAction.none,
                        None,
                    )
                elif app.pending_action == PendingAction.rollback:
                    # the image the API set: no build (issue #355)
                    app.state, app.pending_action, app.error = (
                        AppState.deploying,
                        PendingAction.none,
                        None,
                    )
                    app.secrets_dirty = False
                    rolled_back = session.get(Build, app.current_build_id)
                    app.deployed_build_id = rolled_back.id
                    app.deployed_commit = rolled_back.commit_sha
                    app.deployed_at = datetime.now(UTC)
                elif app.state == AppState.building:
                    if self.demo and app.branch in self.DEMO_SLOW_BRANCHES:
                        continue  # still building
                    build = session.get(Build, app.current_build_id)
                    build.finished_at = datetime.now(UTC)
                    build.commit_author, build.commit_message = self._commit_text(build, app.branch)
                    if self.demo:  # as long as a real build takes
                        build.finished_at = ensure_aware(build.created_at) + timedelta(
                            seconds=40 + int(self._commit(app)[:2], 16) % 60
                        )
                    failing = self.FAILING_BRANCHES | (
                        self.DEMO_FAILING_BRANCHES if self.demo else frozenset()
                    )
                    if app.branch in failing and self.demo:
                        # what the real reconciler records when the build Job fails
                        message = "Job has reached the specified backoff limit"
                        build.phase, build.error = BuildPhase.failed, message
                        app.state, app.error = AppState.build_failed, message
                    elif app.branch in failing:
                        build.phase, build.error = (
                            BuildPhase.failed,
                            "simulated: pip install failed",
                        )
                        app.state, app.error = (
                            AppState.build_failed,
                            "build failed: pip install failed",
                        )
                    else:
                        build.phase = BuildPhase.succeeded
                        build.image = app.current_image = f"registry.local/app-{app.id}:{build.id}"
                        app.deployed_build_id = build.id
                        app.deployed_commit = build.commit_sha
                        app.deployed_at = build.finished_at
                        app.state = AppState.deploying
                elif app.state == AppState.deploying:
                    app.state = AppState.running
                elif app.pending_action == PendingAction.reboot:
                    app.state, app.pending_action = AppState.deploying, PendingAction.none
                elif app.restart_pending:  # new secrets or storage: re-apply, no rebuild
                    app.state, app.secrets_dirty = AppState.deploying, False
                elif app.state == AppState.sleeping and app.wake_requested_at is not None:
                    app.state, app.wake_requested_at = AppState.deploying, None

    # what the demo's commits say (scripts.FETCH_SH reports it in a real build)
    DEMO_COMMITS = (
        ("Ada Lovelace", "Add regional breakdown to the Q4 chart"),
        ("Grace Hopper", "Cache warehouse queries for 10 min"),
        ("Alan Turing", "Pin plotly 6.2"),
        ("Katherine Johnson", "Read sales from the warehouse"),
        ("Edsger Dijkstra", "Weekly seasonality"),
    )

    def _commit_text(self, build, branch: str) -> tuple[str, str]:
        """The build's commit's author and subject."""
        if not self.demo:
            return "Orbital Tester", f"Simulated commit {(build.commit_sha or '')[:7]}"
        if branch in self.DEMO_FAILING_BRANCHES:
            return "Grace Hopper", "Upgrade to pandas 3"
        return self.DEMO_COMMITS[int((build.commit_sha or "0")[:4], 16) % len(self.DEMO_COMMITS)]

    def _commit(self, app) -> str:
        if app.pinned_commit:  # a deploy of a given commit, or a pinned app
            return app.pinned_commit
        if not self.demo:
            return "0" * 40
        # the demo's branches move: each build of an app has its own commit
        n = len(app.builds)
        return hashlib.sha1(
            f"{app.repo_url}@{app.branch}{f'#{n}' if n else ''}".encode()
        ).hexdigest()


@dataclass
class LocalPlatform:
    url: str
    db_url: str
    reconciler: SimulatedReconciler

    def set_state(self, slug: str, state: str) -> None:
        """Force a state, as the real reconciler would on cluster events."""
        from sqlalchemy import select

        from orbital.models import App, AppState, PendingAction

        with self.reconciler.Session.begin() as session:
            app = session.scalars(select(App).where(App.slug == slug)).one()
            app.state = AppState(state)
            app.pending_action = PendingAction.none


@contextmanager
def local_platform(
    workdir: Path,
    port: int | None = None,
    log_to_file: bool = True,
    demo: bool = False,
    extra_env: dict[str, str] | None = None,
) -> Iterator[LocalPlatform]:
    """Start a control plane on `port` (a free one by default) with its
    database in `workdir`, plus the simulated reconciler; stop both on exit.
    The control plane's output goes to `workdir/control-plane.log`, or with
    `log_to_file=False` to this process's stdout (access log) and stderr
    (errors). Errors the reconciler hit are left in `reconciler.errors`."""
    from cryptography.fernet import Fernet

    db_url = f"sqlite:///{workdir}/e2e.db"
    port = port or free_port()
    env = {
        **os.environ,
        "ORBITAL_DATABASE_URL": db_url,
        "ORBITAL_RECONCILER_ENABLED": "false",  # replaced by SimulatedReconciler
        # no cluster network to check (and no banner in the screenshots)
        "ORBITAL_NETWORK_POLICY_CHECK_ENABLED": "false",
        "ORBITAL_UI_AUTH_ENABLED": "false",
        "ORBITAL_SECRETS_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        # persistent storage (issue #360), offered as a platform can
        "ORBITAL_APP_STORAGE_ENABLED": "true",
        # the browser tests inspect a repository in many New app dialogs
        "ORBITAL_REPO_INSPECT_RATE_LIMIT_PER_MINUTE": "10000",
    }
    if demo:  # what the screenshots show as the platform's addresses
        env |= {
            "ORBITAL_APPS_DOMAIN": "apps.example.com",
            "ORBITAL_UI_BASE_URL": "http://orbital.example.com",
        }
    env |= extra_env or {}
    log_path = workdir / "control-plane.log"
    log = log_path.open("w") if log_to_file else None
    # orbital.main's app with simulated git hosts (local_app.py), or the demo's
    target = ["--app-dir", str(Path(__file__).parent), "demo_app:app" if demo else "local_app:app"]
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", *target, "--port", str(port)],
        env=env,
        cwd=workdir,  # keep the repo's .env out of it
        stdout=log,
        stderr=subprocess.STDOUT if log else None,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                if httpx.get(f"{url}/healthz", timeout=1).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            if proc.poll() is not None:
                output = log_path.read_text() if log else "(see its output above)"
                raise RuntimeError(f"control plane exited:\n{output}")
            time.sleep(0.1)
        else:
            raise RuntimeError("control plane did not become healthy")
        reconciler = SimulatedReconciler(db_url, demo=demo)
        reconciler.start()
        try:
            yield LocalPlatform(url, db_url, reconciler)
        finally:
            reconciler.stopped.set()
            reconciler.join(5)
    finally:
        proc.terminate()
        proc.wait(10)
        if log:
            log.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--demo", action="store_true", help="demo data, for screenshots")
    args = parser.parse_args()

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    with tempfile.TemporaryDirectory(prefix="orbital-local-") as workdir:
        with local_platform(
            Path(workdir), args.port, log_to_file=False, demo=args.demo
        ) as platform:
            print(f"control plane on {platform.url} (simulated reconciler)", flush=True)
            stop.wait()
        if platform.reconciler.errors:
            print(f"simulated reconciler errors: {platform.reconciler.errors}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
