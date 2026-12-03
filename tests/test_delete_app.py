"""Reconciler._delete_app and orphan GC: cluster cleanup + in-memory metrics teardown."""

from unittest.mock import Mock, patch

import pytest

from orbital.config import get_settings
from orbital.k8s import metrics
from orbital.k8s.reconciler import _APP_ID_LABEL, Reconciler
from orbital.models import App, AppState, AppType, PendingAction


def make_app(slug="demo") -> App:
    return App(
        id=slug,
        slug=slug,
        repo_url="https://github.com/x/y",
        branch="main",
        app_type=AppType.streamlit,
        state=AppState.running,
        owner_groups=[],
        allowed_groups=[],
        pending_action=PendingAction.delete,
    )


def _core(*secrets: Mock) -> Mock:
    core = Mock()
    core.list_namespaced_secret.return_value = Mock(items=list(secrets))
    return core


@pytest.fixture
def reconciler(monkeypatch, tmp_path):
    monkeypatch.setenv("ORBITAL_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    get_settings.cache_clear()
    r = Reconciler()
    yield r
    get_settings.cache_clear()


def test_delete_app_cleans_up_cluster_resources_and_metrics(reconciler):
    app = make_app()
    metrics.store.add(app.id, metrics.Sample(ts=1.0, cpu=0.1, mem=100.0))
    metrics.restart_counts.set(
        app.id, metrics.RestartInfo(count=2, last_reason="Error", last_at=None)
    )
    metrics.volume_usage.set(app.id, metrics.VolumeUsage(used=1.0, capacity=2.0))

    fake_networking = Mock()
    fake_apps_v1 = Mock()
    fake_core = Mock()
    fake_core.list_namespaced_secret.return_value = Mock(items=[])  # build credential Secrets
    fake_batch = Mock()
    fake_batch.list_namespaced_job.return_value = Mock(items=[])
    session = Mock()

    try:
        with (
            patch("orbital.k8s.reconciler.client.networking", return_value=fake_networking),
            patch("orbital.k8s.reconciler.client.apps_v1", return_value=fake_apps_v1),
            patch("orbital.k8s.reconciler.client.core", return_value=fake_core),
            patch("orbital.k8s.reconciler.client.batch", return_value=fake_batch),
        ):
            reconciler._delete_app(session, app)

        fake_networking.delete_namespaced_ingress.assert_called_once_with(
            "app-demo", reconciler.settings.apps_namespace
        )
        fake_apps_v1.delete_namespaced_deployment.assert_called_once_with(
            "app-demo", reconciler.settings.apps_namespace
        )
        fake_core.delete_namespaced_service.assert_called_once_with(
            "app-demo", reconciler.settings.apps_namespace
        )
        fake_core.delete_namespaced_secret.assert_called_once_with(
            "app-demo-secrets", reconciler.settings.apps_namespace
        )
        # its persistent volume, with its data (issue #360)
        fake_core.delete_namespaced_persistent_volume_claim.assert_called_once_with(
            "app-demo", reconciler.settings.apps_namespace
        )
        assert fake_batch.list_namespaced_job.call_count == 2  # builds + scans namespaces
        session.delete.assert_called_once_with(app)
        assert metrics.store.latest(app.id) is None
        assert metrics.restart_counts.get(app.id) is None
        assert metrics.volume_usage.get(app.id) is None
    finally:
        metrics.store.drop(app.id)
        metrics.restart_counts.drop(app.id)
        metrics.volume_usage.drop(app.id)


def test_delete_app_deletes_matching_jobs(reconciler):
    app = make_app()
    job = Mock()
    job.metadata.name = "build-job-1"

    fake_batch = Mock()
    fake_batch.list_namespaced_job.return_value = Mock(items=[job])
    session = Mock()

    with (
        patch("orbital.k8s.reconciler.client.networking", return_value=Mock()),
        patch("orbital.k8s.reconciler.client.apps_v1", return_value=Mock()),
        patch("orbital.k8s.reconciler.client.core", return_value=_core()),
        patch("orbital.k8s.reconciler.client.batch", return_value=fake_batch),
    ):
        reconciler._delete_app(session, app)

    assert fake_batch.delete_namespaced_job.call_count == 2  # one per namespace's matching job
    fake_batch.delete_namespaced_job.assert_any_call(
        "build-job-1", reconciler.settings.builds_namespace, propagation_policy="Background"
    )


def test_delete_app_deletes_its_build_credential_secrets(reconciler):
    """Build Jobs own their git credential Secrets, but deleting an app
    doesn't wait for the garbage collector to remove them (issue #356)."""
    app = make_app()
    secret = Mock()
    secret.metadata.name = "build-b1-git"
    core = _core(Mock(metadata=None), secret)
    fake_batch = Mock()
    fake_batch.list_namespaced_job.return_value = Mock(items=[])

    with (
        patch("orbital.k8s.reconciler.client.networking", return_value=Mock()),
        patch("orbital.k8s.reconciler.client.apps_v1", return_value=Mock()),
        patch("orbital.k8s.reconciler.client.core", return_value=core),
        patch("orbital.k8s.reconciler.client.batch", return_value=fake_batch),
    ):
        reconciler._delete_app(Mock(), app)

    builds = reconciler.settings.builds_namespace
    core.list_namespaced_secret.assert_called_once_with(
        builds, label_selector=f"app.orbital.io/app-id={app.id}"
    )
    core.delete_namespaced_secret.assert_any_call("build-b1-git", builds)


def test_delete_app_skips_jobs_without_metadata(reconciler):
    app = make_app()
    job = Mock()
    job.metadata.name = "build-job-1"

    fake_batch = Mock()
    fake_batch.list_namespaced_job.return_value = Mock(items=[Mock(metadata=None), job])

    with (
        patch("orbital.k8s.reconciler.client.networking", return_value=Mock()),
        patch("orbital.k8s.reconciler.client.apps_v1", return_value=Mock()),
        patch("orbital.k8s.reconciler.client.core", return_value=_core()),
        patch("orbital.k8s.reconciler.client.batch", return_value=fake_batch),
    ):
        reconciler._delete_app(Mock(), app)

    assert fake_batch.delete_namespaced_job.call_count == 2  # only the real job, per namespace


def _labelled(name: str, app_id: str) -> Mock:
    item = Mock()
    item.metadata.name = name
    item.metadata.labels = {_APP_ID_LABEL: app_id}
    return item


def test_gc_deletes_orphans_and_skips_items_without_metadata(reconciler):
    fake_apps_v1 = Mock()
    fake_apps_v1.list_namespaced_deployment.return_value = Mock(
        items=[Mock(metadata=None), _labelled("app-gone", "gone"), _labelled("app-live", "live")]
    )
    fake_core = Mock()
    fake_core.list_namespaced_service.return_value = Mock(items=[])
    fake_core.list_namespaced_secret.return_value = Mock(items=[])
    # a volume left by a deleted app goes too (issue #360)
    fake_core.list_namespaced_persistent_volume_claim.return_value = Mock(
        items=[_labelled("app-gone", "gone"), _labelled("app-live", "live")]
    )
    fake_networking = Mock()
    fake_networking.list_namespaced_ingress.return_value = Mock(items=[])

    with (
        patch("orbital.k8s.reconciler.client.networking", return_value=fake_networking),
        patch("orbital.k8s.reconciler.client.apps_v1", return_value=fake_apps_v1),
        patch("orbital.k8s.reconciler.client.core", return_value=fake_core),
    ):
        reconciler._gc_orphaned_resources([make_app("live")])

    fake_apps_v1.delete_namespaced_deployment.assert_called_once_with(
        "app-gone", reconciler.settings.apps_namespace
    )
    fake_core.delete_namespaced_persistent_volume_claim.assert_called_once_with(
        "app-gone", reconciler.settings.apps_namespace
    )
