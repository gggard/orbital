"""Per-app runtime manifests: Deployment, Service, Ingress, Secret and, for
apps with persistent storage, a PersistentVolumeClaim (SPEC §5.3)."""

import base64
import ipaddress
import json
from typing import Any

from .. import crypto, registry_auth, tls
from ..config import Settings
from ..models import App, AppState, AppType

MANAGED_BY = {"app.orbital.io/managed-by": "control-plane"}
APP_ID_LABEL = "app.orbital.io/app-id"

# Mount path inside the app's own dedicated emptyDir volume (readOnlyRootFilesystem
# needs a writable /tmp), not the host's - isolated per-pod, so the shared-directory
# risk S5443 warns about doesn't apply here.
_APP_TMP_DIR = "/tmp"  # NOSONAR

# Persistent storage (issue #360): the app's volume, mounted here and named
# to the app by ORBITAL_DATA_DIR
DATA_DIR = "/data"
DATA_DIR_ENV = "ORBITAL_DATA_DIR"
DATA_VOLUME = "data"
TRUSTED_CA_VOLUME = "trusted-ca"

# Python web apps (issue #361): their secrets, as TOML, at a fixed path named
# by ORBITAL_SECRETS_FILE; their path-routing prefix in ORBITAL_BASE_PATH
SECRETS_FILE = "/etc/orbital/secrets.toml"
SECRETS_FILE_ENV = "ORBITAL_SECRETS_FILE"
BASE_PATH_ENV = "ORBITAL_BASE_PATH"

# in-namespace Service that lets the apps-namespace Ingress objects reach the
# control plane (a different namespace) as the wake proxy and activity-beacon
# backend (SPEC §5.6). Also the name of its companion Endpoints object, when
# one is needed - see wake_service()/wake_endpoints().
WAKE_SERVICE_NAME = "sh-wake-proxy"

# The Ingress annotations that send requests to the control plane: the
# private-app authorization check, and the public-app activity mirror. The
# reconciler rewrites an Ingress when either differs (k8s/reconciler.py).
AUTH_URL = "nginx.ingress.kubernetes.io/auth-url"
MIRROR_TARGET = "nginx.ingress.kubernetes.io/mirror-target"


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def app_labels(app: App) -> dict:
    return {**MANAGED_BY, APP_ID_LABEL: app.id}


def name_for(app: App) -> str:
    return f"app-{app.id}"


def secret_name(app: App) -> str:
    return f"app-{app.id}-secrets"


def secret(app: App, settings: Settings) -> dict:
    plaintext = crypto.decrypt(app.secrets_toml, settings) if app.secrets_toml else ""
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {
            "name": secret_name(app),
            "namespace": settings.apps_namespace,
            "labels": app_labels(app),
        },
        "stringData": {"secrets.toml": plaintext},
    }


# Graceful restarts (reboot, secrets change, redeploy): when a pod is replaced,
# Kubernetes signals the container at the same time as it removes the pod
# from the Service endpoints, and ingress-nginx takes a moment to drop it from
# its upstreams - requests routed to it meanwhile got 502s. The preStop sleep
# keeps the old pod serving through that window; the rollout never removes the
# old pod before the new one is ready (maxUnavailable 0) - except for an app
# with persistent storage, see deployment(). `sleep` is an exec
# hook rather than the native preStop sleep action, which needs Kubernetes
# 1.30 (docs/INSTALL.md supports 1.27+); both base images ship it.
PRE_STOP_SLEEP_SECONDS = 5
TERMINATION_GRACE_SECONDS = 30 + PRE_STOP_SLEEP_SECONDS


def persistent_volume_claim(app: App, settings: Settings) -> dict:
    """The app's volume (issue #360): ReadWriteOnce is enough, an app runs
    one pod (and moves with Recreate, see deployment()). Same name and labels
    as its other objects, so deleting the app and the orphan sweep find it."""
    spec: dict[str, Any] = {
        "accessModes": ["ReadWriteOnce"],
        "resources": {"requests": {"storage": app.storage_size}},
    }
    if settings.app_storage_class:
        spec["storageClassName"] = settings.app_storage_class
    return {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {
            "name": name_for(app),
            "namespace": settings.apps_namespace,
            "labels": app_labels(app),
        },
        "spec": spec,
    }


def trusted_ca_configmap(settings: Settings, namespace: str, extra_pem: str) -> dict:
    """The trust bundle (orbital.tls) of the scan and app pods in
    `namespace`: the public roots, then `extra_pem`."""
    return {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {
            "name": tls.CONFIGMAP,
            "namespace": namespace,
            "labels": MANAGED_BY,
        },
        "data": {tls.CONFIGMAP_KEY: tls.bundle(extra_pem)},
    }


def registry_pull_secret(settings: Settings) -> dict:
    """The nodes' image pull secret for app images (apps namespace): the
    pull-only registry credential (orbital.registry_auth), for the registry
    as the nodes reach it (registry_pull_prefix)."""
    user, password = registry_auth.puller_credential(settings.registry_auth_key)
    # (the part before the first '/': any split limit gives it)
    host = settings.registry_pull_prefix.split("/", 1)[0]  # pragma: no mutate
    config = {"auths": {host: {"auth": registry_auth.basic_auth(user, password)}}}
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "type": "kubernetes.io/dockerconfigjson",
        "metadata": {
            "name": settings.registry_pull_secret,
            "namespace": settings.apps_namespace,
            "labels": MANAGED_BY,
        },
        "data": {
            ".dockerconfigjson": base64.b64encode(json.dumps(config).encode()).decode(),
        },
    }


def deployment(app: App, image: str, settings: Settings, restarted_at: str) -> dict:
    base_path = settings.base_url_path(app.slug)
    env = [{"name": "HOME", "value": "/home/appuser"}]
    if app.app_type == AppType.streamlit:
        health_path = f"{base_path}/_stcore/health"
        if base_path:
            # path routing: Streamlit serves under the prefix (env var, no rebuild;
            # CLI flags in the image CMD don't set baseUrlPath so env wins)
            env.append({"name": "STREAMLIT_SERVER_BASE_URL_PATH", "value": base_path})
    elif app.app_type == AppType.python:
        # a Python web app (issue #361) listens on $PORT; under path routing
        # it learns its prefix from ORBITAL_BASE_PATH and SCRIPT_NAME (WSGI
        # servers such as gunicorn honour the latter) - best-effort, like
        # static SPAs: an app that can't serve under a prefix breaks there
        health_path = f"{base_path}{app.health_path or '/'}"
        env.append({"name": "PORT", "value": str(settings.app_port)})
        if base_path:
            env.append({"name": BASE_PATH_ENV, "value": base_path})
            env.append({"name": "SCRIPT_NAME", "value": base_path})
        if app.secrets_toml:
            env.append({"name": SECRETS_FILE_ENV, "value": SECRETS_FILE})
    else:
        # static apps have no generic base-path mechanism (best-effort under
        # path routing - see docs/ADMIN.md); nginx just serves at "/"
        # (with no base path both give "/": the condition is for readers)
        health_path = f"{base_path}/" if base_path else "/"  # pragma: no mutate
    volume_mounts: list[dict[str, Any]] = [
        {"name": "tmp", "mountPath": _APP_TMP_DIR},
        {"name": "home", "mountPath": "/home/appuser"},
    ]
    volumes = [
        {"name": "tmp", "emptyDir": {"sizeLimit": "1Gi"}},
        {"name": "home", "emptyDir": {"sizeLimit": "1Gi"}},
    ]
    if app.app_type != AppType.static and app.secrets_toml:
        # Streamlit reads st.secrets from .streamlit/secrets.toml; a python
        # app gets the same TOML at a fixed path, named by ORBITAL_SECRETS_FILE
        volume_mounts.append(
            {
                "name": "secrets",
                "mountPath": (
                    "/app/.streamlit/secrets.toml"
                    if app.app_type == AppType.streamlit
                    else SECRETS_FILE
                ),
                "subPath": "secrets.toml",
                "readOnly": True,
            }
        )
        volumes.append({"name": "secrets", "secret": {"secretName": secret_name(app)}})
    pod_security: dict[str, Any] = {
        "runAsNonRoot": True,
        "runAsUser": 1000,
        "runAsGroup": 1000,
        "fsGroup": 1000,
        "seccompProfile": {"type": "RuntimeDefault"},
    }
    # the new pod starts before the old one stops (see PRE_STOP_SLEEP_SECONDS)
    strategy: dict[str, Any] = {
        "type": "RollingUpdate",
        "rollingUpdate": {"maxUnavailable": 0, "maxSurge": 1},
    }
    if settings.trusted_ca and settings.trusted_ca_apps and app.app_type != AppType.static:
        # trusted CA certificates (issue #386), when the admin extends them to
        # apps: the trust bundle, for apps that call internal HTTPS services.
        # Read when the app starts: a new CA reaches it at its next deploy.
        volume_mounts.append(
            {"name": TRUSTED_CA_VOLUME, "mountPath": tls.MOUNT_DIR, "readOnly": True}
        )
        volumes.append({"name": TRUSTED_CA_VOLUME, "configMap": {"name": tls.CONFIGMAP}})
        env += [
            {"name": "SSL_CERT_FILE", "value": tls.MOUNT_PATH},
            {"name": "REQUESTS_CA_BUNDLE", "value": tls.MOUNT_PATH},
        ]
    if app.storage_size:
        # persistent storage (issue #360)
        volume_mounts.append({"name": DATA_VOLUME, "mountPath": DATA_DIR})
        volumes.append({"name": DATA_VOLUME, "persistentVolumeClaim": {"claimName": name_for(app)}})
        env.append({"name": DATA_DIR_ENV, "value": DATA_DIR})
        # the volume (fsGroup) is made the app's once, not again on every
        # start, which would walk every file
        pod_security["fsGroupChangePolicy"] = "OnRootMismatch"
        # a ReadWriteOnce volume attaches to one node: a new pod scheduled on
        # another one would wait for it while the old one holds it, and the
        # rollout would never end. The old pod stops first: a few seconds
        # without the app on every restart.
        strategy = {"type": "Recreate"}

    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {
            "name": name_for(app),
            "namespace": settings.apps_namespace,
            "labels": app_labels(app),
        },
        "spec": {
            "replicas": 1,
            "selector": {"matchLabels": {APP_ID_LABEL: app.id}},
            "strategy": strategy,
            "template": {
                "metadata": {
                    "labels": app_labels(app),
                    "annotations": {"app.orbital.io/restarted-at": restarted_at},
                },
                "spec": {
                    "automountServiceAccountToken": False,
                    # the pull-only registry credential (orbital.registry_auth)
                    **(
                        {"imagePullSecrets": [{"name": settings.registry_pull_secret}]}
                        if settings.registry_auth_key
                        else {}
                    ),
                    "terminationGracePeriodSeconds": TERMINATION_GRACE_SECONDS,
                    "securityContext": pod_security,
                    "containers": [
                        {
                            "name": "app",
                            "image": image,
                            "imagePullPolicy": "IfNotPresent",
                            "ports": [{"containerPort": settings.app_port}],
                            "env": env,
                            "securityContext": {
                                "allowPrivilegeEscalation": False,
                                "readOnlyRootFilesystem": True,
                                "capabilities": {"drop": ["ALL"]},
                            },
                            "lifecycle": {
                                "preStop": {
                                    "exec": {"command": ["sleep", str(PRE_STOP_SLEEP_SECONDS)]}
                                }
                            },
                            "readinessProbe": {
                                "httpGet": {
                                    "path": health_path,
                                    "port": settings.app_port,
                                },
                                "initialDelaySeconds": 3,
                                "periodSeconds": 5,
                            },
                            "livenessProbe": {
                                "httpGet": {
                                    "path": health_path,
                                    "port": settings.app_port,
                                },
                                "initialDelaySeconds": 20,
                                "periodSeconds": 15,
                            },
                            "resources": {
                                "requests": {
                                    "cpu": settings.app_cpu_request,
                                    "memory": settings.app_mem_request,
                                },
                                "limits": {
                                    "cpu": settings.app_cpu_limit,
                                    "memory": settings.app_mem_limit,
                                },
                            },
                            "volumeMounts": volume_mounts,
                        }
                    ],
                    "volumes": volumes,
                },
            },
        },
    }


def service(app: App, settings: Settings) -> dict:
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {
            "name": name_for(app),
            "namespace": settings.apps_namespace,
            "labels": app_labels(app),
        },
        "spec": {
            "selector": {APP_ID_LABEL: app.id},
            "ports": [{"port": 80, "targetPort": settings.app_port}],
        },
    }


def wake_service(settings: Settings) -> dict:
    """Service in the apps namespace pointing at the control plane.

    ExternalName is the right shape when control_plane_service_host is a real
    DNS hostname (the production Helm-chart topology, e.g.
    orbital-control-plane.orbital-platform.svc.cluster.local) - cluster DNS
    resolves it like any other CNAME. Local dev (see docs/DEVELOPMENT.md)
    instead points this at the minikube docker-bridge gateway's bare IP,
    because the control plane runs on the host, not in-cluster. ingress-nginx
    resolves ExternalName targets through its own Lua DNS resolver regardless
    of whether the target already looks like an IP, and cluster DNS has no A
    record for a dotted-quad "hostname" - so with ExternalName the lookup
    NXDOMAINs and every hibernating app's wake path 503s. A selectorless
    Service with a matching Endpoints object (wake_endpoints()) routes to the
    same IP without going through DNS at all, sidestepping that failure mode.
    """
    port = {
        "port": settings.control_plane_service_port,
        "targetPort": settings.control_plane_service_port,
    }
    if _is_ip_literal(settings.control_plane_service_host):
        spec: dict[str, Any] = {"ports": [port]}
    else:
        spec = {
            "type": "ExternalName",
            "externalName": settings.control_plane_service_host,
            "ports": [port],
        }
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {
            "name": WAKE_SERVICE_NAME,
            "namespace": settings.apps_namespace,
            "labels": MANAGED_BY,
        },
        "spec": spec,
    }


def wake_endpoints(settings: Settings) -> dict | None:
    """Endpoints backing wake_service() when its target is a literal IP.

    None when control_plane_service_host is a DNS hostname instead: that path
    uses a plain ExternalName Service, which needs no Endpoints object.
    """
    if not _is_ip_literal(settings.control_plane_service_host):
        return None
    return {
        "apiVersion": "v1",
        "kind": "Endpoints",
        "metadata": {
            "name": WAKE_SERVICE_NAME,
            "namespace": settings.apps_namespace,
            "labels": MANAGED_BY,
        },
        "subsets": [
            {
                "addresses": [{"ip": settings.control_plane_service_host}],
                "ports": [{"port": settings.control_plane_service_port}],
            }
        ],
    }


def _hibernation_active(app: App, settings: Settings) -> bool:
    return bool(
        settings.hibernation_enabled
        and settings.control_plane_service_host
        and app.hibernate_enabled
    )


def ingress(app: App, settings: Settings) -> dict:
    if settings.routing_mode == "path":
        host = settings.apps_domain
        path = settings.base_url_path(app.slug)
    else:
        host = f"{app.slug}.{settings.apps_domain}"
        path = "/"
    annotations = {"nginx.ingress.kubernetes.io/proxy-body-size": "200m"}
    if app.app_type != AppType.static:
        # Streamlit, and most Python web frameworks (Gradio, Shiny, Panel,
        # NiceGUI...), need long-lived websockets; static apps get ingress
        # defaults, which is more correct (no reason to hang for an hour).
        annotations["nginx.ingress.kubernetes.io/proxy-read-timeout"] = "3600"
        annotations["nginx.ingress.kubernetes.io/proxy-send-timeout"] = "3600"
    if not app.public and settings.auth_enabled:
        # nginx auth_request -> control plane authz (session + group check),
        # 401 -> redirect the browser to oauth2-proxy sign-in (SPEC §5.5).
        # This request also records activity (SPEC §4.8).
        port = settings.url_port_suffix()
        base = settings.authz_base_url or settings.internal_base_url()
        annotations[AUTH_URL] = f"{base}/authz/{app.id}"
        annotations["nginx.ingress.kubernetes.io/auth-signin"] = (
            f"{settings.auth_signin_url()}?rd=http://$host{port}$escaped_request_uri"
        )
    elif app.public and _hibernation_active(app, settings) and app.state != AppState.sleeping:
        # public apps have no auth_request in front of them; the ingress
        # mirrors each request to a beacon (always 200) purely to record
        # activity, so the reconciler knows the app is still being used
        # (SPEC §4.8/§5.6). A mirror, not an auth_request: nginx ignores the
        # mirror's response and its failures, so the app keeps serving while
        # the control plane is down (restarting for an upgrade, say), where
        # a failed auth_request would answer 500 instead. The mirrored
        # request carries no X-Forwarded-For of the ingress's, so the
        # client's address goes in the query string (views, FR-7.2).
        # Same base-URL override as the private-app authz annotation above -
        # both are requests from the ingress controller, so they need the
        # same "reachable from inside the cluster" address.
        base = settings.authz_base_url or settings.internal_base_url()
        annotations[MIRROR_TARGET] = f"{base}/activity/{app.id}?ip=$remote_addr"
        # the beacon never reads a body: uploads aren't copied to the control plane
        annotations["nginx.ingress.kubernetes.io/mirror-request-body"] = "off"

    if app.state == AppState.sleeping and _hibernation_active(app, settings):
        # scaled to zero: route to the control plane, which serves the
        # waking-up interstitial and requests a wake-up (SPEC §5.6)
        backend_name = WAKE_SERVICE_NAME
        backend_port = settings.control_plane_service_port
    else:
        backend_name = name_for(app)
        backend_port = 80

    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "Ingress",
        "metadata": {
            "name": name_for(app),
            "namespace": settings.apps_namespace,
            "labels": app_labels(app),
            "annotations": annotations,
        },
        "spec": {
            "ingressClassName": settings.ingress_class,
            "rules": [
                {
                    "host": host,
                    "http": {
                        "paths": [
                            {
                                "path": path,
                                "pathType": "Prefix",
                                "backend": {
                                    "service": {
                                        "name": backend_name,
                                        "port": {"number": backend_port},
                                    }
                                },
                            }
                        ]
                    },
                }
            ],
        },
    }
