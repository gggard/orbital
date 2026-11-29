"""Kubernetes Pod Security Standards checks, for pod specs as plain dicts.

Implements the "baseline" and "restricted" profiles' pod-level controls as
defined in https://kubernetes.io/docs/concepts/security/pod-security-standards/
(the same rules the PodSecurity admission controller enforces), so manifests
can be checked offline, without a cluster.

`violations(pod, level)` returns one message per broken control, naming the
container, so tests can assert "no violations" or compare against an exact
list of documented exceptions.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

BASELINE = "baseline"
RESTRICTED = "restricted"

# baseline: capabilities that may be added
_BASELINE_CAPS = {
    "AUDIT_WRITE", "CHOWN", "DAC_OVERRIDE", "FOWNER", "FSETID", "KILL", "MKNOD",
    "NET_BIND_SERVICE", "SETFCAP", "SETGID", "SETPCAP", "SETUID", "SYS_CHROOT",
}  # fmt: skip
# baseline: sysctls considered safe
_SAFE_SYSCTLS = {
    "kernel.shm_rmid_forced", "net.ipv4.ip_local_port_range",
    "net.ipv4.ip_unprivileged_port_start", "net.ipv4.tcp_syncookies",
    "net.ipv4.ping_group_range", "net.ipv4.ip_local_reserved_ports",
    "net.ipv4.tcp_keepalive_time", "net.ipv4.tcp_fin_timeout",
    "net.ipv4.tcp_keepalive_intvl", "net.ipv4.tcp_keepalive_probes",
}  # fmt: skip
_APPARMOR_ANNOTATION_PREFIX = "container.apparmor.security.beta.kubernetes.io"
_SELINUX_TYPES = {"", "container_t", "container_init_t", "container_kvm_t", "container_engine_t"}
# restricted: allowed volume types
_RESTRICTED_VOLUMES = {
    "configMap", "csi", "downwardAPI", "emptyDir", "ephemeral",
    "persistentVolumeClaim", "projected", "secret",
}  # fmt: skip
_VOLUME_META_KEYS = {"name"}


def pod_spec_of(manifest: dict[str, Any]) -> dict[str, Any] | None:
    """The pod spec of a Pod, a workload (Deployment, StatefulSet, DaemonSet,
    ReplicaSet, Job) or a CronJob; None for other kinds."""
    kind = manifest.get("kind")
    spec = manifest.get("spec") or {}
    if kind == "Pod":
        return spec
    if kind in ("Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job"):
        return (spec.get("template") or {}).get("spec")
    if kind == "CronJob":
        return ((spec.get("jobTemplate") or {}).get("spec") or {}).get("template", {}).get("spec")
    return None


def pod_annotations_of(manifest: dict[str, Any]) -> dict[str, str]:
    kind = manifest.get("kind")
    if kind == "Pod":
        return (manifest.get("metadata") or {}).get("annotations") or {}
    template = (manifest.get("spec") or {}).get("template") or {}
    if kind == "CronJob":
        template = (((manifest.get("spec") or {}).get("jobTemplate") or {}).get("spec") or {}).get(
            "template"
        ) or {}
    return (template.get("metadata") or {}).get("annotations") or {}


def containers(pod: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    for field in ("initContainers", "containers", "ephemeralContainers"):
        for container in pod.get(field) or []:
            yield f"{field}[{container.get('name')}]", container


def _baseline(pod: dict[str, Any], annotations: dict[str, str]) -> list[str]:
    out = []
    psc = pod.get("securityContext") or {}
    for field in ("hostNetwork", "hostPID", "hostIPC"):
        if pod.get(field):
            out.append(f"pod: {field} must not be true")
    if (psc.get("windowsOptions") or {}).get("hostProcess"):
        out.append("pod: windowsOptions.hostProcess must not be true")
    for vol in pod.get("volumes") or []:
        if "hostPath" in vol:
            out.append(f"volume {vol.get('name')}: hostPath volumes are not allowed")
    if (psc.get("seccompProfile") or {}).get("type") == "Unconfined":
        out.append("pod: seccompProfile must not be Unconfined")
    if (psc.get("appArmorProfile") or {}).get("type") == "Unconfined":
        out.append("pod: appArmorProfile must not be Unconfined")
    out += _selinux("pod", psc.get("seLinuxOptions"))
    for sysctl in psc.get("sysctls") or []:
        if sysctl.get("name") not in _SAFE_SYSCTLS:
            out.append(f"pod: sysctl {sysctl.get('name')} is not in the safe set")
    for key, value in annotations.items():
        # per-container AppArmor annotations: "<prefix>/<container name>"
        prefix, _, container = key.partition("/")
        if prefix != _APPARMOR_ANNOTATION_PREFIX or not container:
            continue
        if value != "runtime/default" and not value.startswith("localhost/"):
            out.append(f"annotation {key}: AppArmor profile {value!r} is not allowed")

    for where, c in containers(pod):
        sc = c.get("securityContext") or {}
        if sc.get("privileged"):
            out.append(f"{where}: privileged must not be true")
        if (sc.get("windowsOptions") or {}).get("hostProcess"):
            out.append(f"{where}: windowsOptions.hostProcess must not be true")
        added = set((sc.get("capabilities") or {}).get("add") or [])
        if added - _BASELINE_CAPS:
            out.append(f"{where}: capabilities {sorted(added - _BASELINE_CAPS)} may not be added")
        for port in c.get("ports") or []:
            if port.get("hostPort"):
                out.append(f"{where}: hostPort must not be set")
        if (sc.get("seccompProfile") or {}).get("type") == "Unconfined":
            out.append(f"{where}: seccompProfile must not be Unconfined")
        if (sc.get("appArmorProfile") or {}).get("type") == "Unconfined":
            out.append(f"{where}: appArmorProfile must not be Unconfined")
        out += _selinux(where, sc.get("seLinuxOptions"))
        if sc.get("procMount") not in (None, "Default"):
            out.append(f"{where}: procMount must be Default")
    return out


def _selinux(where: str, opts: dict[str, Any] | None) -> list[str]:
    if not opts:
        return []
    out = []
    if opts.get("type", "") not in _SELINUX_TYPES:
        out.append(f"{where}: seLinuxOptions.type {opts.get('type')!r} is not allowed")
    for key in ("user", "role"):
        if opts.get(key):
            out.append(f"{where}: seLinuxOptions.{key} must not be set")
    return out


def _restricted(pod: dict[str, Any]) -> list[str]:
    out = []
    psc = pod.get("securityContext") or {}
    for vol in pod.get("volumes") or []:
        kinds = set(vol) - _VOLUME_META_KEYS
        if kinds - _RESTRICTED_VOLUMES:
            out.append(f"volume {vol.get('name')}: type {sorted(kinds)} is not allowed")
    pod_nonroot = psc.get("runAsNonRoot") is True
    pod_seccomp = (psc.get("seccompProfile") or {}).get("type") in ("RuntimeDefault", "Localhost")
    if psc.get("runAsUser") == 0:
        out.append("pod: runAsUser must not be 0")
    for where, c in containers(pod):
        sc = c.get("securityContext") or {}
        if sc.get("allowPrivilegeEscalation") is not False:
            out.append(f"{where}: allowPrivilegeEscalation must be false")
        nonroot = sc.get("runAsNonRoot")
        if nonroot is False or (nonroot is None and not pod_nonroot):
            out.append(f"{where}: runAsNonRoot must be true (pod or container)")
        if sc.get("runAsUser") == 0:
            out.append(f"{where}: runAsUser must not be 0")
        seccomp = (sc.get("seccompProfile") or {}).get("type")
        seccomp_ok = seccomp in ("RuntimeDefault", "Localhost") if seccomp else pod_seccomp
        if not seccomp_ok:
            out.append(f"{where}: seccompProfile must be RuntimeDefault or Localhost")
        caps = sc.get("capabilities") or {}
        if "ALL" not in (caps.get("drop") or []):
            out.append(f"{where}: capabilities must drop ALL")
        if set(caps.get("add") or []) - {"NET_BIND_SERVICE"}:
            out.append(f"{where}: only NET_BIND_SERVICE may be added")
    return out


def violations(manifest: dict[str, Any], level: str) -> list[str]:
    """Broken Pod Security Standards controls of `manifest` at `level`."""
    pod = pod_spec_of(manifest)
    if pod is None:
        return []
    out = _baseline(pod, pod_annotations_of(manifest))
    if level == RESTRICTED:
        out += _restricted(pod)
    return out
