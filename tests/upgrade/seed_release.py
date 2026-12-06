"""Seed a running Orbital control plane of an *earlier release* with
representative data, the way its users and reconciler would have.

Run by make_fixture.py with that release's own Python environment, so
`orbital` below is the old release's code. User actions go through the
release's HTTP API; what the reconciler does on a cluster (builds, scans,
view events) is written with the release's own ORM models, as its
reconciler would have. Only API fields and model attributes that exist
since v0.1.0 are used, so one script seeds every release; a column a later
release's reconciler always writes is set only where the release has it.

Usage: python seed_release.py <control-plane-url> <database-url> <expectations.json>
"""

from __future__ import annotations

import json
import sys
import time
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from orbital.models import (
    ApiToken,
    App,
    AppState,
    Build,
    BuildPhase,
    PendingAction,
    ScanResult,
    ScanStatus,
    Severity,
    ViewEvent,
    Vulnerability,
)

SECRETS = 'API_KEY = "fixture-not-a-real-secret"\n[db]\nhost = "db.internal"\n'
TOKEN_GROUPS = ["admins"]  # the release's default admin group

APPS = [
    {
        "slug": "sales-dashboard",
        "repo_url": "https://github.com/example/sales-dashboard",
        "branch": "main",
        "app_type": "streamlit",
        "main_file": "app.py",
        "python_version": "3.12",
        "public": False,
        "allowed_groups": ["sales"],
        "owner_groups": ["data-team"],
        "tags": ["ml", "finance"],
        "secrets_toml": SECRETS,
    },
    {
        "slug": "handbook",
        "repo_url": "https://github.com/example/handbook",
        "branch": "release",
        "app_type": "static",
        "build_command": "npm run build",
        "output_dir": "dist",
        "public": True,
        "owner_groups": ["docs"],
        "tags": ["docs"],
    },
    {
        "slug": "broken-app",
        "repo_url": "https://github.com/example/broken",
        "app_type": "streamlit",
        "owner_groups": ["data-team"],
    },
]


def main(url: str, db_url: str, out: str) -> None:
    api = httpx.Client(base_url=url, timeout=30)
    Session = sessionmaker(create_engine(db_url))

    def call(method: str, path: str, **kw) -> httpx.Response:
        r = api.request(method, path, **kw)
        r.raise_for_status()
        return r

    ids = {a["slug"]: call("POST", "/api/v1/apps", json=a).json()["id"] for a in APPS}

    def reconcile(slug: str, *, fail: bool = False) -> str:
        """What the release's reconciler does for a pending deploy."""
        # the API may commit just after answering: wait for the request
        for _ in range(100):
            with Session() as s:
                app = s.scalars(select(App).where(App.slug == slug)).one()
                if app.pending_action == PendingAction.deploy:
                    break
            time.sleep(0.05)
        else:
            raise RuntimeError(f"{slug}: no pending deploy to reconcile")
        with Session.begin() as s:
            app = s.scalars(select(App).where(App.slug == slug)).one()
            build = Build(app_id=app.id, commit_sha=("f" if fail else "a") * 40)
            if hasattr(Build, "repo_url"):  # since 0.6.0: the repository fetched
                build.repo_url = app.repo_url
            s.add(build)
            s.flush()
            build.finished_at = datetime.now(UTC)
            app.current_build_id, app.pending_action = build.id, PendingAction.none
            if fail:
                build.phase, build.error = BuildPhase.failed, "pip install failed"
                app.state, app.error = AppState.build_failed, "build failed: pip install failed"
            else:
                build.phase = BuildPhase.succeeded
                build.image = app.current_image = f"registry.local/apps/{app.id}:{build.id}"
                app.state = AppState.running
                if hasattr(App, "deployed_build_id"):  # since 0.6.0
                    app.deployed_build_id = build.id
            return build.id

    reconcile("sales-dashboard")
    call("POST", f"/api/v1/apps/{ids['sales-dashboard']}/deploy")
    current = reconcile("sales-dashboard")  # a second build: history
    reconcile("handbook")
    reconcile("broken-app", fail=True)

    with Session.begin() as s:
        scan = ScanResult(
            app_id=ids["sales-dashboard"],
            build_id=current,
            image=f"registry.local/apps/{ids['sales-dashboard']}:{current}",
            status=ScanStatus.succeeded,
            trivy_version="0.56.2",
            critical_count=1,
            high_count=1,
            finished_at=datetime.now(UTC),
        )
        s.add(scan)
        s.flush()
        scan_id = scan.id
        s.add_all(
            [
                Vulnerability(scan_result_id=scan.id, vuln_id="CVE-2024-0001", pkg_name="openssl",
                              installed_version="3.0.1", fixed_version="3.0.2",
                              severity=Severity.critical, title="example", target="debian"),
                Vulnerability(scan_result_id=scan.id, vuln_id="CVE-2024-0002", pkg_name="urllib3",
                              installed_version="1.26.0", severity=Severity.high,
                              target="python-pkg"),
            ]
        )  # fmt: skip
        s.get(App, ids["sales-dashboard"]).last_scan_id = scan.id
        now = datetime.now(UTC)
        for i in range(5):
            s.add(ViewEvent(app_id=ids["handbook"], viewer=f"user{i % 2}@example.com",
                            viewer_key=f"user{i % 2}@example.com",
                            viewed_at=now - timedelta(days=i)))  # fmt: skip

    # an API token, as an admin would mint it (auth is off while seeding, so
    # the dev user mints it; give it the admin group a real minter would have)
    created = call("POST", "/api/v1/me/tokens", json={"name": "ci", "ttl_days": 90}).json()
    with Session.begin() as s:
        token = s.get(ApiToken, created["id"])
        token.email, token.groups = "ci-bot@example.com", TOKEN_GROUPS

    snapshot = {
        "apps": {
            slug: {
                k: v
                for k, v in call("GET", f"/api/v1/apps/{app_id}").json().items()
                if k
                in (
                    "id",
                    "slug",
                    "repo_url",
                    "branch",
                    "app_type",
                    "main_file",
                    "python_version",
                    "build_command",
                    "output_dir",
                    "public",
                    "allowed_groups",
                    "owner_groups",
                    "tags",
                    "state",
                    "current_build_id",
                    "webhook_path",
                )  # fmt: skip
            }
            for slug, app_id in ids.items()
        },
        "builds": {
            slug: [b["id"] for b in call("GET", f"/api/v1/apps/{app_id}/builds").json()]
            for slug, app_id in ids.items()
        },
        "secrets": {"sales-dashboard": SECRETS},
        "token": {
            "value": created["token"],
            "id": created["id"],
            "groups": TOKEN_GROUPS,
            "expires_at": created["expires_at"],
        },  # fmt: skip
        "scan": {"app": "sales-dashboard", "id": scan_id, "vulnerabilities": 2},
        "view_events": {"handbook": 5},
    }
    with open(out, "w") as f:
        json.dump(snapshot, f, indent=2, sort_keys=True)
        f.write("\n")


if __name__ == "__main__":
    main(*sys.argv[1:4])
