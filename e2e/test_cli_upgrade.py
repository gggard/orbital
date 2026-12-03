"""Upgrade tier: a previous release's install, upgraded to this commit.

Run by the `upgrade` job in .github/workflows/e2e.yml in three phases (one
pytest run each), around steps the workflow takes with helm and kubectl:

    install the previous release's published chart and images
    phase "before"   - with the previous release's CLI (ORBITAL_E2E_CLI):
                       deploy a Streamlit app and a static site, set secrets
    back the database up, the documented way (docs/ADMIN.md)
    helm upgrade to this commit's chart, while probing the apps
    phase "after"    - with this commit's CLI: apps kept running on the same
                       builds and kept serving through the upgrade, history
                       and secrets intact, the static site's views are
                       counted, redeploy works; then delete the static site
    stage the pre-upgrade backup, restart the control plane
    phase "restored" - the static site is back and served again, the
                       Streamlit app is back on its pre-upgrade build

ORBITAL_E2E_UPGRADE_PHASE picks the phase; ORBITAL_E2E_UPGRADE_STATE is the
JSON file the phases share; ORBITAL_E2E_UPGRADE_PROBE is the probe log
(one HTTP status per line) the workflow writes during `helm upgrade`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from conftest import Orbital
from test_cli_cluster import (
    DEPLOY_TIMEOUT,
    STATIC_BRANCH,
    STATIC_MARKER,
    STATIC_OUTPUT_DIR,
    STATIC_REPO,
    STREAMLIT_BRANCH,
    STREAMLIT_MAIN,
    STREAMLIT_REPO,
    eventually,
    fetch,
)

URL = os.environ.get("ORBITAL_E2E_URL")
PHASE = os.environ.get("ORBITAL_E2E_UPGRADE_PHASE")
STATE = Path(os.environ.get("ORBITAL_E2E_UPGRADE_STATE", "upgrade-state.json"))
PROBE = os.environ.get("ORBITAL_E2E_UPGRADE_PROBE")
pytestmark = pytest.mark.skipif(
    not (URL and PHASE), reason="upgrade phases run from the e2e workflow's upgrade job"
)

STREAMLIT, STATIC = "upgrade-streamlit", "upgrade-static"
SECRETS = 'GREETING = "set before the upgrade"\n'


def phase(name: str):
    return pytest.mark.skipif(name != PHASE, reason=f"phase {name!r} only")


@pytest.fixture
def orbital(tmp_path) -> Orbital:
    assert URL
    return Orbital(URL, tmp_path, token=os.environ.get("ORBITAL_E2E_TOKEN"))


def _state() -> dict:
    return json.loads(STATE.read_text())


def _snapshot(orbital: Orbital, slug: str) -> dict:
    app = orbital("apps", "get", slug).json
    builds = orbital("builds", "list", slug).json
    return {"id": app["id"], "url": app["url"], "build": app["current_build_id"],
            "builds": [b["id"] for b in builds]}  # fmt: skip


def _served(app: dict) -> None:
    """Answers through the ingress (Streamlit apps on their health path)."""
    eventually(lambda: fetch(app["url"], app.get("path", "/")).status_code == 200, timeout=180)


# -- before: the previous release, driven by its own CLI ------------------------------


@phase("before")
def test_before_deploy_on_the_previous_release(orbital, tmp_path):
    # secrets at creation: setting them afterwards restarts the app, and the
    # previous release's `orbital wait` returns before that restart happens
    # (fixed in #314), so it would land in the middle of the upgrade
    secrets = tmp_path / "secrets.toml"
    secrets.write_text(SECRETS)
    deployed = orbital(
        "apps", "create", STREAMLIT, "--repo", STREAMLIT_REPO, "--branch", STREAMLIT_BRANCH,
        "--main-file", STREAMLIT_MAIN, "--no-hibernate", "--secrets-file", str(secrets),
        "--wait", "--timeout", DEPLOY_TIMEOUT,
    )  # fmt: skip
    assert deployed.code == 0, deployed.stderr[-4000:]
    static = orbital(
        "apps", "create", STATIC, "--type", "static", "--repo", STATIC_REPO,
        "--branch", STATIC_BRANCH, "--output-dir", STATIC_OUTPUT_DIR,
        "--wait", "--timeout", DEPLOY_TIMEOUT,
    )  # fmt: skip
    assert static.code == 0, static.stderr[-4000:]

    state = {slug: _snapshot(orbital, slug) for slug in (STREAMLIT, STATIC)}
    state[STREAMLIT]["path"] = "/_stcore/health"
    for app in state.values():
        _served(app)
    STATE.write_text(json.dumps(state, indent=2))


# -- after: this commit's chart and CLI -----------------------------------------------


@phase("after")
def test_after_apps_kept_serving_through_the_upgrade():
    assert PROBE, "the workflow probes the apps during helm upgrade"
    # one line per probe: "HH:MM:SS host status seconds" (status 000: no answer)
    probes = [line.split() for line in Path(PROBE).read_text().splitlines() if line.strip()]
    assert len(probes) >= 10, f"too few probes: {probes}"
    failures = [p for p in probes if p[2] != "200"]
    timeline = Path(PROBE).with_name("upgrade-timeline.txt")
    context = timeline.read_text() if timeline.exists() else ""
    log = "\n".join(" ".join(p) for p in probes)
    assert not failures, (
        f"{len(failures)}/{len(probes)} probes failed during the upgrade:\n{context}{log}"
    )


@phase("after")
def test_after_state_survived_the_upgrade(orbital):
    for slug, before in _state().items():
        app = orbital("apps", "get", slug).json
        assert app["state"] == "running", (slug, app)
        assert app["current_build_id"] == before["build"], "an upgrade must not rebuild apps"
        assert [b["id"] for b in orbital("builds", "list", slug).json] == before["builds"]
        _served(before)
    assert orbital("secrets", "get", STREAMLIT).stdout == SECRETS


@phase("after")
def test_after_views_of_a_public_app_are_counted(orbital):
    """This commit's e2e values turn hibernation on (the previous release's
    left it off), so the upgraded reconciler gives the public static site
    its activity mirror: the ingress copies each request to the control
    plane, which counts it as a view (and as activity, for hibernation)."""
    static = _state()[STATIC]
    assert fetch(static["url"]).status_code == 200
    eventually(lambda: orbital("analytics", STATIC).json["total_views"] >= 1, timeout=60)


@phase("after")
def test_after_the_platform_still_works(orbital):
    state = _state()
    redeployed = orbital("deploy", STREAMLIT, "--wait", "--timeout", DEPLOY_TIMEOUT)
    assert redeployed.code == 0, redeployed.stderr[-4000:]
    assert redeployed.json["current_build_id"] != state[STREAMLIT]["build"]
    _served(state[STREAMLIT])
    rebooted = orbital("reboot", STREAMLIT, "--wait", "--timeout", "5m")
    assert rebooted.code == 0, rebooted.stderr
    # removed after the backup was taken: the restore must bring it back
    deleted = orbital("apps", "delete", STATIC, "--yes", "--wait", "--timeout", "5m")
    assert deleted.code == 0, deleted.stderr


# -- restored: the pre-upgrade backup, restored into this commit ----------------------


@phase("restored")
def test_restored_brings_back_the_backed_up_state(orbital):
    for slug, before in _state().items():
        app = eventually(
            lambda s=slug: (
                (a := orbital("apps", "get", s)).code == 0
                and a.json["state"] == "running"
                and not a.json.get("restart_pending")
                and a.json
            ),
            timeout=600,
        )
        assert app["id"] == before["id"], slug
        assert app["current_build_id"] == before["build"], "back on the backed-up build"
        assert [b["id"] for b in orbital("builds", "list", slug).json] == before["builds"]
        _served(before)
    page = fetch(_state()[STATIC]["url"])
    assert STATIC_MARKER in page.text
    assert orbital("secrets", "get", STREAMLIT).stdout == SECRETS
