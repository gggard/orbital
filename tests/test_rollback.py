"""Rollback to an earlier build and deploys of a given commit (issue #355),
through the real API and reconciler on the in-memory cluster of
tests/test_reconciler_model.py: what the API accepts, what the reconciler
deploys (no rebuild), and that a pinned app stays where it was put."""

from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest
from fake_k8s import FakeCluster
from test_reconciler_model import CURRENT, _replay, backend, model_env  # noqa: F401

from orbital.k8s.digests import pinned
from orbital.telemetry import REGISTRY

FIRST, SECOND = "a" * 40, "a" * 39 + "b"


def _running(m, app):
    """Build, deploy and run the app's pending deploy."""
    m.tick()  # build started
    m.build_finishes(pick=0, ok=True)
    m.tick()  # deploying
    m.rollouts_become_ready()
    m.tick()  # running
    assert m.api.get(f"/api/v1/apps/{app}").json()["state"] == "running"


def _two_builds(m):
    """An app that ran FIRST, then SECOND (a push): two succeeded builds."""
    app = m.create(slug="alpha", static=False, branch="main", secrets=False)
    _running(m, app)
    CURRENT["heads"]["main"] = SECOND
    assert m.api.post(f"/api/v1/apps/{app}/deploy").status_code == 202
    _running(m, app)
    return app, m.api.get(f"/api/v1/apps/{app}/builds").json()


def _image_of(m, app):
    for (kind, _, _), obj in m.cluster.objects.items():
        labels = obj["metadata"].get("labels", {})
        if kind == "deployment" and labels.get("app.orbital.io/app-id") == app:
            return obj["spec"]["template"]["spec"]["containers"][0]["image"]
    return None


def _rollouts(outcome):
    labels = {"kind": "rollback", "outcome": outcome}
    return REGISTRY.get_sample_value("orbital_rollout_duration_seconds_count", labels) or 0


def test_a_rollback_redeploys_an_earlier_image_without_rebuilding(backend):  # noqa: F811
    m = _replay()
    measured = _rollouts("running")
    app, builds = _two_builds(m)
    first, second = builds
    assert [b["commit_sha"] for b in builds] == [FIRST, SECOND]
    assert first["redeployable"] and second["redeployable"]

    r = m.api.post(f"/api/v1/apps/{app}/rollback", json={"build_id": first["id"]})
    assert r.status_code == 202, r.text
    out = m.api.get(f"/api/v1/apps/{app}").json()
    assert out["pending_action"] == "rollback"
    assert out["current_build_id"] == first["id"]
    assert out["pinned_commit"] == FIRST

    m.tick()
    m.check_all()
    out = m.api.get(f"/api/v1/apps/{app}").json()
    assert (out["state"], out["pending_action"]) == ("deploying", "none")
    expected = pinned(
        m.settings.app_image(app, first["id"], pull=True), FakeCluster.digest_of(first["id"])
    )
    assert _image_of(m, app) == expected == first["image"]
    assert len(m.api.get(f"/api/v1/apps/{app}/builds").json()) == 2, "no rebuild"
    m.rollouts_become_ready()
    m.tick()
    assert m.api.get(f"/api/v1/apps/{app}").json()["state"] == "running"
    assert _rollouts("running") == measured + 1
    m.teardown()


@pytest.fixture
def los_angeles(monkeypatch):
    monkeypatch.setenv("TZ", "America/Los_Angeles")  # local time is UTC-7 or -8 here
    time.tzset()
    yield
    monkeypatch.delenv("TZ")
    time.tzset()


def test_a_rolled_back_app_was_active_just_now_whatever_the_timezone(model_env, los_angeles):  # noqa: F811
    m = _replay()
    app, (first, _) = _two_builds(m)
    m.goes_idle(app)
    m.tick()
    m.api.post(f"/api/v1/apps/{app}/rollback", json={"build_id": first["id"]})
    m.tick()
    active = datetime.fromisoformat(m.api.get(f"/api/v1/apps/{app}").json()["last_active_at"])
    assert abs((active.replace(tzinfo=UTC) - datetime.now(UTC)).total_seconds()) < 60
    m.teardown()


def test_a_pinned_app_ignores_pushes_and_the_poll_until_the_next_deploy(model_env):  # noqa: F811
    m = _replay()
    app, (first, _) = _two_builds(m)
    m.api.post(f"/api/v1/apps/{app}/rollback", json={"build_id": first["id"]})
    m.tick()
    m.rollouts_become_ready()
    m.tick()

    # a push of a new head: acknowledged, ignored
    CURRENT["heads"]["main"] = "c" * 40
    hook = m.api.get(f"/api/v1/apps/{app}").json()["webhook_path"]
    r = m.api.post(hook, json={"ref": "refs/heads/main", "after": "c" * 40},
                   headers={"X-GitHub-Event": "push"})  # fmt: skip
    assert r.status_code == 202 and "pinned to aaaaaaaaaaaa;" in r.json()["status"], r.text
    # a generic sender too
    assert "pinned" in m.api.post(hook).json()["status"]
    # the poll doesn't look
    assert m.api.patch(f"/api/v1/apps/{app}", json={"poll_enabled": True}).status_code == 200
    m.tick()
    out = m.api.get(f"/api/v1/apps/{app}").json()
    assert (out["state"], out["pending_action"], out["last_polled_at"]) == ("running", "none", None)

    # a deploy unpins and builds the branch head
    assert m.api.post(f"/api/v1/apps/{app}/deploy").status_code == 202
    assert m.api.get(f"/api/v1/apps/{app}").json()["pinned_commit"] is None
    m.tick()
    builds = m.api.get(f"/api/v1/apps/{app}/builds").json()
    assert builds[-1]["commit_sha"] == "c" * 40
    m.teardown()


def test_what_a_rollback_accepts(model_env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ORBITAL_ROLLBACK_BUILDS", "1")
    m = _replay()
    app, (first, second) = _two_builds(m)
    # only the latest build is retained
    assert (first["redeployable"], second["redeployable"]) == (False, True)
    rollback = f"/api/v1/apps/{app}/rollback"
    r = m.api.post(rollback, json={"build_id": first["id"]})
    assert r.status_code == 409 and "latest 1 succeeded" in r.text, r.text
    assert m.api.post(rollback, json={"build_id": "nope"}).status_code == 404
    assert m.api.post(rollback, json={}).status_code == 422
    # another app's build
    other = m.create(slug="beta", static=False, branch="main", secrets=False)
    _running(m, other)
    theirs = m.api.get(f"/api/v1/apps/{other}/builds").json()[0]["id"]
    assert m.api.post(rollback, json={"build_id": theirs}).status_code == 404

    # a failed build
    CURRENT["heads"]["main"] = "c" * 40
    m.api.post(f"/api/v1/apps/{app}/deploy")
    m.tick()
    # while a build runs
    assert m.api.post(rollback, json={"build_id": second["id"]}).status_code == 409
    m.build_finishes(pick=0, ok=False)
    m.tick()
    failed = m.api.get(f"/api/v1/apps/{app}/builds").json()[-1]
    assert failed["phase"] == "failed" and not failed["redeployable"]
    assert m.api.post(rollback, json={"build_id": failed["id"]}).status_code == 409

    # a deleting app
    m.delete(other)
    r = m.api.post(f"/api/v1/apps/{other}/rollback", json={"build_id": theirs})
    assert r.status_code == 409
    m.teardown()


@pytest.mark.parametrize("start", ["build_failed", "sleeping", "deploy_failed"])
def test_a_rollback_from_a_failed_or_sleeping_app(model_env, start):  # noqa: F811
    """The common case: the last push broke the build (or the app), and the
    previous build comes back. A sleeping app wakes up on its rollback."""
    m = _replay()
    app, (first, _) = _two_builds(m)
    if start == "build_failed":
        CURRENT["heads"]["main"] = "c" * 40
        m.api.post(f"/api/v1/apps/{app}/deploy")
        m.tick()
        m.build_finishes(pick=0, ok=False)
        m.tick()
    elif start == "sleeping":
        m.goes_idle(app)
        m.tick()
    else:
        m.pods_crash(app, crashing=True)
        m.reboot(app)
        m.tick()
        m.tick()
        m.pods_crash(app, crashing=False)
    assert m.api.get(f"/api/v1/apps/{app}").json()["state"] == start

    r = m.api.post(f"/api/v1/apps/{app}/rollback", json={"build_id": first["id"]})
    assert r.status_code == 202, r.text
    m.tick()
    m.check_all()
    out = m.api.get(f"/api/v1/apps/{app}").json()
    assert (out["state"], out["error"]) == ("deploying", None)
    assert _image_of(m, app) == first["image"]
    m.rollouts_become_ready()
    m.tick()
    m.tick()  # and doesn't fall straight back asleep
    assert m.api.get(f"/api/v1/apps/{app}").json()["state"] == "running"
    m.teardown()


def test_an_image_gone_from_the_registry_says_so(model_env):  # noqa: F811
    m = _replay()
    app, (first, second) = _two_builds(m)
    m.api.post(f"/api/v1/apps/{app}/rollback", json={"build_id": first["id"]})
    m.cluster.pull_failing.add(app)
    m.tick()
    m.tick()
    out = m.api.get(f"/api/v1/apps/{app}").json()
    assert out["state"] == "deploy_failed"
    assert out["error"].startswith("ImagePullBackOff: manifest unknown")
    assert "may have been removed from the registry; deploy to rebuild" in out["error"]
    # not for the latest build: a pull error there is something else
    m.cluster.pull_failing.discard(app)
    m.api.post(f"/api/v1/apps/{app}/rollback", json={"build_id": second["id"]})
    m.cluster.pull_failing.add(app)
    m.tick()
    m.tick()
    out = m.api.get(f"/api/v1/apps/{app}").json()
    assert out["state"] == "deploy_failed"
    assert "registry" not in out["error"]
    m.cluster.pull_failing.clear()
    # nor for an earlier build that crashes: its image was pulled
    m.api.post(f"/api/v1/apps/{app}/rollback", json={"build_id": first["id"]})
    m.pods_crash(app, crashing=True)
    m.tick()
    m.tick()
    out = m.api.get(f"/api/v1/apps/{app}").json()
    assert out["state"] == "deploy_failed"
    assert out["error"].startswith("CrashLoopBackOff") and "registry" not in out["error"]
    assert _rollouts("failed") >= 1
    m.pods_crash(app, crashing=False)
    m.teardown()


def test_a_deploy_of_a_given_commit_builds_it_and_pins_the_app(model_env):  # noqa: F811
    m = _replay()
    app = m.create(slug="alpha", static=False, branch="main", secrets=False)
    _running(m, app)
    deploy = f"/api/v1/apps/{app}/deploy"
    for bad in ("abc123", "g" * 40, "a" * 41, "--upload-pack=x", ""):
        assert m.api.post(deploy, json={"commit": bad}).status_code == 422, bad

    commit = "C0FFEE" * 6 + "C0FE"  # any case: stored lowercase
    r = m.api.post(deploy, json={"commit": commit})
    assert r.status_code == 202 and "c0ffeec0ffee" in r.json()["status"], r.text
    assert m.api.get(f"/api/v1/apps/{app}").json()["pinned_commit"] == commit.lower()
    m.tick()
    build = m.api.get(f"/api/v1/apps/{app}/builds").json()[-1]
    assert build["commit_sha"] == commit.lower()
    job = next(o for (k, _, n), o in m.cluster.objects.items() if n == f"build-{build['id']}")
    fetch = next(c for c in job["spec"]["template"]["spec"]["initContainers"]
                 if c["name"] == "fetch")  # fmt: skip
    env = {e["name"]: e["value"] for e in fetch["env"]}
    assert (env["COMMIT_SHA"], env["COMMIT_PINNED"]) == (commit.lower(), "true")
    m.build_finishes(pick=0, ok=True)
    m.tick()
    m.rollouts_become_ready()
    m.tick()

    # a change that rebuilds the image rebuilds the pinned commit...
    r = m.api.patch(f"/api/v1/apps/{app}", json={"main_file": "other.py"})
    assert r.status_code == 200, r.text
    m.tick()
    assert m.api.get(f"/api/v1/apps/{app}/builds").json()[-1]["commit_sha"] == commit.lower()
    m.build_finishes(pick=0, ok=True)
    m.tick()
    # ...but another branch is tracked from its head, unpinned
    r = m.api.patch(f"/api/v1/apps/{app}", json={"branch": "release"})
    assert r.json()["pinned_commit"] is None
    m.tick()
    assert m.api.get(f"/api/v1/apps/{app}/builds").json()[-1]["commit_sha"] == "b" * 40
    m.teardown()


def test_a_build_of_the_branch_head_does_not_require_its_commit(model_env):  # noqa: F811
    """Only a pinned commit makes the clone fetch it by id (and fail
    without it): a branch head's build keeps the shallow clone's fallback."""
    m = _replay()
    app = m.create(slug="alpha", static=False, branch="main", secrets=False)
    m.tick()
    build = m.api.get(f"/api/v1/apps/{app}/builds").json()[-1]
    job = next(o for (k, _, n), o in m.cluster.objects.items() if n == f"build-{build['id']}")
    fetch = next(c for c in job["spec"]["template"]["spec"]["initContainers"]
                 if c["name"] == "fetch")  # fmt: skip
    assert "COMMIT_PINNED" not in {e["name"] for e in fetch["env"]}
    m.teardown()
