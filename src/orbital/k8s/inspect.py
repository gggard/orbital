"""Read-only helpers: pod logs for apps and builds."""

import logging
from collections.abc import Iterator
from typing import cast

from kubernetes.client import ApiException
from urllib3 import HTTPResponse

from ..config import Settings
from . import client

log = logging.getLogger(__name__)


def _pods_for(namespace: str, selector: str):
    return client.core().list_namespaced_pod(namespace, label_selector=selector).items


def _read_log(pod: str, namespace: str, tail: int | None, container: str | None = None) -> str:
    # _preload_content=False + decode: the client otherwise returns a bytes repr.
    # The stub always types the return as str; with _preload_content=False it's
    # actually the underlying urllib3 HTTPResponse.
    resp = cast(
        HTTPResponse,
        client.core().read_namespaced_pod_log(
            pod,
            namespace,
            container=container or None,
            tail_lines=tail,
            _preload_content=False,
        ),
    )
    try:
        return resp.data.decode(errors="replace")
    finally:
        resp.release_conn()


def app_log_tail(app_id: str, settings: Settings, tail: int = 500) -> str:
    chunks = []
    for pod in _pods_for(settings.apps_namespace, f"app.orbital.io/app-id={app_id}"):
        try:
            chunks.append(_read_log(pod.metadata.name, settings.apps_namespace, tail))
        except ApiException as e:
            chunks.append(f"[no logs from {pod.metadata.name}: {e.reason}]")
    return "\n".join(chunks)


def app_log_stream(app_id: str, settings: Settings, tail: int = 100) -> Iterator[bytes]:
    pods = _pods_for(settings.apps_namespace, f"app.orbital.io/app-id={app_id}")
    if not pods:
        yield b"[no running pods]\n"
        return
    resp = cast(
        HTTPResponse,
        client.core().read_namespaced_pod_log(
            pods[0].metadata.name,
            settings.apps_namespace,
            tail_lines=tail,
            follow=True,
            _preload_content=False,
        ),
    )
    try:
        yield from resp.stream()
    finally:
        resp.release_conn()


def build_log_tail(build_id: str, settings: Settings, tail: int = 200) -> str:
    """Concatenated logs of the fetch (clone), detect and buildkit containers.
    Callers showing them redact the app's git credential (gitcred.redact)."""
    chunks = []
    for pod in _pods_for(settings.builds_namespace, f"app.orbital.io/build-id={build_id}"):
        for container in ("fetch", "detect", "buildkit"):
            try:
                text = _read_log(pod.metadata.name, settings.builds_namespace, tail, container)
                chunks.append(f"--- {container} ---\n{text}")
            except ApiException as e:
                chunks.append(f"--- {container} --- [unavailable: {e.reason}]")
    return "\n".join(chunks)


def scan_log(scan_id: str, settings: Settings) -> str:
    """Full (untruncated) stdout of a scan Job's trivy container - Trivy
    writes its JSON report to stdout, so this is the report itself, not a
    human log to tail.
    """
    pods = _pods_for(settings.scans_namespace, f"app.orbital.io/scan-id={scan_id}")
    if not pods:
        return ""
    try:
        return _read_log(pods[0].metadata.name, settings.scans_namespace, tail=None)
    except ApiException as e:
        return f"[unavailable: {e.reason}]"
