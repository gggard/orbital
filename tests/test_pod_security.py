"""Self-tests for the Pod Security Standards checker (tests/pod_security.py):
a compliant pod passes, and each control fires on its own violation."""

import copy

import pytest
from pod_security import BASELINE, RESTRICTED, violations

GOOD = {
    "kind": "Deployment",
    "spec": {
        "template": {
            "metadata": {},
            "spec": {
                "securityContext": {
                    "runAsNonRoot": True,
                    "seccompProfile": {"type": "RuntimeDefault"},
                },
                "containers": [
                    {
                        "name": "app",
                        "securityContext": {
                            "allowPrivilegeEscalation": False,
                            "capabilities": {"drop": ["ALL"]},
                        },
                    }
                ],
                "volumes": [{"name": "tmp", "emptyDir": {}}],
            },
        }
    },
}


def _mutate(path: str, value):
    m = copy.deepcopy(GOOD)
    node = m["spec"]["template"]
    keys = path.split(".")
    for key in keys[:-1]:
        node = node[int(key)] if key.isdigit() else node.setdefault(key, {})
    node[keys[-1]] = value
    return m


def test_compliant_pod_passes_both_levels():
    assert violations(GOOD, BASELINE) == []
    assert violations(GOOD, RESTRICTED) == []


def test_non_pod_kinds_are_ignored():
    assert violations({"kind": "Service", "spec": {}}, RESTRICTED) == []


@pytest.mark.parametrize(
    ("path", "value", "fragment"),
    [
        ("spec.hostNetwork", True, "hostNetwork"),
        ("spec.hostPID", True, "hostPID"),
        ("spec.hostIPC", True, "hostIPC"),
        ("spec.containers.0.securityContext.privileged", True, "privileged"),
        ("spec.containers.0.securityContext.capabilities.add", ["SYS_ADMIN"], "may not be added"),
        ("spec.containers.0.ports", [{"containerPort": 80, "hostPort": 80}], "hostPort"),
        ("spec.securityContext.seccompProfile", {"type": "Unconfined"}, "Unconfined"),
        ("spec.containers.0.securityContext.procMount", "Unmasked", "procMount"),
        ("spec.securityContext.sysctls", [{"name": "kernel.msgmax", "value": "1"}], "sysctl"),
        ("spec.securityContext.seLinuxOptions", {"type": "spc_t"}, "seLinuxOptions"),
        ("spec.volumes", [{"name": "h", "hostPath": {"path": "/"}}], "hostPath"),
        (
            "metadata.annotations",
            {"container.apparmor.security.beta.kubernetes.io/app": "unconfined"},
            "AppArmor",
        ),
    ],
)
def test_baseline_controls(path, value, fragment):
    found = violations(_mutate(path, value), BASELINE)
    assert any(fragment in v for v in found), found


@pytest.mark.parametrize(
    ("path", "value", "fragment"),
    [
        (
            "spec.containers.0.securityContext.allowPrivilegeEscalation",
            True,
            "allowPrivilegeEscalation",
        ),
        ("spec.securityContext.runAsNonRoot", False, "runAsNonRoot"),
        ("spec.containers.0.securityContext.runAsNonRoot", False, "runAsNonRoot"),
        ("spec.containers.0.securityContext.runAsUser", 0, "runAsUser"),
        ("spec.securityContext.seccompProfile", None, "seccompProfile"),
        ("spec.containers.0.securityContext.capabilities", {"drop": ["NET_RAW"]}, "drop ALL"),
        (
            "spec.containers.0.securityContext.capabilities",
            {"drop": ["ALL"], "add": ["CHOWN"]},
            "NET_BIND_SERVICE",
        ),
        ("spec.volumes", [{"name": "n", "nfs": {"server": "x", "path": "/"}}], "not allowed"),
    ],
)
def test_restricted_controls(path, value, fragment):
    mutated = _mutate(path, value)
    assert not any(fragment in v for v in violations(mutated, BASELINE))  # restricted-only
    found = violations(mutated, RESTRICTED)
    assert any(fragment in v for v in found), found


def test_container_level_settings_can_satisfy_restricted():
    m = copy.deepcopy(GOOD)
    pod = m["spec"]["template"]["spec"]
    pod["securityContext"] = {}
    pod["containers"][0]["securityContext"] |= {
        "runAsNonRoot": True,
        "seccompProfile": {"type": "RuntimeDefault"},
    }
    assert violations(m, RESTRICTED) == []


def test_init_containers_are_checked():
    m = copy.deepcopy(GOOD)
    m["spec"]["template"]["spec"]["initContainers"] = [{"name": "init", "securityContext": {}}]
    found = violations(m, RESTRICTED)
    assert any("initContainers[init]" in v for v in found), found


def test_cronjob_and_job_pods_are_found():
    job = {"kind": "Job", "spec": {"template": GOOD["spec"]["template"]}}
    cron = {
        "kind": "CronJob",
        "spec": {"jobTemplate": {"spec": {"template": GOOD["spec"]["template"]}}},
    }
    bad = _mutate("spec.hostNetwork", True)["spec"]["template"]
    assert violations(job, RESTRICTED) == [] and violations(cron, RESTRICTED) == []
    assert violations({"kind": "Job", "spec": {"template": bad}}, BASELINE)


def test_apparmor_annotation_prefix_matches_exactly():
    """Only "<prefix>/<container>" keys are AppArmor annotations; a key that
    merely contains the prefix string is not."""
    lookalike = _mutate(
        "metadata.annotations",
        {"example.com/container.apparmor.security.beta.kubernetes.io/app": "unconfined"},
    )
    assert violations(lookalike, BASELINE) == []
    allowed = _mutate(
        "metadata.annotations",
        {"container.apparmor.security.beta.kubernetes.io/app": "localhost/custom"},
    )
    assert violations(allowed, BASELINE) == []
