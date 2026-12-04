"""API smoke tests (reconciler disabled, no cluster needed)."""

import pytest
from fastapi.testclient import TestClient

from orbital.config import get_settings


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setenv("ORBITAL_RECONCILER_ENABLED", "false")
    monkeypatch.setenv("ORBITAL_UI_AUTH_ENABLED", "false")  # .env may enable it
    get_settings.cache_clear()
    from orbital import db
    from orbital.main import app

    db.init_engine(f"sqlite:///{tmp_path}/test.db")
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def make_app(client, slug="demo"):
    return client.post(
        "/api/v1/apps",
        json={"slug": slug, "repo_url": "https://github.com/x/y", "branch": "main"},
    )


def test_create_and_list(client):
    r = make_app(client)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["state"] == "created"
    assert body["slug"] == "demo"
    assert body["webhook_path"].startswith("/webhooks/apps/")
    assert client.get("/api/v1/apps").json()[0]["id"] == body["id"]


def test_duplicate_slug_rejected(client):
    assert make_app(client).status_code == 201
    assert make_app(client).status_code == 409


def test_invalid_slug_rejected(client):
    r = client.post(
        "/api/v1/apps", json={"slug": "Bad_Slug!", "repo_url": "https://github.com/x/y"}
    )
    assert r.status_code == 422


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("slug", "demo\n"),
        ("repo_url", "https://github.com/x/y\n"),
        ("repo_url", "git@github.com:x/y\n"),
        ("main_file", "app.py\n"),
        ("main_file", "src/app.py\n"),
        ("output_dir", "dist\n"),
    ],
)
def test_a_trailing_newline_is_rejected(client, field, value):
    # "^...$" with re.match accepted a value ending in "\n" (issue #377)
    body = {"slug": "demo", "repo_url": "https://github.com/x/y", field: value}
    if field == "output_dir":
        body["app_type"] = "static"
    r = client.post("/api/v1/apps", json=body)
    assert r.status_code == 422, r.text
    assert client.get("/api/v1/apps").json() == []


@pytest.mark.parametrize(("field", "value"), [("main_file", "app.py\n"), ("output_dir", "dist\n")])
def test_a_trailing_newline_is_rejected_on_update(client, field, value):
    app_type = "static" if field == "output_dir" else "streamlit"
    body = {"slug": "demo", "repo_url": "https://github.com/x/y", "app_type": app_type}
    app_id = client.post("/api/v1/apps", json=body).json()["id"]
    r = client.patch(f"/api/v1/apps/{app_id}", json={field: value})
    assert r.status_code == 422, r.text


def test_unsupported_python_version(client):
    r = client.post(
        "/api/v1/apps",
        json={"slug": "py", "repo_url": "https://x/y", "python_version": "2.7"},
    )
    assert r.status_code == 422


# -- Dockerfile-injection guards (issue #76) --------------------------------
# main_file/output_dir get spliced into generated Dockerfile instruction
# lines (src/orbital/k8s/scripts.py); a '"', backslash or newline could break
# out of the intended instruction and inject arbitrary Dockerfile syntax.


def test_main_file_dockerfile_injection_rejected(client):
    r = client.post(
        "/api/v1/apps",
        json={
            "slug": "inject",
            "repo_url": "https://github.com/x/y",
            "main_file": '"]\nUSER root\nCMD ["sh',
        },
    )
    assert r.status_code == 422


def test_main_file_path_traversal_rejected(client):
    r = client.post(
        "/api/v1/apps",
        json={
            "slug": "traversal",
            "repo_url": "https://github.com/x/y",
            "main_file": "../../etc/passwd",
        },
    )
    assert r.status_code == 422


def test_main_file_absolute_path_rejected(client):
    r = client.post(
        "/api/v1/apps",
        json={"slug": "absolute", "repo_url": "https://github.com/x/y", "main_file": "/etc/passwd"},
    )
    assert r.status_code == 422


def test_valid_main_file_subdirectory_accepted(client):
    r = client.post(
        "/api/v1/apps",
        json={
            "slug": "validmain",
            "repo_url": "https://github.com/x/y",
            "main_file": "app/streamlit_app.py",
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["main_file"] == "app/streamlit_app.py"


def test_output_dir_dockerfile_injection_rejected(client):
    r = client.post(
        "/api/v1/apps",
        json={
            "slug": "staticinject",
            "repo_url": "https://github.com/x/y",
            "app_type": "static",
            "output_dir": 'dist"\nUSER root',
        },
    )
    assert r.status_code == 422


def test_output_dir_traversal_rejected(client):
    r = client.post(
        "/api/v1/apps",
        json={
            "slug": "statictraversal",
            "repo_url": "https://github.com/x/y",
            "app_type": "static",
            "output_dir": "../secrets",
        },
    )
    assert r.status_code == 422


def test_valid_output_dir_accepted(client):
    r = client.post(
        "/api/v1/apps",
        json={
            "slug": "validoutput",
            "repo_url": "https://github.com/x/y",
            "app_type": "static",
            "output_dir": "build/dist",
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["output_dir"] == "build/dist"


def test_build_command_still_allows_arbitrary_shell_syntax(client):
    """build_command intentionally runs arbitrary shell (it's the app's own
    build step) - it must not be charset-restricted like main_file/output_dir,
    only kept from splicing into the Dockerfile as a string literal."""
    r = client.post(
        "/api/v1/apps",
        json={
            "slug": "buildcmd",
            "repo_url": "https://github.com/x/y",
            "app_type": "static",
            "build_command": 'echo "hi" && rm -rf node_modules/.cache',
        },
    )
    assert r.status_code == 201, r.text


def test_update_main_file_dockerfile_injection_rejected(client):
    app_id = make_app(client).json()["id"]
    r = client.patch(
        f"/api/v1/apps/{app_id}",
        json={"main_file": '"]\nUSER root\nCMD ["sh'},
    )
    assert r.status_code == 422


def test_secrets_validation(client):
    app_id = make_app(client).json()["id"]
    bad = client.put(f"/api/v1/apps/{app_id}/secrets", json={"secrets_toml": "not = ["})
    assert bad.status_code == 422
    ok = client.put(f"/api/v1/apps/{app_id}/secrets", json={"secrets_toml": 'k = "v"'})
    assert ok.status_code == 202
    assert client.get(f"/api/v1/apps/{app_id}/secrets").text == 'k = "v"'


def test_secrets_encrypted_at_rest(client, tmp_path):
    """The API round-trips the plaintext (above), but the raw DB column must
    never hold it - only ciphertext (issue #73)."""
    import sqlite3

    plaintext = 'db_password = "hunter2"'
    app_id = make_app(client, slug="secretive").json()["id"]
    put = client.put(f"/api/v1/apps/{app_id}/secrets", json={"secrets_toml": plaintext})
    assert put.status_code == 202

    conn = sqlite3.connect(tmp_path / "test.db")
    raw = conn.execute("SELECT secrets_toml FROM apps WHERE id = ?", (app_id,)).fetchone()[0]
    conn.close()

    assert raw != plaintext
    assert "hunter2" not in raw
    assert client.get(f"/api/v1/apps/{app_id}/secrets").text == plaintext


def test_webhook_token(client):
    body = make_app(client).json()
    assert client.post(f"/webhooks/apps/{body['id']}/wrong-token").status_code == 404
    assert client.post(body["webhook_path"]).status_code == 202


def test_webhook_rate_limited_per_app(client, monkeypatch):
    from orbital.ratelimit import webhook_limiter

    app_a = make_app(client, slug="rl-a").json()
    app_b = make_app(client, slug="rl-b").json()

    monkeypatch.setenv("ORBITAL_WEBHOOK_RATE_LIMIT_PER_MINUTE", "2")
    get_settings.cache_clear()
    try:
        assert client.post(app_a["webhook_path"]).status_code == 202
        assert client.post(app_a["webhook_path"]).status_code == 202
        r = client.post(app_a["webhook_path"])
        assert r.status_code == 429
        assert r.headers["retry-after"] == "60"

        # a different app_id has its own independent budget
        assert client.post(app_b["webhook_path"]).status_code == 202
    finally:
        webhook_limiter.reset()
        get_settings.cache_clear()


def test_webhook_during_a_build_schedules_the_next_one(client):
    """The running build cloned the branch before the push: dropping the
    push left its commit undeployed (#365)."""
    from orbital import db
    from orbital.models import App, AppState, PendingAction

    body = make_app(client).json()
    with db.session_scope(write=True) as session:
        app = session.get(App, body["id"])
        app.state = AppState.building
        app.pending_action = PendingAction.none

    r = client.post(body["webhook_path"])
    assert r.status_code == 202
    assert r.json()["status"] == "deploy scheduled after the current build"
    with db.session_scope() as session:
        assert session.get(App, body["id"]).pending_action == PendingAction.deploy


def test_webhook_ignored_while_deleting(client):
    from orbital import db
    from orbital.models import App, AppState, PendingAction

    body = make_app(client).json()
    with db.session_scope(write=True) as session:
        app = session.get(App, body["id"])
        app.state = AppState.running
        app.pending_action = PendingAction.delete

    r = client.post(body["webhook_path"])
    assert r.json()["status"].startswith("ignored")

    with db.session_scope(write=True) as session:
        app = session.get(App, body["id"])
        app.state = AppState.deleting
        app.pending_action = PendingAction.none

    r = client.post(body["webhook_path"])
    assert r.json()["status"].startswith("ignored")
    with db.session_scope() as session:
        assert session.get(App, body["id"]).pending_action == PendingAction.none


def test_delete_marks_deleting(client):
    app_id = make_app(client).json()["id"]
    assert client.delete(f"/api/v1/apps/{app_id}").status_code == 202
    assert client.get(f"/api/v1/apps/{app_id}").json()["state"] == "deleting"


# -- tags -------------------------------------------------------------------


def test_create_app_with_tags(client):
    r = client.post(
        "/api/v1/apps",
        json={
            "slug": "tagged",
            "repo_url": "https://github.com/x/y",
            "tags": ["ml", "internal"],
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["tags"] == ["ml", "internal"]


def test_tags_are_trimmed_and_deduped_case_insensitively(client):
    r = client.post(
        "/api/v1/apps",
        json={
            "slug": "dedup",
            "repo_url": "https://x/y",
            "tags": [" ml ", "ML", "", "  ", "ml", "prod"],
        },
    )
    assert r.status_code == 201, r.text
    # first casing seen wins; blanks dropped; exact re-add ignored
    assert r.json()["tags"] == ["ml", "prod"]


def test_tag_too_long_rejected(client):
    r = client.post(
        "/api/v1/apps",
        json={"slug": "longtag", "repo_url": "https://x/y", "tags": ["x" * 41]},
    )
    assert r.status_code == 422


def test_too_many_tags_rejected(client):
    r = client.post(
        "/api/v1/apps",
        json={"slug": "manytags", "repo_url": "https://x/y", "tags": [f"t{i}" for i in range(21)]},
    )
    assert r.status_code == 422


def test_update_app_tags(client):
    app_id = make_app(client).json()["id"]
    assert client.get(f"/api/v1/apps/{app_id}").json()["tags"] == []
    r = client.patch(f"/api/v1/apps/{app_id}", json={"tags": ["a", "b"]})
    assert r.status_code == 200, r.text
    assert r.json()["tags"] == ["a", "b"]
    # omitting tags on a later patch leaves them untouched
    r = client.patch(f"/api/v1/apps/{app_id}", json={"branch": "dev"})
    assert r.json()["tags"] == ["a", "b"]
    # explicit empty list clears them
    r = client.patch(f"/api/v1/apps/{app_id}", json={"tags": []})
    assert r.json()["tags"] == []


def test_tags_endpoint_collects_distinct_tags(client):
    make_app(client, "app1").json()
    app2_id = make_app(client, "app2").json()["id"]
    client.patch(f"/api/v1/apps/{app2_id}", json={"tags": ["ml", "prod"]})
    app3_id = make_app(client, "app3").json()["id"]
    client.patch(f"/api/v1/apps/{app3_id}", json={"tags": ["prod", "web"]})
    assert client.get("/api/v1/tags").json() == {"tags": ["ml", "prod", "web"]}


def test_tags_endpoint_filters_by_substring(client):
    client.patch(f"/api/v1/apps/{make_app(client).json()['id']}", json={"tags": ["ml", "web"]})
    assert client.get("/api/v1/tags?q=ml").json()["tags"] == ["ml"]
    assert client.get("/api/v1/tags?q=nope").json()["tags"] == []


def test_pending_action_is_exposed(client):
    """API clients (the CLI's --wait) use pending_action to tell a request
    the reconciler hasn't picked up yet from one it has finished."""
    app_id = make_app(client).json()["id"]
    assert client.get(f"/api/v1/apps/{app_id}").json()["pending_action"] == "deploy"
    client.delete(f"/api/v1/apps/{app_id}")
    assert client.get(f"/api/v1/apps/{app_id}").json()["pending_action"] == "delete"


def test_restart_pending_is_exposed_until_the_reconciler_applies_secrets(client):
    """`secrets set` only marks the secrets dirty; the reconciler restarts the
    app on a later tick. restart_pending covers that gap, so `orbital wait`
    doesn't return on the app still running with the old secrets."""
    from orbital import db
    from orbital.models import App, AppState, PendingAction

    app_id = make_app(client).json()["id"]
    with db.session_scope() as session:
        app = session.get(App, app_id)
        app.state, app.pending_action, app.current_image = (
            AppState.running, PendingAction.none, "img:1"
        )  # fmt: skip
    assert client.get(f"/api/v1/apps/{app_id}").json()["restart_pending"] is False

    client.put(f"/api/v1/apps/{app_id}/secrets", json={"secrets_toml": 'k = "v"'})
    assert client.get(f"/api/v1/apps/{app_id}").json()["restart_pending"] is True

    with db.session_scope() as session:  # what the reconciler does next tick
        app = session.get(App, app_id)
        app.secrets_dirty, app.state = False, AppState.deploying
    assert client.get(f"/api/v1/apps/{app_id}").json()["restart_pending"] is False


@pytest.mark.parametrize(
    ("state", "image", "pending"),
    [
        ("running", "img:1", True),
        ("deploying", "img:1", True),
        ("deploy_failed", "img:1", True),
        # the reconciler holds the secrets until a restartable state or the
        # next rollout: reporting a restart here would hang `orbital wait`
        ("sleeping", "img:1", False),
        ("building", "img:1", False),
        ("running", None, False),
    ],
)
def test_restart_pending_only_where_the_reconciler_restarts(state, image, pending):
    from orbital.models import App, AppState

    app = App(state=AppState(state), current_image=image, secrets_dirty=True)
    assert app.restart_pending is pending


# -- regressions found by tests/test_api_fuzz.py -------------------------------


@pytest.mark.parametrize("value", [10**20, 30 * 24 * 3600 + 1])
def test_oversized_poll_interval_is_rejected_not_a_crash(client, value):
    """No upper bound used to overflow the SQLite INTEGER column: 500."""
    r = client.post(
        "/api/v1/apps",
        json={"slug": "p", "repo_url": "https://x/y", "poll_interval_seconds": value},
    )
    assert r.status_code == 422, r.text
    app_id = make_app(client).json()["id"]
    r = client.patch(f"/api/v1/apps/{app_id}", json={"poll_interval_seconds": value})
    assert r.status_code == 422, r.text


def test_timestamps_carry_a_utc_offset(client):
    """SQLite drops tzinfo; serialized datetimes must still be RFC 3339
    (with an offset), or browsers parse them as local time."""
    from datetime import datetime

    app_id = make_app(client).json()["id"]
    body = client.get(f"/api/v1/apps/{app_id}").json()  # fresh read from the DB
    for field in ("created_at", "updated_at", "last_active_at"):
        parsed = datetime.fromisoformat(body[field])
        assert parsed.utcoffset() is not None and parsed.utcoffset().total_seconds() == 0, (
            field,
            body[field],
        )


def test_openapi_documents_string_and_list_422_details(client):
    """Handlers raise HTTPException(422, "<message>"), so the documented 422
    body must allow a string detail as well as the field-error list."""
    schema = client.get("/openapi.json").json()
    detail = schema["components"]["schemas"]["HTTPValidationError"]["properties"]["detail"]
    assert {"type": "string"} in detail["anyOf"]
    r = client.post(
        "/api/v1/apps", json={"slug": "p", "repo_url": "https://x/y", "python_version": "2.7"}
    )
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)


@pytest.mark.parametrize(
    ("method", "path_suffix", "body"),
    [
        ("post", "", {"slug": "b", "repo_url": "https://x/y", "hibernate_after_seconds": True}),
        ("post", "", {"slug": "b", "repo_url": "https://x/y", "poll_interval_seconds": True}),
        ("post", "", {"slug": "b", "repo_url": ""}),
        ("post", "", {"slug": "b", "repo_url": "https://x/y", "branch": ""}),
        ("patch", "/{id}", {"hibernate_after_seconds": True}),
        ("patch", "/{id}", {"branch": ""}),
    ],
)
def test_booleans_and_empty_strings_are_rejected(client, method, path_suffix, body):
    """Lax pydantic coerced JSON `true` to 1, and empty branch/repo_url
    were accepted (both found by tests/test_api_fuzz.py)."""
    app_id = make_app(client).json()["id"]
    r = getattr(client, method)("/api/v1/apps" + path_suffix.format(id=app_id), json=body)
    assert r.status_code == 422, r.text


def test_token_ttl_rejects_boolean(client):
    r = client.post("/api/v1/me/tokens", json={"name": "t", "ttl_days": True})
    assert r.status_code == 422, r.text


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("post", "/deploy", None),
        ("post", "/reboot", None),
        ("put", "/secrets", {"secrets_toml": 'k = "v"'}),
        ("patch", "", {"branch": "other"}),
        ("post", "/scan", None),
    ],
)
def test_an_app_being_deleted_cannot_be_changed(client, method, path, body):
    """Deleting is final (SPEC §6): a deploy or a rebuild-triggering change
    used to replace the pending delete (found by test_reconciler_model.py)."""
    app_id = make_app(client).json()["id"]
    assert client.delete(f"/api/v1/apps/{app_id}").status_code == 202
    kwargs = {"json": body} if body is not None else {}
    r = getattr(client, method)(f"/api/v1/apps/{app_id}{path}", **kwargs)
    assert r.status_code == 409, r.text
    assert "being deleted" in r.json()["detail"]
    app = client.get(f"/api/v1/apps/{app_id}").json()
    assert (app["state"], app["pending_action"]) == ("deleting", "delete")


def test_every_route_commits_before_it_responds():
    """get_db commits in its exit code. With FastAPI's default dependency
    scope that runs after the response is sent: a client got 201 for a new
    app and its next request, on another connection, a 404 (found by the
    PostgreSQL e2e job). Every route must declare it with scope="function"."""
    from fastapi.routing import APIRoute

    from orbital.db import get_db
    from orbital.main import app

    def db_dependencies(dependant):
        for sub in dependant.dependencies:
            if sub.call is get_db:
                yield sub
            yield from db_dependencies(sub)

    def api_routes(routes):
        for route in routes:
            if hasattr(route, "original_router"):  # an included router
                yield from api_routes(route.original_router.routes)
            elif isinstance(route, APIRoute):
                yield route

    checked, wrong = 0, []
    for route in api_routes(app.routes):
        for dep in db_dependencies(route.dependant):
            checked += 1
            if dep.scope != "function":
                wrong.append(f"{sorted(route.methods)} {route.path}: scope={dep.scope!r}")
    assert checked > 20, checked
    assert not wrong, "\n".join(wrong)
