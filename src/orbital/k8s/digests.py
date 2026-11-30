"""Images by digest.

A build, a deployment, a reboot, a wake and a scan all use the image a build
pushed by its digest, not by tag (a tag in a shared registry can change
under them):

- an app's image: its build Job's `buildkit` container writes the digest it
  pushed to its termination message (scripts.BUILD_SH); the reconciler
  records `<repo>@sha256:...` when the build succeeds;
- a base image built by the chart (templates/base-images-job.yaml): its Job
  does the same, labelled `app.orbital.io/base-image=<kind>`, and builds use
  `FROM <repo>@sha256:...`. A base image the chart doesn't build is used as
  configured: pin it there (`...@sha256:...`).

A build's termination message is read as exactly one digest or ignored.
"""

from __future__ import annotations

import logging
import re

from ..config import Settings
from . import client

log = logging.getLogger(__name__)

DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
BASE_IMAGE_LABEL = "app.orbital.io/base-image"
BUILD_CONTAINER = "buildkit"


class BaseImageNotReady(Exception):
    pass


def pinned(ref: str, digest: str) -> str:
    """`registry:port/path/name:tag` (or `...@sha256:...`) -> `registry:port/path/name@digest`."""
    repo = ref.split("@", 1)[0]
    head, _, last = repo.rpartition("/")
    name = last.split(":", 1)[0]  # a tag; the registry's port is in `head`
    return f"{head}/{name}@{digest}" if head else f"{name}@{digest}"


def _reported_digest(pod, container: str) -> str | None:
    for status in (pod.status and pod.status.container_statuses) or []:
        if status.name != container:
            continue
        terminated = status.state and status.state.terminated
        message = ((terminated and terminated.message) or "").strip()
        if DIGEST_RE.fullmatch(message):
            return message
    return None


def _pods(namespace: str, selector: str) -> list:
    return list(client.core().list_namespaced_pod(namespace, label_selector=selector).items)


def build_digest(build_id: str, settings: Settings) -> str | None:
    """The digest the build's Job reported pushing; None for a build whose
    pod is gone or that predates digest reporting."""
    for pod in _pods(settings.builds_namespace, f"app.orbital.io/build-id={build_id}"):
        digest = _reported_digest(pod, BUILD_CONTAINER)
        if digest:
            return digest
    return None


def base_image_kind(python_version: str | None) -> str:
    """The `app.orbital.io/base-image` label of the chart's base-image Job."""
    return "static" if python_version is None else f"python-{python_version}"


def base_image(kind: str, configured: str, settings: Settings) -> str:
    """The base image builds use: pinned to the digest the chart's
    base-image Job reported, or `configured` as is when no such Job exists
    (base images provided by the operator)."""
    pods = _pods(settings.builds_namespace, f"{BASE_IMAGE_LABEL}={kind}")
    if not pods:
        return configured
    done = [p for p in pods if p.status and p.status.phase == "Succeeded"]
    done.sort(key=lambda p: p.metadata.creation_timestamp, reverse=True)
    for pod in done:
        digest = _reported_digest(pod, BUILD_CONTAINER)
        if digest:
            return pinned(configured, digest)
    raise BaseImageNotReady(
        f"the base image {configured} is still being built (job label "
        f"{BASE_IMAGE_LABEL}={kind}); deploy again once it's ready"
    )
