# End-to-end tests

Two tiers. Both drive the **installed `orbital` executable as a subprocess**,
the way a CI job or an agent does: real argument parsing, environment
variables, config file, stdout/stderr split and exit codes.

| Tier | File | Platform | Runs |
|---|---|---|---|
| Local | `test_cli_local.py`, `test_mcp_local.py` (`orbital mcp` over stdio) | A real control plane (uvicorn, SQLite, real HTTP). Kubernetes is replaced by a simulated reconciler that writes the same state transitions to the database (`conftest.py`) | Every PR (`test-cli` job in `ci.yml`), ~35 s |
| Cluster | `test_cli_cluster.py` | A real Orbital install: reconciler, in-cluster BuildKit builds from GitHub, ingress | `e2e.yml`: pushes to `main`, nightly, on demand, and PRs labelled `e2e`. ~20–30 min |
| Cluster, failure injection | `test_cluster_failures.py` | The same install, with failures injected through `kubectl` while the CLI waits | With the cluster tier, in the same jobs |

## Local tier

```bash
make cli-install
make e2e-local
```

What it covers: a CI pipeline from the first `apply --wait` to `delete --wait`
(re-apply redeploys, settings patch, secrets from stdin, reboot), a failing
build exiting 8, a `--wait` timeout exiting 7, a deploy conflict exiting 5
followed by `wait`, waking a hibernating app, and the agent conventions
(JSON errors, `--yes` in CI, validation exit codes, global options after
the subcommand, `login`).

The simulated reconciler fails builds of the branch named `broken`, and
ignores apps whose slug starts with `frozen` (for timeout and conflict
scenarios).

Git hosts are simulated for repository inspection (`POST
/api/v1/repos/inspect`): `simulated_git.py` makes up a repository's files
from the words of its name (e.g. `acme/forecast` is a Streamlit app,
`acme/handbook` a static site, `acme/pricing-api` a Python web app, a
`private` one or an `internal` host needs a credential); its docstring
lists them all.

The platform itself (control plane plus simulated reconciler) is in
`local_platform.py`. The console's browser tests (`ui/e2e`, see
docs/DEVELOPMENT.md, "Console end-to-end tests") run it as a script:
`python e2e/local_platform.py --port 8765`.

## Cluster tier

CI installs the chart on minikube with `e2e/minikube-values.yaml` (see
`.github/workflows/e2e.yml`). To run the suite against any platform you can
reach:

```bash
export ORBITAL_E2E_URL=https://orbital.example.com   # control plane
export ORBITAL_E2E_TOKEN=orbpat_...                  # if auth is enabled
# optional: reach apps through the ingress by Host header (no DNS needed)
export ORBITAL_E2E_INGRESS=http://192.168.49.2
make e2e-cluster
```

It deploys a public Streamlit example and this repo's
`e2e/fixtures/static-site` as a static site, under unique `e2e-<random>` slugs that are deleted afterwards. The
repositories, branches, timeouts and an optional vulnerability scan are
configurable: see the docstring of `test_cli_cluster.py`. On minikube, the
first build of each Python version also waits for the chart's base-image
jobs.

### Private repositories

`test_cluster_private_repo.py` (issue #356) runs a git server inside the
cluster (namespace `orbital-e2e-git`, SSH with deploy keys generated in its
pod) and deploys a static site from it: refused without a credential (exit
8) and with a key the server doesn't know (exit 6, at the access test), then
built and served with the right one. It checks that the build log names the
key without showing it, that the build's credential Secret was mounted into
the `fetch` init container only and is deleted once the build ends, and that
a credential in use can't be deleted. Like the failure injection below, it
needs `kubectl` (`ORBITAL_E2E_FAULTS=1`), and a cluster where the control
plane and build pods may reach the git server's Service (CI's minikube
doesn't enforce NetworkPolicy).

### Persistent storage

`test_cluster_storage.py` (issue #360) deploys a Streamlit app with a 1Gi
volume and writes a file to `$ORBITAL_DATA_DIR` in its pod. The file must
still be there after a reboot, a redeploy, and a sleep and wake (the app is
set to sleep after 20 idle seconds). It then asks for 2Gi: on a StorageClass
that can't grow volumes (minikube's hostpath provisioner), the app keeps its
1Gi volume and the activity feed says why. Deleting the app deletes the
volume. It needs `kubectl` (`ORBITAL_E2E_FAULTS=1`) and a platform with
storage and hibernation on, as in `e2e/minikube-values.yaml`.

### System packages

`test_cluster_system_packages.py` (issue #362) deploys
`e2e/fixtures/system-packages`, whose `packages.txt` lists `tree`: the
platform must allow it (`builds.systemPackages.allowed: [tree]`, set in
`e2e/minikube-values.yaml`). The build installs it with apt, and the app's
pod runs `tree` as uid 1000 on its read-only root filesystem. The same app
asking for a package that isn't allowed (`not-allowed/`) fails to build
(exit 8), and the build log names the package. It needs `kubectl`
(`ORBITAL_E2E_FAULTS=1`) and build pods that can reach Debian's mirrors, or
the platform's apt proxy or mirror. Like the static site, the fixture is
deployed from `ORBITAL_E2E_STATIC_REPO` and `_BRANCH`.

### Python web apps

`test_cluster_python_app.py` (issue #361) deploys the FastAPI app of
`e2e/fixtures/python-fastapi` as a `python` app, from
`ORBITAL_E2E_STATIC_REPO` and `_BRANCH` like the static site: its
dependencies come from this repository's root `uv.lock` (the dependency file
of a python app is looked for at the root), and its start command points
uvicorn at the fixture with `--app-dir`. The build log shows the command
baked into the image with `$PORT` replaced; through the ingress, the app
answers at its health path and reports its port, its secrets file and uid
1000; a new health path restarts it without a rebuild. Needs only the CLI
and the ingress, plus build pods that can reach PyPI.

The local tier deploys a Gradio and a FastAPI app through the CLI and
`orbital.toml` (`test_cli_local.py::test_python_web_apps`), and runs the
FastAPI fixture with the exact command the build generates
(`test_the_generated_command_serves_the_fastapi_fixture`).

### Failure injection

`test_cluster_failures.py` (issue #304) breaks things while
`orbital ... --wait` runs, and checks that the reconciler recovers or fails
cleanly with a useful `error`, that no app is left with a pending action, and
that the CLI exits with the documented code:

| Failure | Injected by | Expected |
|---|---|---|
| The control plane restarts mid-build | deleting its pods | the build completes; `--wait` rides out the outage, exit 0 |
| The build pod disappears | deleting it | exit 8 with a `build_failed` app and an error (or exit 0 if the build still completes); a redeploy works |
| The registry is unreachable during a build | pointing its Service at no pods | exit 8, `build_failed`; a redeploy works once it's back |
| The app crash-loops | `e2e/fixtures/crashing-app` (a main file `streamlit run` rejects) | exit 8, `deploy_failed` with `CrashLoopBackOff` |

It needs `kubectl` pointed at the cluster, so it only runs with
`ORBITAL_E2E_FAULTS=1`; the namespaces, the registry Service and a command to
reconnect after the restart (CI restarts its `kubectl port-forward`) are
configurable, see its docstring.
