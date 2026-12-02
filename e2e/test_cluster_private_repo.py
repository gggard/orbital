"""Cluster tier: deploying from a private repository (issue #356).

A git server inside the cluster (SSH, deploy keys only, generated in its
pod) serves a static site that nothing can read without the key. Through
the real CLI:

- without a credential the build can't even resolve the commit (exit 8);
- a credential for another key is refused when it's attached (the access
  test, exit 6), not at the next build;
- with the right one the app builds and serves the private page; the build
  log says the key was used and shows none of it;
- the build's credential Secret was mounted into the clone step only, and
  is gone once the build ended;
- a credential in use can't be deleted (exit 5); an app's own credential
  goes with its app.

Needs `kubectl` (ORBITAL_E2E_FAULTS=1, like test_cluster_failures.py), and a
cluster that lets the control plane and build pods reach the git server's
Service (CI's minikube doesn't enforce NetworkPolicy; see docs/ADMIN.md,
"Private repositories", for an internal git host on a cluster that does).
HTTPS tokens take the same path with GIT_ASKPASS instead of ssh; the real
git and the build's fetch script are tested with one in tests/test_gitcred.py.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from conftest import Orbital
from test_cli_cluster import DEPLOY_TIMEOUT, URL, eventually, fetch

pytestmark = pytest.mark.skipif(
    not URL or os.environ.get("ORBITAL_E2E_FAULTS") != "1",
    reason="needs a cluster and kubectl (ORBITAL_E2E_URL, ORBITAL_E2E_FAULTS=1)",
)

NAMESPACE = "orbital-e2e-git"
HOST = f"git-server.{NAMESPACE}.svc.cluster.local"
REPO = f"git@{HOST}:site.git"
MARKER = "orbital-e2e-private-ok"
BUILDS_NS = os.environ.get("ORBITAL_E2E_BUILDS_NAMESPACE", "streamlit-builds")

# the server: sshd for user git (git-shell, keys only), one bare repository
# with a static site, and two key pairs - one authorized, one not
SERVER_SCRIPT = f"""
set -e
apk add --no-cache git openssh >/dev/null
ssh-keygen -A
adduser -D -s /usr/bin/git-shell git
echo 'git:*' | chpasswd -e
mkdir -p /keys /home/git/.ssh
ssh-keygen -q -t ed25519 -N '' -C deploy -f /keys/deploy
ssh-keygen -q -t ed25519 -N '' -C other -f /keys/other
cp /keys/deploy.pub /home/git/.ssh/authorized_keys
git init -q -b main /tmp/site
echo '<html><body>{MARKER}</body></html>' > /tmp/site/index.html
git -C /tmp/site -c user.name=e2e -c user.email=e2e@example.com add .
git -C /tmp/site -c user.name=e2e -c user.email=e2e@example.com commit -qm site
git clone -q --bare /tmp/site /home/git/site.git
chown -R git:git /home/git
chmod 700 /home/git/.ssh && chmod 600 /home/git/.ssh/authorized_keys
exec /usr/sbin/sshd -D -e
"""

MANIFEST = {
    "apiVersion": "v1",
    "kind": "List",
    "items": [
        {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {"name": "git-server", "namespace": NAMESPACE,
                         "labels": {"app": "git-server"}},
            "spec": {
                "containers": [{
                    "name": "sshd",
                    "image": "alpine:3.20",
                    "command": ["sh", "-c", SERVER_SCRIPT],
                    "ports": [{"containerPort": 22}],
                    "readinessProbe": {"tcpSocket": {"port": 22}, "periodSeconds": 2},
                }],
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": {"name": "git-server", "namespace": NAMESPACE},
            "spec": {"selector": {"app": "git-server"}, "ports": [{"port": 22}]},
        },
    ],
}  # fmt: skip


def kubectl(*args: str, input: str | None = None, check: bool = True) -> str:
    return subprocess.run(
        ["kubectl", *args], input=input, capture_output=True, text=True, check=check
    ).stdout


@dataclass
class GitServer:
    deploy_key: str
    other_key: str
    known_hosts: str


@pytest.fixture(scope="module")
def git_server() -> Iterator[GitServer]:
    kubectl("create", "namespace", NAMESPACE, check=False)
    try:
        kubectl("apply", "-f", "-", input=json.dumps(MANIFEST))
        kubectl("-n", NAMESPACE, "wait", "--for=condition=Ready", "pod/git-server",
                "--timeout=5m")  # fmt: skip

        def read(path: str) -> str:
            return kubectl("-n", NAMESPACE, "exec", "git-server", "--", "cat", path)

        key_type, key, *_ = read("/etc/ssh/ssh_host_ed25519_key.pub").split()
        yield GitServer(
            deploy_key=read("/keys/deploy"),
            other_key=read("/keys/other"),
            known_hosts=f"{HOST} {key_type} {key}\n",
        )
    finally:
        kubectl("delete", "namespace", NAMESPACE, "--wait=false", check=False)


@pytest.fixture
def orbital(tmp_path) -> Orbital:
    assert URL
    return Orbital(URL, tmp_path, token=os.environ.get("ORBITAL_E2E_TOKEN"))


def _key_lines(key: str) -> list[str]:
    return [line for line in key.splitlines() if line and not line.startswith("-----")]


def test_deploy_from_a_private_repository(orbital, git_server, tmp_path):
    slug = f"e2e-priv-{uuid.uuid4().hex[:6]}"
    known_hosts = tmp_path / "known_hosts"
    known_hosts.write_text(git_server.known_hosts)
    names = {"key": f"{slug}-key", "wrong": f"{slug}-wrong"}

    def create_credential(name: str, private_key: str):
        return orbital("credentials", "create", name, "--host", HOST, "--private-key-file", "-",
                       "--known-hosts-file", str(known_hosts), input=private_key)  # fmt: skip

    try:
        # private: without a credential, not even the commit can be resolved
        public = orbital("apps", "create", slug, "--type", "static", "--repo", REPO,
                         "--wait", "--timeout", "5m")  # fmt: skip
        assert public.code == 8, public.stderr[-4000:]

        # a key the server doesn't know: refused when it's entered
        assert create_credential(names["wrong"], git_server.other_key).code == 0
        wrong = orbital("apps", "update", slug, "--git-credential", names["wrong"])
        assert wrong.code == 6, wrong.stderr
        assert "repository access test" in wrong.stderr

        created = create_credential(names["key"], git_server.deploy_key)
        assert created.code == 0, created.stderr
        attached = orbital("apps", "update", slug, "--git-credential", names["key"])
        assert attached.code == 0, attached.stderr
        assert attached.json["git_credential_name"] == names["key"]

        deployed = orbital("deploy", slug, "--wait", "--timeout", DEPLOY_TIMEOUT)
        assert deployed.code == 0, deployed.stderr[-4000:]
        app = deployed.json
        page = eventually(lambda: (r := fetch(app["url"])).status_code == 200 and r)
        assert MARKER in page.text

        logs = orbital("builds", "logs", slug).stdout
        assert f"using the app's SSH deploy key for {HOST}" in logs
        everything = logs + json.dumps(orbital("builds", "list", slug).json)
        everything += json.dumps(orbital("status", slug).json)
        for line in _key_lines(git_server.deploy_key):
            assert line not in everything

        # the build's credential: mounted into the clone step only...
        build_id = app["current_build_id"]
        job = json.loads(kubectl("-n", BUILDS_NS, "get", "job", f"build-{build_id}", "-o", "json"))
        pod = job["spec"]["template"]["spec"]
        mounted = [
            c["name"]
            for c in pod["initContainers"] + pod["containers"]
            if any(m["name"] == "git-credential" for m in c.get("volumeMounts", []))
        ]
        assert mounted == ["fetch"]
        # ...and gone once the build ended (the Job stays, for its logs)
        secret = f"build-{build_id}-git"
        eventually(
            lambda: "NotFound" in subprocess.run(
                ["kubectl", "-n", BUILDS_NS, "get", "secret", secret],
                capture_output=True, text=True,
            ).stderr,
            timeout=60,
        )  # fmt: skip

        # in use: it can't be deleted
        in_use = orbital("credentials", "delete", names["key"], "--yes")
        assert in_use.code == 5, in_use.stderr

        # an app's own credential goes with its app; the wrong one stays (never attached)
        gone = orbital("apps", "delete", slug, "--yes", "--wait", "--timeout", "5m")
        assert gone.code == 0, gone.stderr
        assert {c["name"] for c in orbital("credentials", "list").json} & set(names.values()) == {
            names["wrong"]
        }
    finally:
        orbital("apps", "delete", slug, "--yes", "--wait", "--timeout", "5m")
        for name in names.values():
            orbital("credentials", "delete", name, "--yes")
