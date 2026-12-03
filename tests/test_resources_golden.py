"""The Kubernetes objects orbital.k8s.resources builds, in each configuration
that changes them, against a reviewed record
(tests/snapshots/resources.yaml).

The other tests check the fields that matter for one behaviour each; this
checks every field, so a change to a security context, a probe, a label or
an annotation shows up as a diff to review (found by mutation testing:
docs/DEVELOPMENT.md, "Mutation testing"). test_reconciler_golden.py covers
how the reconciler applies them.

When a change is intended, regenerate the record and review its diff:

    ORBITAL_UPDATE_SNAPSHOTS=1 .venv/bin/pytest tests/test_resources_golden.py
"""

from __future__ import annotations

import base64
import os
from pathlib import Path

import pytest
import yaml

from orbital import crypto
from orbital.config import Settings
from orbital.k8s import resources
from orbital.models import App, AppState, AppType


class _NoAliases(yaml.SafeDumper):
    """Writes each object in full (no &id001 anchors), for a readable record."""

    def ignore_aliases(self, data):
        return True


SNAPSHOT = Path(__file__).parent / "snapshots" / "resources.yaml"
UPDATE = os.environ.get("ORBITAL_UPDATE_SNAPSHOTS") == "1"
RESTARTED = "2026-12-01T12:00:00+00:00"


def _settings(**overrides) -> Settings:
    values = {
        "apps_domain": "apps.example.com",
        "registry_auth_key": "k" * 48,
        "registry_pull_prefix": "registry.example.com",
        **overrides,
    }
    return Settings(**values)


def _app(settings: Settings, **fields) -> App:
    secrets = fields.pop("secrets", None)
    values = {
        "slug": "sales",
        "public": True,
        "hibernate_enabled": True,
        "state": AppState.running,
        "app_type": AppType.streamlit,
        **fields,
    }
    app = App(id="0123456789ab", repo_url="https://h/r", branch="main",
              owner_groups=["data-team"], allowed_groups=["finance"], **values)  # fmt: skip
    if secrets:
        app.secrets_toml = crypto.encrypt(secrets, settings)
    return app


def _objects() -> dict[str, dict | None]:
    default = _settings()
    path = _settings(routing_mode="path", apps_url_port=8080)
    viewer = _settings(auth_enabled=True, oauth2_proxy_auth_url="http://oauth2-proxy/oauth2/auth")
    wake_host = _settings(control_plane_service_host="orbital-control-plane.orbital.svc")
    wake_ip = _settings(control_plane_service_host="10.0.0.7", control_plane_service_port=8001)
    streamlit = _app(default, secrets='[db]\npassword = "s3cr3t"\n')
    static = _app(default, slug="handbook", app_type=AppType.static, output_dir="dist")
    private = _app(viewer, public=False)
    stored = _app(default, storage_size="5Gi")
    python = {"app_type": AppType.python, "python_version": "3.12",
              "start_command": "uvicorn main:app --host 0.0.0.0 --port $PORT",
              "health_path": "/healthz"}
    web = _app(default, slug="api", secrets='token = "s3cr3t"\n', **python)
    return {
        "deployment: streamlit with secrets": resources.deployment(
            streamlit, "registry.example.com/apps/x@sha256:00", default, RESTARTED),
        "deployment: static site": resources.deployment(
            static, "registry.example.com/apps/y@sha256:11", default, RESTARTED),
        "deployment: streamlit, path routing": resources.deployment(
            _app(path), "img", path, RESTARTED),
        "deployment: static, path routing": resources.deployment(
            _app(path, app_type=AppType.static), "img", path, RESTARTED),
        "deployment: python web app with secrets": resources.deployment(
            web, "registry.example.com/apps/z@sha256:22", default, RESTARTED),
        "deployment: python web app, path routing": resources.deployment(
            _app(path, **python), "img", path, RESTARTED),
        "deployment: python web app with persistent storage": resources.deployment(
            _app(default, storage_size="5Gi", **python), "img", default, RESTARTED),
        "deployment: no registry credential": resources.deployment(
            _app(default), "img", _settings(registry_auth_key=""), RESTARTED),
        "deployment: streamlit with persistent storage": resources.deployment(
            stored, "img", default, RESTARTED),
        "persistent volume claim: the cluster's default class": (
            resources.persistent_volume_claim(stored, default)),
        "persistent volume claim: a chosen class": resources.persistent_volume_claim(
            stored, _settings(app_storage_class="fast-ssd")),
        "service": resources.service(streamlit, default),
        "secret": resources.secret(streamlit, default),
        "registry pull secret": resources.registry_pull_secret(default),
        "registry pull secret: registry with a port and a path": resources.registry_pull_secret(
            _settings(registry_pull_prefix="registry.example.com:5000/team/apps")),
        "secret: app without secrets": resources.secret(static, default),
        "ingress: public, subdomain": resources.ingress(streamlit, default),
        "ingress: public, path routing": resources.ingress(_app(path), path),
        "ingress: static site": resources.ingress(static, default),
        "ingress: python web app": resources.ingress(web, default),
        "ingress: private, viewer auth": resources.ingress(private, viewer),
        "ingress: public, activity beacon (hibernation)": resources.ingress(
            _app(wake_host), wake_host),
        "ingress: sleeping, to the wake proxy": resources.ingress(
            _app(wake_host, state=AppState.sleeping), wake_host),
        "ingress: sleeping, hibernation off for the app": resources.ingress(
            _app(wake_host, state=AppState.sleeping, hibernate_enabled=False), wake_host),
        "wake service: by name": resources.wake_service(wake_host),
        "wake service: by IP": resources.wake_service(wake_ip),
        "wake endpoints: by name": resources.wake_endpoints(wake_host),
        "wake endpoints: by IP": resources.wake_endpoints(wake_ip),
    }  # fmt: skip


def _readable(objects: dict) -> dict:
    """Secrets' data decoded, so the record shows what they hold."""
    out = {}
    for name, obj in objects.items():
        if obj and obj.get("kind") == "Secret":
            obj = {**obj, "data": {k: base64.b64decode(v).decode()
                                   for k, v in (obj.get("data") or {}).items()}}  # fmt: skip
        out[name] = obj
    return out


def test_the_kubernetes_objects_match_the_record():
    recorded = yaml.safe_load(yaml.safe_dump(_readable(_objects()), sort_keys=False))
    if UPDATE or not SNAPSHOT.exists():
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(
            "# tests/test_resources_golden.py: regenerate with ORBITAL_UPDATE_SNAPSHOTS=1\n"
            + yaml.dump(recorded, Dumper=_NoAliases, sort_keys=False, width=100)
        )
        if not UPDATE:
            pytest.fail(f"wrote {SNAPSHOT.name}: review it, then rerun")
    expected = yaml.safe_load(SNAPSHOT.read_text())
    for name in expected:
        assert recorded.get(name) == expected[name], f"{name!r} differs from the record"
    assert list(recorded) == list(expected)
