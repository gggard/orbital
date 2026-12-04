"""Persistent storage per app (issue #360).

- the API: offered only where the platform enables it, Streamlit apps only,
  up to the platform maximum; it grows, never shrinks, and the app restarts
  with it (restart_pending);
- the reconciler, on the in-memory cluster (fake_k8s.py): the claim is
  created before the Deployment that mounts it, grown when the size grows
  (or the size is set back, with a warning, where the StorageClass can't
  grow volumes), kept while the app sleeps, deleted with the app, and swept
  when its app is gone;
- the volume's usage, read from Prometheus (the kubelets' volume stats) and
  served by GET /apps/{id}/metrics.

test_resources_golden.py and test_reconciler_golden.py record the objects;
test_manifest_policy.py checks Pod Security with a volume.
"""

from __future__ import annotations

import logging

import httpx
import pytest
from fake_k8s import FakeCluster
from fastapi.testclient import TestClient
from pydantic import ValidationError

from orbital.config import Settings, get_settings
from orbital.k8s import metrics

NS = "streamlit-apps"


@pytest.fixture(params=["sqlite", "postgres"])
def world(request, tmp_path, monkeypatch):
    """The real API and Reconciler on one database (each of them: deleting
    rows is checked on PostgreSQL too) and an in-memory cluster."""
    if request.param == "postgres":
        url = request.getfixturevalue("postgres_databases")()
    else:
        url = f"sqlite:///{tmp_path}/storage.db"
    for name, value in {
        "ORBITAL_DATABASE_URL": url,
        "ORBITAL_RECONCILER_ENABLED": "false",
        "ORBITAL_UI_AUTH_ENABLED": "false",
        "ORBITAL_SCAN_ENABLED": "false",
        "ORBITAL_APP_STORAGE_ENABLED": "true",
        "ORBITAL_APP_STORAGE_MAX_SIZE": "20Gi",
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
    # no metrics-server; no Prometheus unless a test sets prometheus_url
    monkeypatch.setattr(metrics, "fetch_app_usage", lambda app_id, settings: None)
    monkeypatch.setattr(metrics, "fetch_pod_restarts", lambda app_id, settings: None)
    db.init_engine(url)
    with TestClient(api) as c:
        yield c, cluster, rec.Reconciler()
    get_settings.cache_clear()


def _create(api, **fields):
    body = {"slug": "notes", "repo_url": "https://github.com/x/y", **fields}
    r = api.post("/api/v1/apps", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _running(world, **fields) -> dict:
    """An app built, deployed and running."""
    api, cluster, reconciler = world
    app = _create(api, **fields)
    reconciler.tick()  # build started
    for name, job in cluster.jobs("streamlit-builds"):
        if not job["status"]:
            cluster.finish_job("streamlit-builds", name, ok=True)
    reconciler.tick()  # built: deploying
    cluster.finish_rollouts()
    reconciler.tick()  # running
    app = api.get(f"/api/v1/apps/{app['id']}").json()
    assert app["state"] == "running", app
    return app


def _claim(cluster, app) -> dict | None:
    return cluster.objects.get(("persistent_volume_claim", NS, f"app-{app['id']}"))


def _deployment(cluster, app) -> dict:
    return cluster.objects[("deployment", NS, f"app-{app['id']}")]


def _mounts_volume(cluster, app) -> bool:
    pod = _deployment(cluster, app)["spec"]["template"]["spec"]
    return any(v.get("persistentVolumeClaim") for v in pod["volumes"])


def _activity(api) -> list[str]:
    # (auth is off: the caller is an admin)
    return [e["text"] for e in api.get("/api/v1/admin/activity").json()]


# -- the API ---------------------------------------------------------------------------


def test_an_app_asks_for_storage_and_says_it_has_it(world):
    api, _, _ = world
    app = _create(api, storage_size="2Gi")
    assert app["storage_size"] == "2Gi"
    assert _create(api, slug="plain")["storage_size"] is None


def test_the_console_learns_whether_storage_is_offered(world):
    api, _, _ = world
    me = api.get("/api/v1/me").json()
    assert (me["storage_enabled"], me["storage_max_size"]) == (True, "20Gi")


@pytest.mark.parametrize(
    ("size", "message"),
    [
        ("21Gi", "at most 20Gi (platform maximum)"),
        ("1Ti", "at most 20Gi (platform maximum)"),
        ("1G", "whole size in Mi, Gi or Ti"),
        ("0Gi", "whole size in Mi, Gi or Ti"),
        ("1.5Gi", "whole size in Mi, Gi or Ti"),
        ("-1Gi", "whole size in Mi, Gi or Ti"),
        ("1Gi\n", "whole size in Mi, Gi or Ti"),
    ],
)
def test_a_size_must_be_a_whole_size_within_the_platform_maximum(world, size, message):
    api, _, _ = world
    r = api.post(
        "/api/v1/apps",
        json={"slug": "notes", "repo_url": "https://github.com/x/y", "storage_size": size},
    )
    assert r.status_code == 422 and message in r.text, r.text


def test_storage_is_refused_where_the_platform_doesnt_offer_it(world, monkeypatch):
    api, _, _ = world
    app = _create(api, storage_size="1Gi")
    monkeypatch.setenv("ORBITAL_APP_STORAGE_ENABLED", "false")
    get_settings.cache_clear()
    r = api.post(
        "/api/v1/apps",
        json={"slug": "other", "repo_url": "https://github.com/x/y", "storage_size": "1Gi"},
    )
    assert r.status_code == 422 and "not enabled on this platform" in r.text
    # an app that has a volume keeps it, and can still say so
    r = api.patch(f"/api/v1/apps/{app['id']}", json={"storage_size": "1Gi"})
    assert r.status_code == 200, r.text
    r = api.patch(f"/api/v1/apps/{app['id']}", json={"storage_size": "2Gi"})
    assert r.status_code == 422 and "not enabled on this platform" in r.text


def test_static_sites_have_no_storage(world):
    api, _, _ = world
    r = api.post("/api/v1/apps", json={
        "slug": "site", "repo_url": "https://github.com/x/y", "app_type": "static",
        "storage_size": "1Gi",
    })  # fmt: skip
    assert r.status_code == 422 and "only valid for streamlit and python apps" in r.text
    site = _create(api, slug="site", app_type="static")
    r = api.patch(f"/api/v1/apps/{site['id']}", json={"storage_size": "1Gi"})
    assert r.status_code == 422 and "does not apply to static apps" in r.text


def test_storage_grows_never_shrinks_and_restarts_the_app(world):
    api, cluster, reconciler = world
    app = _running(world, storage_size="1Gi")
    path = f"/api/v1/apps/{app['id']}"

    r = api.patch(path, json={"storage_size": "512Mi"})
    assert r.status_code == 422 and "can only grow (the volume has 1Gi)" in r.text
    # the same size, written another way: nothing to do
    r = api.patch(path, json={"storage_size": "1024Mi"})
    assert (r.json()["storage_size"], r.json()["restart_pending"]) == ("1Gi", False)
    # no field to remove it: null leaves it as it is
    r = api.patch(path, json={"storage_size": None, "tags": ["x"]})
    assert r.status_code == 200 and r.json()["storage_size"] == "1Gi"

    r = api.patch(path, json={"storage_size": "3Gi"})
    assert (r.json()["storage_size"], r.json()["restart_pending"]) == ("3Gi", True)
    assert "persistent storage grown: 3Gi" in _activity(api)

    reconciler.tick()
    assert _claim(cluster, app)["spec"]["resources"]["requests"]["storage"] == "3Gi"
    app = api.get(path).json()
    assert (app["state"], app["restart_pending"]) == ("deploying", False)


def test_a_refused_change_changes_nothing(world):
    api, _, _ = world
    app = _create(api, storage_size="1Gi")
    r = api.patch(f"/api/v1/apps/{app['id']}", json={"tags": ["kept?"], "storage_size": "99Gi"})
    assert r.status_code == 422
    assert api.get(f"/api/v1/apps/{app['id']}").json()["tags"] == []


# -- the reconciler --------------------------------------------------------------------


def test_the_volume_is_created_before_the_deployment_that_mounts_it(world):
    api, cluster, reconciler = world
    app = _create(api, storage_size="2Gi")
    reconciler.tick()
    assert _claim(cluster, app) is None  # building: nothing runs yet
    created = []
    real_call = cluster._call_locked

    def spy(op, kind, *args, **kwargs):
        if op == "create":
            created.append(kind)
        return real_call(op, kind, *args, **kwargs)

    cluster._call_locked = spy
    for name, _ in cluster.jobs("streamlit-builds"):
        cluster.finish_job("streamlit-builds", name, ok=True)
    reconciler.tick()
    assert created.index("persistent_volume_claim") < created.index("deployment")
    claim = _claim(cluster, app)
    assert claim["metadata"]["labels"]["app.orbital.io/app-id"] == app["id"]
    assert claim["spec"]["resources"]["requests"]["storage"] == "2Gi"
    assert _deployment(cluster, app)["spec"]["strategy"] == {"type": "Recreate"}
    assert _mounts_volume(cluster, app)


def test_storage_added_to_a_running_app_restarts_it_with_the_volume(world):
    api, cluster, reconciler = world
    app = _running(world)
    assert _claim(cluster, app) is None and not _mounts_volume(cluster, app)
    assert _deployment(cluster, app)["spec"]["strategy"]["type"] == "RollingUpdate"

    r = api.patch(f"/api/v1/apps/{app['id']}", json={"storage_size": "1Gi"})
    assert r.json()["restart_pending"] is True
    assert "persistent storage added: 1Gi" in _activity(api)
    reconciler.tick()
    assert _claim(cluster, app) is not None and _mounts_volume(cluster, app)
    assert _deployment(cluster, app)["spec"]["strategy"] == {"type": "Recreate"}
    assert api.get(f"/api/v1/apps/{app['id']}").json()["state"] == "deploying"


def test_storage_added_to_a_sleeping_app_waits_for_it_to_wake(world):
    api, cluster, reconciler = world
    app = _running(world)
    from orbital import db
    from orbital.models import App, AppState

    with db.session_scope(write=True) as s:
        s.get(App, app["id"]).state = AppState.sleeping
    api.patch(f"/api/v1/apps/{app['id']}", json={"storage_size": "1Gi"})
    reconciler.tick()
    assert _claim(cluster, app) is None  # asleep: nothing restarts
    api.post(f"/api/v1/apps/{app['id']}/wake")
    reconciler.tick()  # woken, and re-applied with the volume at once
    assert _claim(cluster, app) is not None and _mounts_volume(cluster, app)


def test_a_volume_that_cant_grow_keeps_its_size_and_says_why(world):
    api, cluster, reconciler = world
    app = _running(world, storage_size="1Gi")
    cluster.fixed_size_volumes = True
    api.patch(f"/api/v1/apps/{app['id']}", json={"storage_size": "5Gi"})
    reconciler.tick()

    app = api.get(f"/api/v1/apps/{app['id']}").json()
    assert app["storage_size"] == "1Gi"  # what the volume has
    assert app["error"] is None  # not a reconciler error: it carries on
    assert app["state"] == "deploying" and not app["restart_pending"]
    assert _claim(cluster, app)["spec"]["resources"]["requests"]["storage"] == "1Gi"
    assert (
        "persistent storage not grown to 5Gi: only dynamically provisioned pvc can be "
        "resized and the storageclass that provisions the pvc must support resize"
    ) in _activity(api)


def test_a_volume_larger_than_asked_stays_as_it_is(world):
    api, cluster, reconciler = world
    app = _running(world, storage_size="1Gi")
    _claim(cluster, app)["spec"]["resources"]["requests"]["storage"] = "10Gi"
    from orbital import db
    from orbital.models import App

    with db.session_scope(write=True) as s:
        s.get(App, app["id"]).secrets_dirty = True  # re-applied
    reconciler.tick()
    assert _claim(cluster, app)["spec"]["resources"]["requests"]["storage"] == "10Gi"


def test_other_api_errors_on_growing_fail_the_step(world):
    api, cluster, reconciler = world
    app = _running(world, storage_size="1Gi")
    api.patch(f"/api/v1/apps/{app['id']}", json={"storage_size": "2Gi"})
    cluster.fail_after, cluster.fail_next = 1, 1  # the read works, the patch doesn't
    reconciler.tick()
    app = api.get(f"/api/v1/apps/{app['id']}").json()
    assert app["error"].startswith("reconciler error: ApiException")
    assert (app["storage_size"], app["restart_pending"]) == ("2Gi", True)  # retried
    reconciler.tick()
    assert _claim(cluster, app)["spec"]["resources"]["requests"]["storage"] == "2Gi"


def _settle(world) -> None:
    _, cluster, reconciler = world
    for _ in range(3):
        for name, job in cluster.jobs("streamlit-builds"):
            if not job["status"]:
                cluster.finish_job("streamlit-builds", name, ok=True)
        cluster.finish_rollouts()
        reconciler.tick()


def test_the_volume_outlives_restarts_redeploys_and_sleep(world):
    api, cluster, reconciler = world
    app = _running(world, storage_size="1Gi")
    claim = _claim(cluster, app)
    path = f"/api/v1/apps/{app['id']}"
    api.post(f"{path}/reboot")
    _settle(world)
    api.post(f"{path}/deploy")
    _settle(world)
    assert len(cluster.jobs("streamlit-builds")) == 2  # rebuilt

    from datetime import UTC, datetime, timedelta

    from orbital import db
    from orbital.models import App

    with db.session_scope(write=True) as s:
        s.get(App, app["id"]).last_active_at = datetime.now(UTC) - timedelta(days=30)
    reconciler.tick()
    assert api.get(path).json()["state"] == "sleeping"
    assert _deployment(cluster, app)["spec"]["replicas"] == 0
    api.post(f"{path}/wake")
    _settle(world)
    assert api.get(path).json()["state"] == "running"
    assert _claim(cluster, app) is claim  # the same claim all along, never replaced
    assert _mounts_volume(cluster, app)


def test_deleting_the_app_deletes_its_volume(world):
    api, cluster, reconciler = world
    app = _running(world, storage_size="1Gi")
    api.delete(f"/api/v1/apps/{app['id']}")
    reconciler.tick()
    assert _claim(cluster, app) is None
    assert not cluster.objects_of(app["id"])


def test_the_orphan_sweep_takes_volumes_whose_app_is_gone(world, monkeypatch):
    api, cluster, reconciler = world
    from orbital.k8s import reconciler as rec

    monkeypatch.setattr(rec, "_GC_INTERVAL_SECONDS", -1)
    app = _running(world, storage_size="1Gi")
    labels = {"app.orbital.io/app-id": "0rphan0rphan"}
    cluster.objects[("persistent_volume_claim", NS, "app-0rphan0rphan")] = {
        "metadata": {"name": "app-0rphan0rphan", "labels": labels}, "spec": {}, "status": {},
    }  # fmt: skip
    reconciler.tick()
    assert ("persistent_volume_claim", NS, "app-0rphan0rphan") not in cluster.objects
    assert _claim(cluster, app) is not None


# -- usage -----------------------------------------------------------------------------


def _prometheus(monkeypatch, result=None, *, error: Exception | None = None):
    """Prometheus's answer to the volume stats query; returns the queries made."""
    queries = []

    def get(url, params, timeout, verify=True):
        queries.append((url, params["query"]))
        if error:
            raise error
        request = httpx.Request("GET", url)
        return httpx.Response(200, json={"status": "success", "data": {"result": result or []}},
                              request=request)  # fmt: skip

    monkeypatch.setattr(metrics.httpx, "get", get)
    return queries


def _series(name: str, claim: str, value: str, namespace: str = NS) -> dict:
    labels = {"__name__": f"kubelet_volume_stats_{name}_bytes", "namespace": namespace,
              "persistentvolumeclaim": claim}  # fmt: skip
    return {"metric": labels, "value": [1700000000.0, value]}


def test_volume_usage_comes_from_the_kubelets_stats_in_prometheus(monkeypatch):
    queries = _prometheus(monkeypatch, [
        _series("used", "app-a", "1000"), _series("capacity", "app-a", "4000"),
        # the same volume scraped twice
        _series("used", "app-a", "1200"),
        # no capacity: incomplete
        _series("used", "app-b", "5"),
        {"metric": {"__name__": "kubelet_volume_stats_used_bytes"}, "value": [0, "1"]},
        {"metric": _series("used", "app-c", "1")["metric"], "value": [0]},
    ])  # fmt: skip
    settings = Settings(prometheus_url="http://prometheus:9090/")
    usage = metrics.fetch_volume_usage(settings)
    assert usage == {"app-a": metrics.VolumeUsage(used=1200.0, capacity=4000.0)}
    assert queries == [(
        "http://prometheus:9090/api/v1/query",
        '{__name__=~"kubelet_volume_stats_(used|capacity)_bytes",namespace="streamlit-apps"}',
    )]  # fmt: skip


def test_without_prometheus_there_is_no_usage(monkeypatch):
    queries = _prometheus(monkeypatch)
    assert metrics.fetch_volume_usage(Settings()) is None
    assert queries == []


def test_prometheus_failing_is_logged_once_per_outage(monkeypatch, caplog):
    settings = Settings(prometheus_url="http://prometheus:9090")
    monkeypatch.setattr(metrics, "_prometheus_answered", True)
    _prometheus(monkeypatch, error=httpx.ConnectError("refused"))
    with caplog.at_level(logging.INFO, logger="orbital.k8s.metrics"):
        assert metrics.fetch_volume_usage(settings) is None
        assert metrics.fetch_volume_usage(settings) is None
        _prometheus(monkeypatch, [])
        assert metrics.fetch_volume_usage(settings) == {}
    assert [r.getMessage() for r in caplog.records] == [
        "volume usage unavailable from Prometheus: refused",
        "volume usage: Prometheus answers again",
    ]


def test_running_apps_volumes_are_sampled_and_served(world, monkeypatch):
    api, cluster, reconciler = world
    app = _running(world, storage_size="1Gi")
    plain = _running(world, slug="plain")
    path = f"/api/v1/apps/{app['id']}/metrics"
    assert api.get(path).json()["storage"] == {"size": "1Gi", "used": None, "capacity": None}
    assert api.get(f"/api/v1/apps/{plain['id']}/metrics").json()["storage"] is None

    reconciler.settings = Settings(prometheus_url="http://prometheus:9090")
    queries = _prometheus(monkeypatch, [
        _series("used", f"app-{app['id']}", "268435456"),
        _series("capacity", f"app-{app['id']}", "1073741824"),
        _series("used", "app-somebody-else", "1"), _series("capacity", "app-somebody-else", "2"),
    ])  # fmt: skip
    try:
        reconciler._last_sample = 0.0
        reconciler.tick()
        assert len(queries) == 1  # one query for every app
        assert api.get(path).json()["storage"] == {
            "size": "1Gi", "used": 268435456.0, "capacity": 1073741824.0,
        }  # fmt: skip
        # nothing to ask when no running app has a volume
        api.delete(f"/api/v1/apps/{app['id']}")
        reconciler.tick()
        reconciler._last_sample = 0.0
        reconciler.tick()
        assert len(queries) == 1
        assert metrics.volume_usage.get(app["id"]) is None  # forgotten with its app
    finally:
        metrics.volume_usage.drop(app["id"])


# -- settings --------------------------------------------------------------------------


@pytest.mark.parametrize("size", ["", "lots", "-1Gi", "0"])
def test_the_platform_maximum_must_be_a_storage_quantity(size):
    with pytest.raises(ValidationError, match="ORBITAL_APP_STORAGE_MAX_SIZE"):
        Settings(app_storage_max_size=size)


def test_storage_is_off_by_default():
    settings = Settings()
    assert (settings.app_storage_enabled, settings.app_storage_class) == (False, "")
