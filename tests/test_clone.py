"""Cloning an app (issue #385): POST /apps/{id}/clone.

What's copied (settings, secrets, storage size, the git credential) and
what isn't (builds, the pinned commit, the webhook token and secret); type
changes through a clone; overrides validated like a new app; the git
credential cases (fits, doesn't fit, an app's own credential); who may
clone; activity. The credential paths run on PostgreSQL too, which enforces
the foreign keys of the copied credential.

Who may call the endpoint is also checked by tests/test_authz_matrix.py.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from test_git_credentials import REPO, TOKEN, Git, ssh_cred, token_cred

from orbital import crypto, gitutil
from orbital.api.security import User, get_current_user
from orbital.config import get_settings

ADMIN = User(email="carol@example.com", groups=["admins"], role="admin")
ALICE = User(email="alice@example.com", groups=["data-team"], role="creator")
OTTO = User(email="otto@example.com", groups=["other-team"], role="creator")
OSCAR = User(email="oscar@example.com", groups=["data-team", "other-team"], role="creator")
VERA = User(email="vera@example.com", groups=["data-team"], role="viewer")
API = "/api/v1"
SECRETS = 'API_KEY = "s3cret"\n'


def _app(url, monkeypatch):
    for name, value in {
        "ORBITAL_DATABASE_URL": url,
        "ORBITAL_RECONCILER_ENABLED": "false",
        "ORBITAL_UI_AUTH_ENABLED": "true",
        "ORBITAL_SESSION_SECRET": "x" * 32,
        "ORBITAL_ADMIN_GROUPS": '["admins"]',
        "ORBITAL_CREATOR_GROUPS": '["data-team", "other-team"]',
        "ORBITAL_VIEWER_GROUPS": '["data-team"]',
        "ORBITAL_APP_STORAGE_ENABLED": "true",
        "ORBITAL_APP_STORAGE_MAX_SIZE": "20Gi",
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    from orbital import db
    from orbital.main import app

    db.init_engine(url)
    return app


@pytest.fixture
def git(monkeypatch) -> Git:
    fake = Git()
    monkeypatch.setattr(gitutil, "resolve_branch_head", fake)
    return fake


@pytest.fixture(params=["sqlite", "postgres"])
def backend(request, tmp_path):
    if request.param == "postgres":
        return request.getfixturevalue("postgres_databases")()
    return f"sqlite:///{tmp_path}/test.db"


def _client_for(url, monkeypatch):
    app = _app(url, monkeypatch)
    with TestClient(app) as c:
        c.app = app
        as_user(c, ALICE)
        yield c
    app.dependency_overrides.clear()
    get_settings.cache_clear()


@pytest.fixture
def client(tmp_path, monkeypatch, git):
    yield from _client_for(f"sqlite:///{tmp_path}/test.db", monkeypatch)


@pytest.fixture
def any_db_client(backend, monkeypatch, git):
    yield from _client_for(backend, monkeypatch)


def as_user(client, user: User):
    client.app.dependency_overrides[get_current_user] = lambda: user


def create(client, slug="src", **extra):
    body = {"slug": slug, "repo_url": "https://github.com/acme/app", **extra}
    r = client.post(f"{API}/apps", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def clone(client, source, slug="copy", **overrides):
    return client.post(f"{API}/apps/{source['id']}/clone", json={"slug": slug, **overrides})


def secrets_of(client, app) -> str:
    r = client.get(f"{API}/apps/{app['id']}/secrets")
    assert r.status_code == 200, r.text
    return r.text


def activity(client) -> list[tuple[str, str]]:
    as_user(client, ADMIN)
    events = client.get(f"{API}/admin/activity").json()
    return [(e["slug"], e["text"]) for e in events]


def _set(app_id: str, **columns) -> None:
    from orbital import db
    from orbital.models import App

    with db.session_scope(write=True) as session:
        row = session.get(App, app_id)
        for name, value in columns.items():
            setattr(row, name, value)


# -- what's copied ---------------------------------------------------------------------


SETTINGS = {
    "branch": "dev",
    "main_file": "app/main.py",
    "public": False,
    "allowed_groups": ["analysts"],
    "owner_groups": ["data-team", "partners"],
    "tags": ["ml", "prod"],
    "hibernate_enabled": False,
    "hibernate_after_seconds": 600,
    "poll_enabled": True,
    "poll_interval_seconds": 300,
    "storage_size": "2Gi",
}


def test_a_clone_copies_the_settings_and_secrets(client):
    source = create(client, secrets_toml=SECRETS, **SETTINGS)
    r = clone(client, source)
    assert r.status_code == 201, r.text
    copy = r.json()
    for field, value in SETTINGS.items():
        assert copy[field] == value, field
    assert copy["repo_url"] == source["repo_url"]
    assert copy["app_type"] == "streamlit"
    assert copy["python_version"] == source["python_version"]
    assert copy["slug"] == "copy" and copy["id"] != source["id"]
    assert copy["state"] == "created" and copy["pending_action"] == "deploy"
    assert secrets_of(client, copy) == SECRETS


def test_secrets_are_re_encrypted(client):
    from orbital import db
    from orbital.models import App

    source = create(client, secrets_toml=SECRETS)
    copy = clone(client, source).json()
    with db.session_scope() as session:
        a, b = session.get(App, source["id"]), session.get(App, copy["id"])
        assert a.secrets_toml != b.secrets_toml
        assert crypto.decrypt(b.secrets_toml, get_settings()) == SECRETS


def test_what_isnt_copied(client):
    source = create(client)
    client.post(f"{API}/apps/{source['id']}/webhook-secret")
    _set(
        source["id"],
        pinned_commit="a" * 40,
        current_build_id="b1",
        current_image="registry/app:b1",
        state="running",
    )
    copy = clone(client, source).json()
    assert copy["pinned_commit"] is None
    assert copy["current_build_id"] is None
    assert copy["webhook_secret_set"] is False
    assert copy["webhook_path"] != source["webhook_path"]
    assert client.get(f"{API}/apps/{copy['id']}/builds").json() == []


def test_overrides_replace_the_sources_values(client):
    source = create(client, secrets_toml=SECRETS, tags=["a"], storage_size="1Gi")
    copy = clone(
        client,
        source,
        repo_url="https://github.com/acme/fork",
        branch="staging",
        tags=["staging"],
        public=False,
        secrets_toml='X = "1"\n',
        storage_size="5Gi",
    ).json()
    assert copy["repo_url"] == "https://github.com/acme/fork"
    assert copy["branch"] == "staging"
    assert copy["tags"] == ["staging"]
    assert copy["public"] is False
    assert copy["storage_size"] == "5Gi"
    assert secrets_of(client, copy) == 'X = "1"\n'


def test_null_drops_secrets_and_storage(client):
    source = create(client, secrets_toml=SECRETS, storage_size="1Gi")
    copy = clone(client, source, secrets_toml=None, storage_size=None).json()
    assert copy["storage_size"] is None
    assert secrets_of(client, copy) == ""


def test_the_clone_and_the_source_record_it(client):
    source = create(client)
    clone(client, source)
    events = activity(client)
    assert ("copy", "cloned from src") in events
    assert ("src", "cloned to copy") in events


# -- type changes ----------------------------------------------------------------------


def test_streamlit_to_static_must_drop_secrets_and_storage(client):
    source = create(client, secrets_toml=SECRETS, storage_size="1Gi")
    r = clone(client, source, app_type="static")
    assert r.status_code == 422
    assert "secrets" in r.json()["detail"] and "secrets_toml to null" in r.json()["detail"]
    r = clone(client, source, app_type="static", secrets_toml=None)
    assert r.status_code == 422
    assert "storage_size to null" in r.json()["detail"]
    r = clone(client, source, app_type="static", secrets_toml=None, storage_size=None)
    assert r.status_code == 201, r.text
    copy = r.json()
    assert copy["app_type"] == "static"
    assert copy["main_file"] is None and copy["python_version"] is None
    assert copy["output_dir"] == "."
    assert copy["storage_size"] is None


def test_streamlit_to_static_with_its_settings(client):
    source = create(client, main_file="app.py")
    copy = clone(
        client, source, app_type="static", build_command="npm run build", output_dir="dist"
    ).json()
    assert copy["app_type"] == "static"
    assert (copy["build_command"], copy["output_dir"]) == ("npm run build", "dist")
    assert copy["main_file"] is None


def test_python_to_streamlit(client):
    source = create(
        client,
        app_type="python",
        start_command="uvicorn main:app --host 0.0.0.0 --port $PORT",
        health_path="/healthz",
        secrets_toml=SECRETS,
        storage_size="1Gi",
    )
    copy = clone(client, source, app_type="streamlit").json()
    assert copy["app_type"] == "streamlit"
    assert copy["main_file"] == "streamlit_app.py"
    assert copy["start_command"] is None and copy["health_path"] is None
    assert copy["python_version"] == source["python_version"]
    assert copy["storage_size"] == "1Gi"
    assert secrets_of(client, copy) == SECRETS


def test_streamlit_to_python_needs_a_start_command(client):
    source = create(client)
    r = clone(client, source, app_type="python")
    assert r.status_code == 422
    assert "start_command is required" in r.text
    copy = clone(client, source, app_type="python", start_command="python app.py").json()
    assert (copy["start_command"], copy["health_path"]) == ("python app.py", "/")
    assert copy["main_file"] is None


def test_static_to_streamlit(client):
    source = create(client, app_type="static", output_dir="site")
    copy = clone(client, source, app_type="streamlit").json()
    assert copy["output_dir"] == "."
    assert copy["main_file"] == "streamlit_app.py"
    assert copy["python_version"] == get_settings().default_python_version


# -- validation ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"slug": "Not_DNS"}, "DNS-safe"),
        ({"repo_url": "/etc/passwd"}, "remote git URL"),
        ({"repo_url": None}, "repo_url"),
        ({"branch": "-x"}, "branch"),
        ({"start_command": "python app.py"}, "only valid for python apps"),
        ({"storage_size": "1GB"}, "storage_size"),
        ({"secrets_toml": "not = toml = here"}, "invalid TOML"),
        ({"python_version": "2.7"}, "unsupported python version"),
        ({"storage_size": "50Gi"}, "platform maximum"),
        ({"hibernate_after_seconds": True}, "hibernate_after_seconds"),
    ],
)
def test_overrides_are_validated_like_a_new_app(client, overrides, message):
    source = create(client)
    r = clone(client, source, **overrides)
    assert r.status_code == 422, r.text
    assert message in r.text


def test_a_clones_errors_name_the_field(client):
    source = create(client)
    r = clone(client, source, branch="-x")
    assert r.json()["detail"][0]["loc"][-1] == "branch"


def test_the_slug_must_be_free(client):
    source = create(client)
    r = clone(client, source, slug="src")
    assert r.status_code == 409
    clone(client, source)
    assert clone(client, source).status_code == 409


def test_unknown_app(client):
    r = client.post(f"{API}/apps/nope/clone", json={"slug": "copy"})
    assert r.status_code == 404


def test_a_disabled_platform_feature_is_refused(client, monkeypatch):
    source = create(client, storage_size="1Gi")
    monkeypatch.setenv("ORBITAL_APP_STORAGE_ENABLED", "false")
    get_settings.cache_clear()
    r = clone(client, source)
    assert r.status_code == 422 and "not enabled" in r.text
    assert clone(client, source, storage_size=None).status_code == 201


# -- permissions -----------------------------------------------------------------------


def test_who_may_clone(client):
    source = create(client, owner_groups=["data-team"])
    as_user(client, VERA)  # sees it, read-only role
    assert clone(client, source, slug="by-vera").status_code == 403
    as_user(client, OTTO)  # a creator who doesn't see it
    assert clone(client, source, slug="by-otto").status_code == 404
    as_user(client, ADMIN)
    assert clone(client, source, slug="by-admin").status_code == 201


def test_owner_groups_default_to_the_sources(client):
    source = create(client, owner_groups=["data-team", "partners"])
    assert clone(client, source).json()["owner_groups"] == ["data-team", "partners"]


def test_owner_groups_follow_the_create_rule(client):
    source = create(client)
    r = clone(client, source, owner_groups=["partners"])
    assert r.status_code == 403
    assert "one of your own groups" in r.text
    as_user(client, ADMIN)
    assert clone(client, source, owner_groups=["partners"]).status_code == 201


def test_a_public_clone_needs_the_right_to_publish(client, monkeypatch):
    source = create(client, public=True)
    monkeypatch.setenv("ORBITAL_PUBLIC_SHARING_GROUPS", '["publishers"]')
    get_settings.cache_clear()
    r = clone(client, source)
    assert r.status_code == 403 and "public" in r.text
    assert clone(client, source, public=False).status_code == 201


def test_a_clone_of_an_app_admins_own_alone(client):
    as_user(client, ADMIN)
    source = create(client, owner_groups=[])
    assert clone(client, source).json()["owner_groups"] == []


# -- git credentials -------------------------------------------------------------------


def test_a_group_credential_is_reused_and_tested(any_db_client, git):
    client = any_db_client
    cred = token_cred(client, scope="group").json()
    source = create(client, repo_url=REPO, git_credential_id=cred["id"])
    git.calls.clear()
    r = clone(client, source, branch="staging")
    assert r.status_code == 201, r.text
    assert r.json()["git_credential_id"] == cred["id"]
    assert [(url, branch) for url, branch, _ in git.calls] == [(REPO, "staging")]


def test_a_credential_that_doesnt_fit_the_new_url(client):
    cred = token_cred(client, scope="group").json()
    source = create(client, repo_url=REPO, git_credential_id=cred["id"])
    r = clone(client, source, repo_url="https://gitlab.com/acme/app")
    assert r.status_code == 422
    assert "git_credential_id" in r.json()["detail"] and "gh" in r.json()["detail"]
    r = clone(client, source, repo_url="https://gitlab.com/acme/app", git_credential_id=None)
    assert r.status_code == 201, r.text
    assert r.json()["git_credential_id"] is None


def test_a_credential_the_user_may_not_attach(client):
    as_user(client, OTTO)
    cred = token_cred(client, scope="group").json()  # other-team's
    as_user(client, ADMIN)
    source = create(client, repo_url=REPO, owner_groups=["data-team"], git_credential_id=cred["id"])
    as_user(client, ALICE)
    r = clone(client, source)
    assert r.status_code == 422
    assert "git_credential_id" in r.json()["detail"]
    other = token_cred(client, name="mine", scope="group").json()
    r = clone(client, source, git_credential_id=other["id"])
    assert r.status_code == 201, r.text
    assert r.json()["git_credential_name"] == "mine"


def test_a_failed_access_test_creates_nothing(client, git):
    cred = token_cred(client, scope="group").json()
    source = create(client, repo_url=REPO, git_credential_id=cred["id"])
    git.error = "fatal: Authentication failed"
    r = clone(client, source)
    assert r.status_code == 422 and "access test" in r.text
    names = [a["slug"] for a in client.get(f"{API}/apps").json()]
    assert names == ["src"]


def test_an_apps_own_credential_is_copied(any_db_client, git):
    from orbital import db
    from orbital.models import GitCredential

    client = any_db_client
    cred = token_cred(client, name="copy", scope="app").json()  # name taken: copy-2
    source = create(client, repo_url=REPO, git_credential_id=cred["id"])
    r = clone(client, source)
    assert r.status_code == 201, r.text
    copy = r.json()
    assert copy["git_credential_id"] not in (None, cred["id"])
    assert copy["git_credential_name"] == "copy-2"
    with db.session_scope() as session:
        new = session.get(GitCredential, copy["git_credential_id"])
        old = session.get(GitCredential, cred["id"])
        assert new.scope.value == "app" and new.host == old.host and new.kind == old.kind
        assert new.created_by == ALICE.email
        assert crypto.decrypt(new.secret, get_settings()) == TOKEN
    listed = {c["name"]: c["apps"] for c in client.get(f"{API}/git-credentials").json()}
    assert listed == {"copy": ["src"], "copy-2": ["copy"]}


def test_an_apps_own_deploy_key_needs_an_ssh_url(client):
    cred = ssh_cred(client, scope="app").json()
    source = create(
        client, repo_url="git@github.com:acme/private.git", git_credential_id=cred["id"]
    )
    r = clone(client, source, repo_url=REPO)
    assert r.status_code == 422 and "git_credential_id" in r.json()["detail"]
    copy = clone(client, source).json()
    assert copy["git_credential_name"] == "copy"


def test_another_credential_instead_of_the_sources(client):
    own = token_cred(client, name="own", scope="app").json()
    shared = token_cred(client, name="shared", scope="group").json()
    source = create(client, repo_url=REPO, git_credential_id=own["id"])
    copy = clone(client, source, git_credential_id=shared["id"]).json()
    assert copy["git_credential_name"] == "shared"
    names = {c["name"] for c in client.get(f"{API}/git-credentials").json()}
    assert names == {"own", "shared"}  # no copy of the app's own
    # the source's own credential can't be named: it belongs to the source
    r = clone(client, source, slug="other", git_credential_id=own["id"])
    assert r.status_code == 409


def test_a_copied_credentials_name_fits(client):
    long = "a" * 63
    own = token_cred(client, name="own", scope="app").json()
    token_cred(client, name=long, scope="group")  # the clone's slug is taken as a name
    source = create(client, repo_url=REPO, git_credential_id=own["id"])
    copy = clone(client, source, slug=long).json()
    assert copy["git_credential_name"] == "a" * 61 + "-2"


def test_lists_stored_as_null_clone_as_empty(client):
    source = create(client)
    _set(source["id"], allowed_groups=None)
    assert clone(client, source).json()["allowed_groups"] == []
