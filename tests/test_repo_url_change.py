"""Changing an app's repository URL (issue #384).

API: `repo_url` in PATCH /apps/{id} is validated like on create, unpins and
rebuilds the app, is recorded in the activity log, and re-checks the app's
git credential against the new URL (refused unless the same request
replaces or detaches it). Builds record the repository they fetched: only
those of the app's current repository can be redeployed.

Through the real reconciler on the in-memory cluster of
tests/test_reconciler_model.py: the new repository is built, earlier builds
are no longer redeployable, and a change made during a build is built once
that build ends.
"""

from __future__ import annotations

import pytest
import test_git_credentials as creds
from test_git_credentials import (
    ADMIN,
    ALICE,
    API,
    REPO,
    _client,
    as_user,
    create_app,
    listed,
    ssh_cred,
    token_cred,
)
from test_reconciler_model import CURRENT, _replay, backend, model_env  # noqa: F401
from test_rollback import FIRST, SECOND, _running, _two_builds

MOVED = "https://github.com/acme/moved"
# the credential tests' fixtures (assigned, not imported: no shadowing lint)
client, git = creds.client, creds.git


@pytest.fixture(params=["sqlite", "postgres"])
def any_db_client(request, tmp_path, monkeypatch, git):
    """test_git_credentials' any_db_client (its `backend` fixture is the
    state machine's here)."""
    from fastapi.testclient import TestClient

    from orbital.config import get_settings

    if request.param == "postgres":
        url = request.getfixturevalue("postgres_databases")()
    else:
        url = f"sqlite:///{tmp_path}/test.db"
    app = _client(url, monkeypatch)
    with TestClient(app) as c:
        c.app = app
        yield c
    app.dependency_overrides.clear()
    get_settings.cache_clear()


def _patch(client, app, body):
    return client.patch(f"{API}/apps/{app['id']}", json=body)


# -- the API ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "url", ["file:///etc", "/srv/repo", "-oProxy=x", "https://github.com/x y", "x" * 2049, ""]
)
def test_the_url_is_validated_like_on_create(client, url):
    as_user(client, ALICE)
    app = create_app(client).json()
    r = _patch(client, app, {"repo_url": url})
    assert r.status_code == 422, r.text
    assert client.get(f"{API}/apps/{app['id']}").json()["repo_url"] == REPO


def test_a_change_unpins_rebuilds_and_is_recorded(client):
    from orbital import db
    from orbital.models import App, AppState, PendingAction

    as_user(client, ALICE)
    app = create_app(client).json()
    with db.session_scope() as s:  # running, pinned by a rollback
        row = s.get(App, app["id"])
        row.state, row.pending_action, row.pinned_commit = (
            AppState.running, PendingAction.none, FIRST,
        )  # fmt: skip

    unchanged = _patch(client, app, {"repo_url": REPO}).json()
    assert (unchanged["pending_action"], unchanged["pinned_commit"]) == ("none", FIRST)

    r = _patch(client, app, {"repo_url": MOVED})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["repo_url"] == MOVED
    assert (out["pending_action"], out["pinned_commit"]) == ("deploy", None)
    # the webhook doesn't change (docs/USER.md)
    assert out["webhook_path"] == app["webhook_path"]
    as_user(client, ADMIN)
    events = {e["text"]: e for e in client.get(f"{API}/admin/activity").json()}
    event = events[f"repository: {MOVED}"]
    assert (event["level"], event["actor"], event["slug"]) == ("info", ALICE.email, "private")


def test_a_password_in_the_url_isnt_recorded(client):
    as_user(client, ALICE)
    app = create_app(client).json()
    assert _patch(client, app, {"repo_url": "https://u:hunter2@github.com/x/y"}).status_code == 200
    as_user(client, ADMIN)
    texts = [e["text"] for e in client.get(f"{API}/admin/activity").json()]
    assert "repository: https://u:[redacted]@github.com/x/y" in texts
    assert not any("hunter2" in t for t in texts)


def test_a_change_during_a_build_is_built_after_it(client):
    """pending_action is set whatever the state (the reconciler waits for
    the build to end): a change during a build used to wait for the next
    deploy - a branch change too."""
    from orbital import db
    from orbital.models import App, AppState, PendingAction

    as_user(client, ALICE)
    app = create_app(client).json()
    for body in ({"repo_url": MOVED}, {"branch": "dev"}):
        with db.session_scope() as s:
            row = s.get(App, app["id"])
            row.state, row.pending_action = AppState.building, PendingAction.none
        assert _patch(client, app, body).json()["pending_action"] == "deploy", body


def test_without_a_credential_nothing_is_tested(client, git):
    as_user(client, ALICE)
    app = create_app(client).json()
    assert _patch(client, app, {"repo_url": MOVED}).status_code == 200
    assert git.calls == []


def test_the_credential_is_tested_against_the_new_url_and_branch(client, git):
    as_user(client, ALICE)
    cred = token_cred(client, "team", scope="group").json()
    app = create_app(client, git_credential_id=cred["id"]).json()
    r = _patch(client, app, {"repo_url": MOVED, "branch": "dev"})
    assert r.status_code == 200, r.text
    assert git.calls[-1][:2] == (MOVED, "dev")
    assert r.json()["git_credential_id"] == cred["id"]

    # it can't reach the new repository: refused, nothing changes
    git.error = "git ls-remote failed: fatal: repository not found"
    r = _patch(client, app, {"repo_url": REPO})
    assert r.status_code == 422 and "repository not found" in r.text
    out = client.get(f"{API}/apps/{app['id']}").json()
    assert (out["repo_url"], out["branch"]) == (MOVED, "dev")


@pytest.mark.parametrize(
    ("url", "why"),
    [
        ("https://gitlab.com/acme/private", "the credential is for github.com"),
        ("git@github.com:acme/private.git", "an HTTPS token needs an https:// repository URL"),
        ("http://github.com/acme/private", "an HTTPS token needs an https:// repository URL"),
    ],
)
def test_a_credential_that_doesnt_fit_is_refused(client, git, url, why):
    as_user(client, ALICE)
    cred = token_cred(client, "mine").json()
    app = create_app(client, git_credential_id=cred["id"]).json()
    calls = len(git.calls)
    r = _patch(client, app, {"repo_url": url})
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert why in detail and "replace it (git_credential_id) or detach it (null)" in detail
    assert len(git.calls) == calls, "never sent to another host"
    out = client.get(f"{API}/apps/{app['id']}").json()
    assert (out["repo_url"], out["git_credential_id"]) == (REPO, cred["id"])


def test_the_credential_can_be_replaced_in_the_same_request(client, git):
    as_user(client, ALICE)
    token = token_cred(client, "token").json()
    app = create_app(client, git_credential_id=token["id"]).json()
    key = ssh_cred(client).json()
    url = "git@github.com:acme/moved.git"
    r = _patch(client, app, {"repo_url": url, "git_credential_id": key["id"]})
    assert r.status_code == 200, r.text
    assert (r.json()["repo_url"], r.json()["git_credential_name"]) == (url, "deploy")
    assert git.calls[-1][0] == url
    assert set(listed(client)) == {"deploy"}  # the app's own token went with it

    # a new credential is checked against the new URL, not the old one
    other = token_cred(client, "other").json()
    r = _patch(client, app, {"repo_url": MOVED + ".git", "git_credential_id": key["id"]})
    assert r.status_code == 422 and "an SSH deploy key needs an SSH repository URL" in r.text
    r = _patch(client, app, {"repo_url": MOVED, "git_credential_id": other["id"]})
    assert r.status_code == 200 and r.json()["git_credential_name"] == "other"


def test_the_credential_can_be_detached_in_the_same_request(any_db_client, git):
    """On PostgreSQL too: the app's own credential is deleted with the change."""
    client = any_db_client
    as_user(client, ALICE)
    cred = token_cred(client, "mine").json()
    app = create_app(client, git_credential_id=cred["id"]).json()
    calls = len(git.calls)
    body = {"repo_url": "https://gitlab.com/acme/public", "git_credential_id": None}
    r = _patch(client, app, body)
    assert r.status_code == 200, r.text
    assert r.json()["git_credential_id"] is None and listed(client) == {}
    assert len(git.calls) == calls  # a public repository: nothing to test
    assert client.delete(f"{API}/apps/{app['id']}").status_code == 202


# -- with the reconciler ------------------------------------------------------------


def _moved(m, app):
    r = m.api.patch(f"/api/v1/apps/{app}", json={"repo_url": MOVED})
    assert r.status_code == 200, r.text
    return r.json()


def test_builds_record_their_repository_and_only_the_current_ones_redeploy(backend):  # noqa: F811
    m = _replay()
    app, (first, second) = _two_builds(m)
    assert first["repo_url"] == second["repo_url"] == "https://github.com/x/y"

    _moved(m, app)
    builds = m.api.get(f"/api/v1/apps/{app}/builds").json()
    assert not any(b["redeployable"] for b in builds), "none of the new repository yet"
    r = m.api.post(f"/api/v1/apps/{app}/rollback", json={"build_id": first["id"]})
    assert r.status_code == 409 and "built from another repository" in r.text

    _running(m, app)  # the new repository, built from its branch head
    *old, third = m.api.get(f"/api/v1/apps/{app}/builds").json()
    assert [b["id"] for b in old] == [first["id"], second["id"]]
    assert third["repo_url"] == MOVED and third["commit_sha"] == SECOND
    assert [b["redeployable"] for b in (*old, third)] == [False, False, True]
    m.check_all()

    # back to the first repository: its builds are redeployable again (the
    # commits are there), the moved one's no longer
    m.api.patch(f"/api/v1/apps/{app}", json={"repo_url": "https://github.com/x/y"})
    builds = m.api.get(f"/api/v1/apps/{app}/builds").json()
    assert [b["redeployable"] for b in builds] == [True, True, False]
    m.teardown()


def test_a_change_unpins_a_rolled_back_app(backend):  # noqa: F811
    m = _replay()
    app, (first, _) = _two_builds(m)
    assert m.api.post(f"/api/v1/apps/{app}/rollback", json={"build_id": first["id"]}).status_code
    m.tick()
    m.rollouts_become_ready()
    m.tick()
    assert m.api.get(f"/api/v1/apps/{app}").json()["pinned_commit"] == FIRST

    out = _moved(m, app)
    assert (out["pinned_commit"], out["pending_action"]) == (None, "deploy")
    _running(m, app)
    newest = m.api.get(f"/api/v1/apps/{app}/builds").json()[-1]
    assert (newest["repo_url"], newest["commit_sha"]) == (MOVED, SECOND), "the branch head"
    m.teardown()


def test_a_change_during_a_build_is_built_when_it_ends(backend):  # noqa: F811
    m = _replay()
    app = m.create(slug="alpha", static=False, branch="main", secrets=False)
    m.tick()  # building the first repository
    assert _moved(m, app)["pending_action"] == "deploy"
    m.tick()  # still building: no second build at once
    assert len(m.api.get(f"/api/v1/apps/{app}/builds").json()) == 1
    m.build_finishes(pick=0, ok=True)
    m.tick()  # the first build ends; the deploy waits for the next tick
    _running(m, app)
    builds = m.api.get(f"/api/v1/apps/{app}/builds").json()
    assert [b["repo_url"] for b in builds] == ["https://github.com/x/y", MOVED]
    assert CURRENT["heads"]["main"] == builds[-1]["commit_sha"]
    m.teardown()
