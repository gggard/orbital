"""An in-memory Kubernetes API for reconciler tests.

Stands in for `orbital.k8s.client`'s core()/apps_v1()/batch()/networking():
the reconciler's create/replace/read/patch/delete/list calls act on stored
manifests (the very dicts orbital.k8s.resources/builder/scanner produce), and
reads come back as the real `kubernetes.client` model objects, so attribute
access matches production. Cluster-side outcomes - a Job finishing, a
rollout becoming ready, a crash loop, API errors - are driven explicitly by
the test.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
from types import SimpleNamespace

from kubernetes import client as k8s
from kubernetes.client import ApiException

_MODELS = {
    "deployment": "V1Deployment",
    "job": "V1Job",
    "service": "V1Service",
    "ingress": "V1Ingress",
    "secret": "V1Secret",
    "config_map": "V1ConfigMap",
    "endpoints": "V1Endpoints",
    "pod": "V1Pod",
    "persistent_volume_claim": "V1PersistentVolumeClaim",
}
_METHOD = re.compile(r"^(create|replace|read|patch|delete|list)_namespaced_(\w+)$")
APP_ID_LABEL = "app.orbital.io/app-id"
# a build's fetch container's report (scripts.FETCH_SH): author, then subject
DEFAULT_FETCH_REPORT = "Ada Lovelace\nAdd the forecast page\n"


def _merge(into: dict, patch: dict) -> None:
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(into.get(key), dict):
            _merge(into[key], value)
        else:
            into[key] = copy.deepcopy(value)


def _matches(labels: dict, selector: str | None) -> bool:
    for term in filter(None, (selector or "").split(",")):
        key, _, value = term.partition("=")
        if key not in labels or (value and labels[key] != value):
            return False
    return True


class FakeCluster:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str, str], dict] = {}
        self.fail_next = 0  # N API calls fail with HTTP 500...
        self.fail_after = 0  # ...once this many more have succeeded
        self.crashing: set[str] = set()  # app ids whose pods crash-loop
        # app ids whose image can't be pulled (gone from the registry)
        self.pull_failing: set[str] = set()
        # the StorageClass doesn't allow volume expansion: growing a claim fails
        self.fixed_size_volumes = False
        # what a build's fetch container reports (scripts.FETCH_SH): the
        # commit's author and subject; None for a fetch that never finished
        self.fetch_report: str | None = DEFAULT_FETCH_REPORT
        self._api = k8s.ApiClient()
        # the reconciler and a test's "cluster" thread may use it at once
        self._lock = threading.RLock()

    # -- what orbital.k8s.client returns ---------------------------------------------

    def core(self) -> FakeCluster:
        return self

    apps_v1 = batch = networking = core

    def __getattr__(self, name: str):
        m = _METHOD.match(name)
        if not m or m.group(2) not in _MODELS:
            raise AttributeError(name)
        op, kind = m.groups()
        return lambda *args, **kwargs: self._call(op, kind, *args, **kwargs)

    def read_namespaced_pod_log(self, *args, **kwargs) -> str:
        self._maybe_fail()
        return ""

    # -- API semantics ---------------------------------------------------------------

    def _maybe_fail(self) -> None:
        if self.fail_after > 0:
            self.fail_after -= 1
            return
        if self.fail_next > 0:
            self.fail_next -= 1
            raise ApiException(status=500, reason="injected API error")

    def _call(self, op: str, kind: str, *args, **kwargs):
        with self._lock:
            return self._call_locked(op, kind, *args, **kwargs)

    def _call_locked(self, op: str, kind: str, *args, **kwargs):
        self._maybe_fail()
        if op == "list":
            (namespace,) = args
            return self._list(kind, namespace, kwargs.get("label_selector"))
        if op == "create":
            namespace, body = args
            key = (kind, namespace, body["metadata"]["name"])
            if key in self.objects:
                raise ApiException(status=409, reason="AlreadyExists")
            self.objects[key] = self._fresh(kind, body)
            return self._model(kind, self.objects[key])
        name, namespace, *rest = args
        key = (kind, namespace, name)
        if key not in self.objects:
            raise ApiException(status=404, reason="NotFound")
        if op == "read":
            return self._model(kind, self.objects[key])
        if op == "delete":
            del self.objects[key]
            return None
        if op == "replace":
            self.objects[key] = self._fresh(kind, rest[0])
        elif op == "patch" and kind == "persistent_volume_claim" and self.fixed_size_volumes:
            error = ApiException(status=403, reason="Forbidden")
            error.body = json.dumps({"kind": "Status", "message": "only dynamically provisioned "
                                     "pvc can be resized and the storageclass that provisions "
                                     "the pvc must support resize"})  # fmt: skip
            raise error
        elif op == "patch":
            _merge(self.objects[key], rest[0])
            if kind == "deployment":
                self.objects[key]["status"] = {}  # a patched Deployment rolls out again
        return self._model(kind, self.objects[key])

    def _fresh(self, kind: str, body: dict) -> dict:
        obj = copy.deepcopy(body)
        obj["status"] = {}  # nothing is ready / finished until the test says so
        return obj

    def _list(self, kind: str, namespace: str, selector: str | None):
        if kind == "pod":
            return SimpleNamespace(items=self._pods(namespace, selector))
        items = [
            self._model(kind, obj)
            for (k, ns, _), obj in self.objects.items()
            if k == kind
            and ns == namespace
            and _matches((obj.get("metadata") or {}).get("labels") or {}, selector)
        ]
        return SimpleNamespace(items=items)

    def _pods(self, namespace: str, selector: str | None) -> list:
        key, _, value = (selector or "").partition("=")
        if key == "app.orbital.io/build-id":
            return self._build_pods(namespace, value)
        app_id = value
        if app_id in self.crashing:
            waiting = {"reason": "CrashLoopBackOff", "message": "exit 1"}
        elif app_id in self.pull_failing:
            waiting = {"reason": "ImagePullBackOff", "message": "manifest unknown"}
        else:
            return []
        pod = {
            "metadata": {"name": f"app-{app_id}-pod", "labels": {APP_ID_LABEL: app_id}},
            "status": {"containerStatuses": [{
                "name": "app", "ready": False, "restartCount": 3, "image": "img", "imageID": "",
                "state": {"waiting": waiting},
            }]},
        }  # fmt: skip
        return [self._model("pod", pod)]

    def _build_pods(self, namespace: str, build_id: str) -> list:
        """A finished build Job's pod: its fetch container reports the
        commit's author and subject (scripts.FETCH_SH), and one that
        succeeded reports the digest it pushed in its termination message,
        as scripts.BUILD_SH does."""
        job = self.objects.get(("job", namespace, f"build-{build_id}"))
        if job is None:
            return []
        succeeded = bool(job["status"].get("succeeded"))
        if not succeeded and not job["status"].get("failed"):
            return []
        init = []
        if self.fetch_report is not None:
            init = [{
                "name": "fetch", "ready": False, "restartCount": 0, "image": "git", "imageID": "",
                "state": {"terminated": {"exitCode": 0, "message": self.fetch_report}},
            }]  # fmt: skip
        containers = []
        if succeeded:
            containers = [{
                "name": "buildkit", "ready": False, "restartCount": 0, "image": "bk", "imageID": "",
                "state": {"terminated": {"exitCode": 0, "message": self.digest_of(build_id)}},
            }]  # fmt: skip
        pod = {
            "metadata": {"name": f"build-{build_id}-pod",
                         "labels": {"app.orbital.io/build-id": build_id}},
            "status": {"phase": "Succeeded" if succeeded else "Failed",
                       "initContainerStatuses": init, "containerStatuses": containers},
        }  # fmt: skip
        return [self._model("pod", pod)]

    @staticmethod
    def digest_of(build_id: str) -> str:
        return "sha256:" + hashlib.sha256(build_id.encode()).hexdigest()

    def _model(self, kind: str, obj: dict):
        return self._api.deserialize(
            json.dumps(obj, default=str), _MODELS[kind], "application/json"
        )

    # -- cluster-side outcomes, driven by the test -----------------------------------

    def jobs(self, namespace: str) -> list[tuple[str, dict]]:
        with self._lock:
            return [(n, o) for (k, ns, n), o in self.objects.items()
                    if k == "job" and ns == namespace]  # fmt: skip

    def finish_job(self, namespace: str, name: str, *, ok: bool) -> None:
        with self._lock:
            self._finish_job(namespace, name, ok=ok)

    def _finish_job(self, namespace: str, name: str, *, ok: bool) -> None:
        condition = {"type": "Complete" if ok else "Failed", "status": "True"}
        if not ok:
            condition["message"] = "BackoffLimitExceeded"
        self.objects[("job", namespace, name)]["status"] = {
            "succeeded" if ok else "failed": 1,
            "conditions": [condition],
        }

    def finish_rollouts(self) -> None:
        """Every Deployment scaled up becomes ready (unless its pods crash)."""
        with self._lock:
            self._finish_rollouts()

    def _finish_rollouts(self) -> None:
        for (kind, _, _), obj in self.objects.items():
            app_id = obj["metadata"].get("labels", {}).get(APP_ID_LABEL)
            if kind == "deployment" and app_id not in self.crashing | self.pull_failing:
                ready = 1 if obj["spec"].get("replicas", 1) >= 1 else 0
                obj["status"] = {"readyReplicas": ready, "updatedReplicas": ready}

    def objects_of(self, app_id: str) -> list[tuple[str, str, str]]:
        with self._lock:
            return self._objects_of(app_id)

    def _objects_of(self, app_id: str) -> list[tuple[str, str, str]]:
        return [
            key
            for key, obj in self.objects.items()
            if (obj.get("metadata") or {}).get("labels", {}).get(APP_ID_LABEL) == app_id
        ]
