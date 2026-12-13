"""Cluster tier: the CLI against a real Orbital install (control plane,
reconciler, in-cluster BuildKit, ingress), deploying real apps from git.

Skipped unless ORBITAL_E2E_URL is set. CI runs it on minikube via
.github/workflows/e2e.yml; to run it against your own platform see
e2e/README.md.

    ORBITAL_E2E_URL       control-plane URL (required)
    ORBITAL_E2E_TOKEN     API token, if the platform has auth enabled
    ORBITAL_E2E_INGRESS   base URL of the ingress controller (e.g.
                          http://192.168.49.2); requests are sent there with
                          the app's Host header, so no DNS is needed. Default:
                          the app's own URL.
    ORBITAL_E2E_STREAMLIT_REPO / _BRANCH / _MAIN_FILE
    ORBITAL_E2E_MOVED_REPO / _BRANCH / _MAIN_FILE (the repository an app moves to)
    ORBITAL_E2E_STATIC_REPO / _BRANCH / _OUTPUT_DIR / _MARKER (text the page must contain)
    ORBITAL_E2E_SCANS=1   also run a vulnerability scan (needs trivy in-cluster)

The rollback test needs Orbital's own repository as the static site: it
deploys a known old commit of it.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import urlsplit

import httpx
import pytest
from conftest import Orbital

URL = os.environ.get("ORBITAL_E2E_URL")
pytestmark = pytest.mark.skipif(not URL, reason="ORBITAL_E2E_URL not set (no cluster)")

DEPLOY_TIMEOUT = os.environ.get("ORBITAL_E2E_DEPLOY_TIMEOUT", "20m")
STREAMLIT_REPO = os.environ.get(
    "ORBITAL_E2E_STREAMLIT_REPO", "https://github.com/streamlit/streamlit-example"
)
STREAMLIT_BRANCH = os.environ.get("ORBITAL_E2E_STREAMLIT_BRANCH", "master")
STREAMLIT_MAIN = os.environ.get("ORBITAL_E2E_STREAMLIT_MAIN_FILE", "streamlit_app.py")
# the repository the app moves to (issue #384): another official example
MOVED_REPO = os.environ.get(
    "ORBITAL_E2E_MOVED_REPO", "https://github.com/streamlit/streamlit-hello"
)
MOVED_BRANCH = os.environ.get("ORBITAL_E2E_MOVED_BRANCH", "main")
MOVED_MAIN = os.environ.get("ORBITAL_E2E_MOVED_MAIN_FILE", "Hello.py")
# Orbital's own repo doubles as a static site: e2e/fixtures/static-site. (Not
# docs/: the repo's .dockerignore excludes it, and builds honour that file.)
STATIC_REPO = os.environ.get("ORBITAL_E2E_STATIC_REPO", "https://github.com/gggard/orbital")
STATIC_BRANCH = os.environ.get("ORBITAL_E2E_STATIC_BRANCH", "main")
STATIC_OUTPUT_DIR = os.environ.get("ORBITAL_E2E_STATIC_OUTPUT_DIR", "e2e/fixtures/static-site")
STATIC_MARKER = os.environ.get("ORBITAL_E2E_STATIC_MARKER", "orbital-e2e-static-ok")
# A commit of Orbital's own repo more than 50 commits behind main (#294, which
# added e2e/fixtures/static-site): a build's shallow clone of the branch
# doesn't have it, so a deploy of it fetches it by id (scripts.FETCH_SH)
OLD_COMMIT = "3b1787756c03e8c5f011360f7cff35138ed084db"


@pytest.fixture
def orbital(tmp_path) -> Orbital:
    assert URL
    return Orbital(URL, tmp_path, token=os.environ.get("ORBITAL_E2E_TOKEN"))


@pytest.fixture
def slug(orbital):
    """A unique slug per test, deleted afterwards whatever happened."""
    name = f"e2e-{uuid.uuid4().hex[:8]}"
    yield name
    orbital("apps", "delete", name, "--yes", "--wait", "--timeout", "5m")


def fetch(app_url: str, path: str = "/") -> httpx.Response:
    """GET through the ingress, by Host header when ORBITAL_E2E_INGRESS is set."""
    parts = urlsplit(app_url)
    ingress = os.environ.get("ORBITAL_E2E_INGRESS")
    if ingress:
        return httpx.get(
            f"{ingress.rstrip('/')}{path}",
            headers={"Host": parts.netloc},
            timeout=15,
            follow_redirects=False,
        )
    return httpx.get(f"{app_url.rstrip('/')}{path}", timeout=15, follow_redirects=False)


def eventually(check, timeout: float = 120, interval: float = 3):
    """Ingress/rollout propagation isn't instant even once the app is running."""
    deadline = time.monotonic() + timeout
    last: object = None
    while time.monotonic() < deadline:
        try:
            last = check()
            if last:
                return last
        except (httpx.HTTPError, ValueError) as e:
            # ValueError: a check that reads JSON got the ingress's 503 page,
            # served until the new endpoints are routed
            last = e
        time.sleep(interval)
    pytest.fail(f"condition not met within {timeout}s (last: {last!r})")


@contextmanager
def probing(app_url: str, path: str = "/") -> Iterator[list[str]]:
    """Probe the app twice a second while the block runs (and a few seconds
    after, while old pods terminate); yields the "<status>" list, 000 for no
    answer."""
    results: list[str] = []
    stop = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            try:
                results.append(str(fetch(app_url, path).status_code))
            except httpx.HTTPError:
                results.append("000")
            stop.wait(0.5)

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    try:
        yield results
    finally:
        time.sleep(10)  # the old pod's preStop + shutdown happen after --wait returns
        stop.set()
        thread.join(20)


def test_platform_reachable(orbital):
    assert orbital("health").code == 0
    version = orbital("version").json
    assert version["platform"], version


def test_network_policies_not_enforced_is_reported():
    """CI's minikube runs the bridge CNI, which ignores NetworkPolicy, with
    the chart's policies on (e2e/minikube-values.yaml): the control plane's
    probe pod reaches it, and it says so (docs/ADMIN.md, "Network policies")."""
    assert URL
    token = os.environ.get("ORBITAL_E2E_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}

    def finished() -> dict | None:
        r = httpx.get(f"{URL}/api/v1/admin/overview", headers=headers, timeout=15)
        r.raise_for_status()
        check = r.json()["network_policy"]
        return check if check["status"] != "pending" else None

    # the first probe starts with the reconciler; allow for the image pull
    check = eventually(finished, timeout=300, interval=5)
    assert check["status"] == "not_enforced", check
    assert check["isolated"] is False
    assert "Tenant isolation is not enforced" in check["message"]
    assert check["detail"] and "reached" in check["detail"], check
    metrics = httpx.get(f"{URL}/metrics", timeout=15).text.splitlines()
    assert 'orbital_network_policy_status{status="not_enforced"} 1' in metrics
    assert "orbital_tenant_isolation_enforced 0" in metrics


def test_streamlit_app_lifecycle(orbital, slug, tmp_path):
    manifest = tmp_path / "orbital.toml"
    manifest.write_text(
        f'slug = "{slug}"\nrepo_url = "{STREAMLIT_REPO}"\nbranch = "{STREAMLIT_BRANCH}"\n'
        f'main_file = "{STREAMLIT_MAIN}"\n[hibernate]\nenabled = false\n'
    )

    # real build in BuildKit + rollout, build log streamed to stderr
    deployed = orbital(
        "apply", "-f", str(manifest), "--wait", "--follow", "--timeout", DEPLOY_TIMEOUT
    )
    assert deployed.code == 0, deployed.stderr[-4000:]
    app = deployed.json
    assert app["state"] == "running"
    assert "--- build " in deployed.stderr  # --follow streamed something

    # served through the ingress
    eventually(lambda: fetch(app["url"], "/_stcore/health").text.strip() == "ok")

    # observability
    assert orbital("builds", "logs", slug).stdout.strip()
    builds = orbital("builds", "list", slug).json
    assert builds[0]["phase"] == "succeeded" and builds[0]["commit_sha"]
    # what queued it, and its commit's subject and author as the fetch
    # container reported them in its termination message (issue #399)
    assert builds[0]["trigger"] == "create", builds[0]
    assert builds[0]["commit_message"] and builds[0]["commit_author"], builds[0]
    assert app["current_commit"] == builds[0]["commit_sha"] and app["deployed_at"], app
    # deployed by the digest the build reported, built on a pinned base image
    assert "@sha256:" in builds[0]["image"], builds[0]
    assert "streamlit-base@sha256:" in orbital("builds", "logs", slug).stdout
    eventually(lambda: orbital("logs", slug, "--tail", "50").stdout.strip(), timeout=60)

    # secrets restart the app without a rebuild
    # --wait blocks until the restart with the new secrets is done (the
    # control plane reports restart_pending until the reconciler applies them)
    updated = orbital("secrets", "set", slug, "-f", "-", "--wait", "--timeout", "5m",
                      input='E2E = "yes"\n')  # fmt: skip
    assert updated.code == 0, updated.stderr
    assert updated.json["restart_pending"] is False
    assert orbital("builds", "list", slug).json == builds

    # reboot, without dropping a request (pods drain before they stop)
    with probing(app["url"], "/_stcore/health") as codes:
        rebooted = orbital("reboot", slug, "--wait", "--timeout", "5m")
    assert rebooted.code == 0, rebooted.stderr
    assert len(codes) >= 10 and set(codes) == {"200"}, f"requests failed during reboot: {codes}"
    eventually(lambda: fetch(app["url"], "/_stcore/health").text.strip() == "ok")

    # redeploy produces a new build
    again = orbital("deploy", slug, "--wait", "--timeout", DEPLOY_TIMEOUT)
    assert again.code == 0, again.stderr[-4000:]
    assert again.json["current_build_id"] != app["current_build_id"]

    if os.environ.get("ORBITAL_E2E_SCANS") == "1":
        scan = orbital("scans", "run", slug, "--wait", "--timeout", "15m")
        assert scan.code == 0, scan.stderr
        assert scan.json["status"] == "succeeded"

    # delete tears everything down
    gone = orbital("apps", "delete", slug, "--yes", "--wait", "--timeout", "5m")
    assert gone.code == 0, gone.stderr
    eventually(lambda: fetch(app["url"], "/_stcore/health").status_code == 404, timeout=60)


def test_static_site(orbital, slug):
    created = orbital(
        "apps",
        "create",
        slug,
        "--type",
        "static",
        "--repo",
        STATIC_REPO,
        "--branch",
        STATIC_BRANCH,
        "--output-dir",
        STATIC_OUTPUT_DIR,
        "--wait",
        "--timeout",
        DEPLOY_TIMEOUT,
    )
    assert created.code == 0, created.stderr[-4000:]
    url = created.json["url"]
    page = eventually(lambda: (r := fetch(url)).status_code == 200 and r)
    assert STATIC_MARKER in page.text
    assert "@sha256:" in orbital("builds", "list", slug).json[0]["image"]
    assert "static-base@sha256:" in orbital("builds", "logs", slug).stdout


def test_static_site_ignores_the_repos_dockerignore(orbital, slug):
    """Regression for #296: this repo's .dockerignore excludes docs/, which
    used to make a static app serving docs/ fail with '"/docs": not found'."""
    if STATIC_REPO != "https://github.com/gggard/orbital":
        pytest.skip("needs Orbital's own repo (docs/ excluded by its .dockerignore)")
    created = orbital(
        "apps",
        "create",
        slug,
        "--type",
        "static",
        "--repo",
        STATIC_REPO,
        "--branch",
        STATIC_BRANCH,
        "--output-dir",
        "docs",
        "--wait",
        "--follow",
        "--timeout",
        DEPLOY_TIMEOUT,
    )
    assert created.code == 0, created.stderr[-4000:]
    assert "does not apply to static builds" in created.stderr  # streamed build log
    page = eventually(lambda: (r := fetch(created.json["url"])).status_code == 200 and r)
    assert "<html" in page.text.lower()


def test_rollback_serves_the_earlier_build_and_pins_the_app(orbital, slug):
    """Issue #355, on a real cluster: a release that serves something else,
    a rollback that serves the first build's image again without
    rebuilding, a push that doesn't undo it, then a deploy of an old commit
    (fetched by id) and a plain deploy that unpins."""
    if STATIC_REPO != "https://github.com/gggard/orbital":
        pytest.skip("needs Orbital's own repo (a known old commit)")
    created = orbital("apps", "create", slug, "--type", "static", "--repo", STATIC_REPO,
                      "--branch", STATIC_BRANCH, "--output-dir", STATIC_OUTPUT_DIR,
                      "--wait", "--timeout", DEPLOY_TIMEOUT)  # fmt: skip
    assert created.code == 0, created.stderr[-4000:]
    url, first = created.json["url"], created.json["current_build_id"]
    eventually(lambda: STATIC_MARKER in fetch(url).text)

    # the next release serves docs/ instead: a new build, a new image
    changed = orbital("apps", "update", slug, "--output-dir", "docs",
                      "--wait", "--timeout", DEPLOY_TIMEOUT)  # fmt: skip
    assert changed.code == 0, changed.stderr[-4000:]
    assert changed.json["current_build_id"] != first
    eventually(lambda: (r := fetch(url)).status_code == 200 and STATIC_MARKER not in r.text)

    # roll back: the previous build's image is served again, nothing rebuilt
    back = orbital("rollback", slug, "--wait", "--timeout", "10m")
    assert back.code == 0, back.stderr[-4000:]
    builds = orbital("builds", "list", slug).json  # newest first
    assert len(builds) == 2, builds
    assert back.json["current_build_id"] == first == builds[-1]["id"]
    assert back.json["pinned_commit"] == builds[-1]["commit_sha"]
    eventually(lambda: STATIC_MARKER in fetch(url).text)

    # pinned: a push is acknowledged and changes nothing
    hook = httpx.post(f"{URL}{back.json['webhook_path']}", timeout=15)
    assert hook.status_code == 202 and "pinned" in hook.json()["status"], hook.text
    assert orbital("status", slug).json["pending_action"] == "none"

    # a deploy of a commit the shallow clone doesn't have: fetched by id
    old = orbital("deploy", slug, "--commit", OLD_COMMIT, "--wait", "--follow",
                  "--timeout", DEPLOY_TIMEOUT)  # fmt: skip
    assert old.code == 0, old.stderr[-4000:]
    assert "fetching it" in old.stderr and f"[fetch] at commit {OLD_COMMIT}" in old.stderr
    assert orbital("builds", "list", slug).json[0]["commit_sha"] == OLD_COMMIT
    assert old.json["pinned_commit"] == OLD_COMMIT

    # a plain deploy unpins and builds the branch head again
    head = orbital("deploy", slug, "--wait", "--timeout", DEPLOY_TIMEOUT)
    assert head.code == 0, head.stderr[-4000:]
    assert head.json["pinned_commit"] is None
    assert orbital("builds", "list", slug).json[0]["commit_sha"] == builds[-1]["commit_sha"]


def _branch_head(repo: str, branch: str) -> str:
    """The commit a branch of a public repository is at (the CI runner's git:
    the test environment has the CLI, not the control plane)."""
    out = subprocess.run(["git", "ls-remote", "--", repo, f"refs/heads/{branch}"],
                         capture_output=True, text=True, timeout=60, check=True)  # fmt: skip
    return out.stdout.split()[0]


def test_a_streamlit_app_moves_to_another_repository(orbital, slug):
    """Issue #384, on a real cluster, between two official Streamlit examples:
    the app moves to another repository (with its branch and main file, in
    one update), is rebuilt from it by the build pod's fetch step and serves
    the new build; the first build can no longer be redeployed."""
    created = orbital("apps", "create", slug, "--repo", STREAMLIT_REPO,
                      "--branch", STREAMLIT_BRANCH, "--main-file", STREAMLIT_MAIN,
                      "--no-hibernate", "--wait", "--timeout", DEPLOY_TIMEOUT)  # fmt: skip
    assert created.code == 0, created.stderr[-4000:]
    url, first = created.json["url"], created.json["current_build_id"]
    eventually(lambda: fetch(url, "/_stcore/health").text.strip() == "ok")

    moved = orbital("apps", "update", slug, "--repo", MOVED_REPO, "--branch", MOVED_BRANCH,
                    "--main-file", MOVED_MAIN, "--wait", "--follow",
                    "--timeout", DEPLOY_TIMEOUT)  # fmt: skip
    assert moved.code == 0, moved.stderr[-4000:]
    assert "rebuild scheduled" in moved.stderr
    # the build pod cloned the new repository, at its branch head
    head = _branch_head(MOVED_REPO, MOVED_BRANCH)
    assert f"[fetch] cloning {MOVED_REPO} (branch {MOVED_BRANCH})" in moved.stderr
    assert f"[fetch] at commit {head}" in moved.stderr
    app = moved.json
    assert (app["state"], app["repo_url"], app["main_file"]) == ("running", MOVED_REPO, MOVED_MAIN)
    assert app["current_build_id"] != first and app["pinned_commit"] is None

    builds = orbital("builds", "list", slug).json  # newest first
    assert [b["id"] for b in builds][1:] == [first]
    assert [(b["repo_url"], b["redeployable"]) for b in builds] == [
        (MOVED_REPO, True),
        (STREAMLIT_REPO, False),
    ]
    assert builds[0]["commit_sha"] == head
    # served: the new build's pod, through the ingress
    eventually(lambda: fetch(url, "/_stcore/health").text.strip() == "ok")
    status = orbital("status", slug).json
    assert status["current_build_id"] == builds[0]["id"], status

    refused = orbital("rollback", slug, first)
    assert refused.code == 5 and "another repository" in refused.error["message"], refused.stderr


def test_broken_build_fails_with_exit_8(orbital, slug):
    result = orbital(
        "apps",
        "create",
        slug,
        "--repo",
        STREAMLIT_REPO,
        "--branch",
        "e2e-no-such-branch",
        "--wait",
        "--timeout",
        "10m",
    )
    assert result.code == 8, result.stderr[-4000:]
    assert result.error["code"] == 8
