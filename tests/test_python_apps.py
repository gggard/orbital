"""Python web apps (issue #361): a third app type, started by the app's own
command (Gradio, Dash, Panel, Shiny, FastAPI, Flask...).

- the API: start_command is required and checked (shlex, one line, a program
  first), health_path is a URL path; the fields of other types are refused;
  a new command rebuilds the app, a new health path restarts it;
- the build: the command becomes the image's CMD, a JSON array, with $PORT
  replaced by the app's port (detect.sh is run in test_detect.py, and fuzzed
  in test_build_inputs_properties.py);
- the reconciler, on the in-memory cluster (fake_k8s.py): the Deployment's
  probes, PORT, the secrets file, the path-routing prefix.

test_resources_golden.py records the objects; test_manifest_policy.py checks
Pod Security for this type too.
"""

from __future__ import annotations

import json

import pytest
from fake_k8s import FakeCluster
from fastapi.testclient import TestClient
from pydantic import ValidationError

from orbital.config import Settings, get_settings
from orbital.k8s import builder, metrics, resources
from orbital.models import App, AppType
from orbital.schemas import AppCreate, start_command_argv

NS = "streamlit-apps"
BUILDS = "streamlit-builds"
FASTAPI = "uvicorn main:app --host 0.0.0.0 --port $PORT"


@pytest.fixture(params=["sqlite", "postgres"])
def world(request, tmp_path, monkeypatch):
    """The real API and Reconciler on one database and an in-memory cluster."""
    if request.param == "postgres":
        url = request.getfixturevalue("postgres_databases")()
    else:
        url = f"sqlite:///{tmp_path}/python.db"
    for name, value in {
        "ORBITAL_DATABASE_URL": url,
        "ORBITAL_RECONCILER_ENABLED": "false",
        "ORBITAL_UI_AUTH_ENABLED": "false",
        "ORBITAL_SCAN_ENABLED": "false",
        "ORBITAL_APP_STORAGE_ENABLED": "true",
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    from orbital import db
    from orbital.k8s import client
    from orbital.k8s import reconciler as rec
    from orbital.main import app as api

    cluster = FakeCluster()
    for name in ("core", "apps_v1", "batch", "networking"):
        monkeypatch.setattr(client, name, lambda: cluster)
    monkeypatch.setattr(rec, "resolve_branch_head", lambda url, branch: "a" * 40)
    monkeypatch.setattr(metrics, "fetch_app_usage", lambda app_id, settings: None)
    monkeypatch.setattr(metrics, "fetch_pod_restarts", lambda app_id, settings: None)
    db.init_engine(url)
    with TestClient(api) as c:
        yield c, cluster, rec.Reconciler()
    get_settings.cache_clear()


def _post(api, **fields):
    body = {"slug": "api", "repo_url": "https://github.com/x/y", "app_type": "python", **fields}
    return api.post("/api/v1/apps", json=body)


def _create(api, **fields) -> dict:
    fields.setdefault("start_command", FASTAPI)
    r = _post(api, **fields)
    assert r.status_code == 201, r.text
    return r.json()


def _build(world) -> None:
    api, cluster, reconciler = world
    for name, job in cluster.jobs(BUILDS):
        if not job["status"]:
            cluster.finish_job(BUILDS, name, ok=True)


def _running(world, **fields) -> dict:
    api, cluster, reconciler = world
    app = _create(api, **fields)
    reconciler.tick()  # build started
    _build(world)
    reconciler.tick()  # built: deploying
    cluster.finish_rollouts()
    reconciler.tick()  # running
    app = api.get(f"/api/v1/apps/{app['id']}").json()
    assert app["state"] == "running", app
    return app


def _container(cluster, app) -> dict:
    deployment = cluster.objects[("deployment", NS, f"app-{app['id']}")]
    return deployment["spec"]["template"]["spec"]["containers"][0]


def _env(container: dict) -> dict[str, str]:
    return {e["name"]: e["value"] for e in container["env"]}


def _detect_env(cluster) -> list[dict[str, str]]:
    """The detect container's environment of each build Job, oldest first."""
    out = []
    for _, job in cluster.jobs(BUILDS):
        pod = job["spec"]["template"]["spec"]
        detect = next(c for c in pod["initContainers"] if c["name"] == "detect")
        out.append({e["name"]: e["value"] for e in detect["env"]})
    return out


# -- the API ----------------------------------------------------------------------


def test_a_python_app_is_created_with_its_command_and_defaults(world):
    api, _, _ = world
    app = _create(api)
    assert app["app_type"] == "python"
    assert app["start_command"] == FASTAPI
    assert app["health_path"] == "/"
    assert app["python_version"] == Settings().default_python_version
    assert (app["main_file"], app["build_command"], app["output_dir"]) == (None, None, ".")


def test_the_command_is_required_and_belongs_to_python_apps(world):
    api, _, _ = world
    r = _post(api)
    assert r.status_code == 422 and "start_command is required for python apps" in r.text
    for app_type in ("streamlit", "static"):
        for field, value in (("start_command", "python app.py"), ("health_path", "/ok")):
            r = _post(api, app_type=app_type, **{field: value})
            assert r.status_code == 422, (app_type, field)
            assert f"{field} is only valid for python apps" in r.text
    for field, value in (("main_file", "app.py"), ("build_command", "npm run build"),
                         ("output_dir", "dist")):  # fmt: skip
        r = _post(api, start_command="python app.py", **{field: value})
        assert r.status_code == 422 and f"{field} is only valid for" in r.text, field


@pytest.mark.parametrize(
    "command, error",
    [
        ("", "must not be empty"),
        ("   ", "must not be empty"),
        ("python app.py\nrm -rf /", "single line"),
        ("python\tapp.py", "single line"),
        ("python 'app.py", "can't be split into words"),
        ("python app.py \\", "can't be split into words"),
        ("'' app.py", "must start with a program name"),
        ("--port 8000", "not an option"),
        ("x" * 501, "at most 500 characters"),
        (" ".join(["a"] * 101), "at most 100 words"),
    ],
)
def test_a_command_that_could_be_misread_is_refused(command, error):
    with pytest.raises(ValidationError, match=error):
        AppCreate(slug="a", repo_url="https://h/r", app_type=AppType.python,
                  start_command=command)  # fmt: skip


@pytest.mark.parametrize(
    "path", ["", "health", "/with space", "/a\nb", "/<script>", "/" + "a" * 200, "//\\"]
)
def test_a_health_path_must_be_a_url_path(path):
    with pytest.raises(ValidationError, match="health_path must be a URL path"):
        AppCreate(slug="a", repo_url="https://h/r", app_type=AppType.python,
                  start_command="python app.py", health_path=path)  # fmt: skip


@pytest.mark.parametrize("path", ["/", "/healthz", "/_stcore/health", "/api/v1/ping?full=1"])
def test_health_paths_that_are_accepted(path):
    app = AppCreate(slug="a", repo_url="https://h/r", app_type=AppType.python,
                    start_command="python app.py", health_path=path)  # fmt: skip
    assert app.health_path == path


def test_the_command_is_stored_trimmed():
    app = AppCreate(slug="a", repo_url="https://h/r", app_type=AppType.python,
                    start_command="  python app.py  ")  # fmt: skip
    assert app.start_command == "python app.py"


def test_the_command_is_split_like_a_shell_and_port_replaced():
    assert start_command_argv(FASTAPI, 8501) == [
        "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8501",
    ]  # fmt: skip
    assert start_command_argv("gunicorn app:server -b 0.0.0.0:${PORT}", 9000) == [
        "gunicorn", "app:server", "-b", "0.0.0.0:9000",
    ]  # fmt: skip
    # quoted words stay whole; $PORTS and $HOME are not the port, and no
    # other expansion happens (there is no shell)
    assert start_command_argv("""python -c 'print("a b")' $PORTS $HOME""", 1) == [
        "python", "-c", 'print("a b")', "$PORTS", "$HOME",
    ]  # fmt: skip
    assert start_command_argv("env A=$PORT python app.py", 8501) == [
        "env", "A=8501", "python", "app.py",
    ]  # fmt: skip


def test_a_new_command_rebuilds_the_app(world):
    api, cluster, reconciler = world
    app = _running(world)
    r = api.patch(f"/api/v1/apps/{app['id']}", json={"start_command": "gradio app.py"})
    assert r.status_code == 200, r.text
    assert r.json()["start_command"] == "gradio app.py"
    assert r.json()["pending_action"] == "deploy"
    reconciler.tick()
    assert json.loads(_detect_env(cluster)[-1]["START_COMMAND_JSON"]) == ["gradio", "app.py"]
    # the same command again changes nothing
    _build(world)
    reconciler.tick()
    cluster.finish_rollouts()
    reconciler.tick()
    r = api.patch(f"/api/v1/apps/{app['id']}", json={"start_command": "gradio app.py"})
    assert r.json()["pending_action"] == "none"


def test_a_new_health_path_restarts_the_app_without_a_build(world):
    api, cluster, reconciler = world
    app = _running(world)
    builds = len(cluster.jobs(BUILDS))
    r = api.patch(f"/api/v1/apps/{app['id']}", json={"health_path": "/healthz"})
    assert r.status_code == 200, r.text
    assert (r.json()["health_path"], r.json()["restart_pending"]) == ("/healthz", True)
    assert r.json()["pending_action"] == "none"
    reconciler.tick()
    probe = _container(cluster, app)["readinessProbe"]["httpGet"]
    assert probe["path"] == "/healthz"
    assert _container(cluster, app)["livenessProbe"]["httpGet"]["path"] == "/healthz"
    assert len(cluster.jobs(BUILDS)) == builds
    cluster.finish_rollouts()
    reconciler.tick()
    app = api.get(f"/api/v1/apps/{app['id']}").json()
    assert (app["state"], app["restart_pending"]) == ("running", False)


def test_fields_of_other_types_are_refused_on_update(world):
    api, _, _ = world
    app = _create(api)
    for field, value in (("main_file", "app.py"), ("build_command", "npm run build"),
                         ("output_dir", "dist")):  # fmt: skip
        r = api.patch(f"/api/v1/apps/{app['id']}", json={field: value})
        assert r.status_code == 422 and f"{field} does not apply to python apps" in r.text
    streamlit = api.post("/api/v1/apps", json={"slug": "st", "repo_url": "https://h/r"}).json()
    for field, value in (("start_command", "python app.py"), ("health_path", "/ok")):
        r = api.patch(f"/api/v1/apps/{streamlit['id']}", json={field: value})
        assert r.status_code == 422 and f"{field} does not apply to streamlit apps" in r.text


# -- the build and the runtime ------------------------------------------------------


def test_the_build_gets_the_command_as_a_json_cmd(world):
    api, cluster, reconciler = world
    app = _create(api, python_version="3.12")
    reconciler.tick()
    (env,) = _detect_env(cluster)
    assert env["APP_TYPE"] == "python"
    assert json.loads(env["START_COMMAND_JSON"]) == [
        "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8501",
    ]  # fmt: skip
    # the Streamlit base image of its Python version
    assert env["BASE_IMAGE"].split("@")[0] == Settings().base_image_for("3.12")
    assert app["python_version"] == "3.12"


def test_other_types_get_no_command():
    settings = Settings()
    for app_type in (AppType.streamlit, AppType.static):
        app = App(app_type=app_type, start_command="python app.py")
        assert builder.start_command_json(app, settings) == ""


def test_the_running_app_listens_on_port_and_is_probed_at_its_health_path(world):
    api, cluster, _ = world
    app = _running(world, health_path="/healthz", secrets_toml='token = "s3cr3t"\n')
    container = _container(cluster, app)
    env = _env(container)
    assert env["PORT"] == "8501"
    assert env["ORBITAL_SECRETS_FILE"] == resources.SECRETS_FILE
    assert "STREAMLIT_SERVER_BASE_URL_PATH" not in env and "ORBITAL_BASE_PATH" not in env
    assert container["readinessProbe"]["httpGet"] == {"path": "/healthz", "port": 8501}
    secrets = next(m for m in container["volumeMounts"] if m["name"] == "secrets")
    assert secrets == {"name": "secrets", "mountPath": "/etc/orbital/secrets.toml",
                       "subPath": "secrets.toml", "readOnly": True}  # fmt: skip
    ingress = cluster.objects[("ingress", NS, f"app-{app['id']}")]
    annotations = ingress["metadata"]["annotations"]
    assert annotations["nginx.ingress.kubernetes.io/proxy-read-timeout"] == "3600"


def test_an_app_without_secrets_has_no_secrets_file(world):
    _, cluster, _ = world
    app = _running(world)
    container = _container(cluster, app)
    assert "ORBITAL_SECRETS_FILE" not in _env(container)
    assert all(m["name"] != "secrets" for m in container["volumeMounts"])


def test_python_apps_can_have_persistent_storage(world):
    _, cluster, _ = world
    app = _running(world, storage_size="1Gi")
    assert app["storage_size"] == "1Gi"
    assert _env(_container(cluster, app))["ORBITAL_DATA_DIR"] == "/data"
    assert ("persistent_volume_claim", NS, f"app-{app['id']}") in cluster.objects


def test_path_routing_passes_the_prefix(world, monkeypatch):
    api, cluster, reconciler = world
    app = _running(world, health_path="/healthz")
    monkeypatch.setenv("ORBITAL_ROUTING_MODE", "path")
    get_settings.cache_clear()
    reconciler.settings = get_settings()
    reconciler.tick()  # the routing change is converged: a restart
    container = _container(cluster, app)
    prefix = reconciler.settings.base_url_path(app["slug"])
    assert prefix
    env = _env(container)
    assert (env["ORBITAL_BASE_PATH"], env["SCRIPT_NAME"]) == (prefix, prefix)
    assert container["readinessProbe"]["httpGet"]["path"] == f"{prefix}/healthz"
    cluster.finish_rollouts()
    reconciler.tick()
    deployment = cluster.objects[("deployment", NS, f"app-{app['id']}")]
    restarted = deployment["spec"]["template"]["metadata"]["annotations"]
    reconciler.tick()  # converged: no restart on every tick
    again = cluster.objects[("deployment", NS, f"app-{app['id']}")]
    assert again["spec"]["template"]["metadata"]["annotations"] == restarted


def test_an_app_without_a_health_path_is_probed_at_the_root():
    # (an app the API created always has one; a row written otherwise still works)
    app = App(id="0123456789ab", slug="api", app_type=AppType.python, start_command="x")
    for settings, path in ((Settings(), "/"), (Settings(routing_mode="path"), "/app/api/")):
        container = resources.deployment(app, "img", settings, "t0")["spec"]["template"]["spec"][
            "containers"
        ][0]
        assert container["readinessProbe"]["httpGet"]["path"] == path, settings.routing_mode
