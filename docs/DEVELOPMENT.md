# Orbital — Developer Guide

Audience: contributors working on Orbital itself. For deploying the
platform on a real cluster, see [INSTALL.md](INSTALL.md); for platform
operations, [ADMIN.md](ADMIN.md); for the end-user flow, [USER.md](USER.md);
for the full spec, [../SPEC.md](../SPEC.md).

This guide covers local development on minikube.

**Current milestone**: core deploy pipeline — create an app from a git URL via
API/dashboard, in-cluster BuildKit image build (Python packages only, no apt
packages), deploy behind ingress at `<slug>.<apps-domain>`, logs, redeploy
webhook, secrets, reboot, delete, OIDC auth, hibernation, analytics (see
SPEC §4.6–4.8).

## Local development (minikube)

```bash
make install          # python venv + dependencies
make setup-minikube   # minikube profile 'orbital' + registry + ingress + base image; writes .env
make run              # control plane + dashboard on http://localhost:8000
```

Then start the management console (Next.js + MUI, see
[UI-SPEC.md](UI-SPEC.md)):

```bash
make ui-install
make ui        # console on http://localhost:3000 (make ui-dev for hot reload)
```

Open http://localhost:3000 and deploy an app, e.g.
repo `https://github.com/streamlit/streamlit-example`, branch `master`,
main file `streamlit_app.py`. (A minimal fallback dashboard also exists at
http://localhost:8000.) Node.js ≥ 20 is required for the console; on this dev
host it is installed at `~/.local/node/bin`.

### Working over VS Code Remote-SSH

Everything (control plane, console, minikube ingress) binds/runs on the
*remote* host. VS Code's **Ports** panel forwards remote ports to
`localhost` on your local machine, tunneled over the same SSH connection —
no separate SSH `-L` flags needed. Forward these three:

| Remote port | What it is | Local URL |
|---|---|---|
| `3000` | console (Next.js) — proxies all API calls to the control plane itself | `http://localhost:3000` |
| `8000` | control plane's own dashboard/API | `http://localhost:8000` |
| `8090` | minikube ingress (apps) — see below | `http://<slug>.127.0.0.1.nip.io:8090` |

Port 8090 needs two extra steps first, because app URLs are normally
host-routed through the minikube ingress using the minikube node's own IP
(`<slug>.<minikube-ip>.nip.io`), which isn't reachable from your local
machine — only from the remote host itself:

1. In `.env` set the domain to loopback nip.io and pick a tunnel port, then
   restart the control plane (running apps' ingresses converge automatically):

   ```
   ORBITAL_APPS_DOMAIN=127.0.0.1.nip.io
   ORBITAL_APPS_URL_PORT=8090
   ```

2. On the remote, expose the ingress controller on localhost:

   ```bash
   kubectl --context orbital -n ingress-nginx \
     port-forward svc/ingress-nginx-controller 8090:80
   ```

Then forward `8090` in VS Code's Ports panel too (keep the local port number
identical to the remote one for all three). Now `http://localhost:8000` opens
the dashboard, `http://localhost:3000` opens the console, and every app link
(`http://<slug>.127.0.0.1.nip.io:8090`) resolves to your machine's loopback,
goes through the VS Code tunnel, and is routed by hostname on the ingress —
websockets included. `ORBITAL_APPS_URL_PORT`/`ORBITAL_CONTROL_PLANE_SERVICE_HOST`
are independent settings — changing the apps domain/port for remote-SSH
browsing doesn't affect the gateway IP the cluster uses to reach the host (see
below).

### Troubleshooting: nested Docker / LXC dev hosts

Running minikube's docker driver inside an already-containerized dev host
(LXC, an unprivileged sandbox, etc.) hits two issues that don't show up on a
bare VM or a normal workstation. `make setup-minikube` (as of this doc)
handles both automatically — this section is for understanding *why*, or for
fixing a `.env`/cluster that predates the fix.

- **`minikube start` fails, control-plane pods crash-loop.** Symptom:
  `kubeadm init` times out waiting for `kube-apiserver`/`scheduler`/
  `controller-manager` to become healthy, and `docker run`/`docker logs`
  inside the minikube node shows `error setting rlimit type 7: operation not
  permitted` for *every* container, not just Kubernetes ones. Cause: the
  outer host has a lower open-files ceiling (`ulimit -Hn`) than minikube's
  inner dockerd's default (`--default-ulimit=nofile=1048576:1048576`) — and a
  process can't raise its own hard rlimit past what the host enforces, even
  as root. Fix: start minikube with
  `--docker-opt='default-ulimit=nofile=<host ulimit -Hn>:<same>'` so the
  inner daemon's default matches what the host actually allows.

- **Private apps return HTTP 500 through their ingress URL; public apps
  serve but record no views and go to sleep while in use.** The reconciler
  points the ingress's `auth-url` (private apps) and activity mirror
  (public apps, `mirror-target`) at the in-cluster
  `orbital-control-plane.orbital-platform.svc.cluster.local` Service, which
  only exists in the production Helm-chart topology. In local dev the
  control plane runs on the *host* (`make run`), so that DNS name resolves to
  nothing inside the cluster: nginx's `auth_request` fails, turning every
  private-app view into a 500, and the mirrored requests of public apps are
  lost (nginx ignores those failures). Fix: set
  `ORBITAL_CONTROL_PLANE_SERVICE_HOST` in `.env` to the minikube
  docker-bridge gateway IP (one below the minikube node IP, e.g. node
  `192.168.49.2` → gateway `192.168.49.1`) and restart the control plane —
  the same technique `deploy/auth/setup-auth.sh` already uses for the OIDC
  callback URL. `make setup-minikube` writes this for you now; if apps
  misbehave this way on an older `.env`, add the line and restart.

## Authentication (public vs. private apps)

Apps are **public** (anyone with the URL) or **private** — restricted to OIDC
groups. Deploy the demo auth stack (Keycloak + oauth2-proxy) with:

```bash
bash deploy/auth/setup-auth.sh   # then restart the control plane
```

Demo users: `alice/alice123` (group `data-team`), `bob/bob123` (group
`viewers`). Keycloak admin console: `http://keycloak.<domain>:<port>`
(admin/admin).

Make an app private via the dashboard (Private checkbox + groups field) or:

```bash
curl -X PATCH localhost:8000/api/v1/apps/<id> -H 'Content-Type: application/json' \
  -d '{"public": false, "allowed_groups": ["data-team"]}'
```

Access-control changes apply live (no rebuild): the reconciler swaps the
ingress auth annotations. Flow: nginx `auth_request` → control-plane
`/authz/{app_id}` → session check against oauth2-proxy `/oauth2/auth` → group
intersection with `allowed_groups` (empty list = any signed-in user).
Unauthenticated users are redirected to Keycloak; authenticated users outside
the allowed groups get 403.

![App Sharing tab: toggling an app private and restricting it to OIDC groups](images/console-sharing.png)

## Console RBAC (group-based)

The management console itself is behind OIDC login. Roles come from group
claims via `.env` mappings — users in none of the mapped groups cannot sign in:

| Setting | Role | Rights |
|---|---|---|
| `ORBITAL_ADMIN_GROUPS` | admin | sees and manages every app |
| `ORBITAL_CREATOR_GROUPS` | creator | creates apps; manages apps whose `owner_groups` intersect their groups |
| `ORBITAL_VIEWER_GROUPS` | viewer | read-only (overview/logs/builds) on apps whose `owner_groups` intersect their groups |

The exact permissions of every API operation are declared in
[`src/orbital/access.py`](../src/orbital/access.py), the authoritative access
policy, and rendered in [ADMIN.md](ADMIN.md#api-permissions).

Every app has `owner_groups` (defaults to its creator's groups): only members
of those groups — plus admins — can see the app at all (others get 404).
Secrets are readable only by managers. Demo users: `carol/carol123` (admin),
`alice/alice123` (creator via data-team), `bob/bob123` (viewer).

**Changing ownership** (console: app → Sharing → Ownership, or
`PATCH /api/v1/apps/<id> {"owner_groups": [...]}`):

- **Admins** can set any owner groups (including none = admins-only).
- **Members of the current owner groups** (creator role) can add or remove
  co-owner groups, but must keep at least one of their *own* groups — no
  accidental self-lockout; transferring an app entirely to another team is an
  admin action.
- Empty owner groups are rejected for non-admins (422).

Apps created before RBAC was enabled have empty `owner_groups` and are visible
to admins only — an admin can share them via the same Ownership panel.

## How it works

- **Control plane** (FastAPI, `src/orbital/`): REST API + dashboard,
  SQLite/PostgreSQL app registry, and a reconciler thread — the only component
  that talks to Kubernetes.
- **Builds**: a Kubernetes Job per build (`k8s/builder.py`) clones the repo
  (alpine/git init container `fetch`, with a private repository's git
  credential from a build-scoped Secret, `gitcred.py`), detects the
  dependency file in Community-Cloud order (`uv.lock` → `requirements.txt` →
  `pyproject.toml`), checks `packages.txt` against the admin's allowlist of
  Debian packages (`builds.systemPackages.allowed`; ignored with a warning
  when it's empty) and generates a Dockerfile on a shared base image (init
  container `detect`), and
  builds/pushes with rootless BuildKit to the in-cluster registry (minikube
  `registry` addon: push via cluster DNS, nodes pull via `localhost:5000`).
- **Runtime**: per app one Deployment (hardened: non-root, read-only rootfs,
  no SA token) + Service + Ingress (`<slug>.<minikube-ip>.nip.io` locally).
- **Secrets**: TOML via API, mounted as `/app/.streamlit/secrets.toml`;
  updates restart the app without rebuilding.

## API

OpenAPI docs at `/docs`. Highlights:

```
POST   /api/v1/apps                     {slug, repo_url, branch, main_file, ...}
GET    /api/v1/apps
POST   /api/v1/apps/{id}/deploy         trigger rebuild+redeploy
POST   /api/v1/apps/{id}/reboot
GET    /api/v1/apps/{id}/logs?follow=true
GET    /api/v1/apps/{id}/builds/{bid}/logs
PUT    /api/v1/apps/{id}/secrets        {"secrets_toml": "..."}
POST   /webhooks/apps/{id}/{token}      git push webhook (generic)
POST   /api/v1/me/tokens                {"name": "...", "ttl_days": ...} -> personal API token
GET    /api/v1/me/tokens                list your own tokens
DELETE /api/v1/me/tokens/{id}           revoke a token
```

See [API.md](API.md) for full deploy/monitor walkthroughs with shell, Python,
and JS examples.

## CLI

The `orbital` CLI lives in [`cli/`](../cli) as its own distribution
(`orbital-client`). Install it into the dev venv next to the control plane,
then point it at your local control plane:

```bash
make cli-install                  # editable install, plus the control plane
.venv/bin/orbital --url http://localhost:8000 apps list
make cli-test cli-lint cli-typecheck
```

`cli/tests/test_contract.py` runs CLI commands against the real API
in-process (no cluster needed), so an API change that breaks the CLI fails
in the same PR. End-to-end tests that drive the real `orbital` binary
(locally, and against minikube in CI) are described in
[e2e/README.md](../e2e/README.md). User docs: [CLI.md](CLI.md).

## API fuzz testing

`tests/test_api_fuzz.py` fuzzes every operation in the OpenAPI schema with
[Schemathesis](https://schemathesis.readthedocs.io): valid requests, edge
cases (empty strings, huge numbers, unicode, nulls) and schema-violating
ones. It asserts that the API **never answers 5xx** and that responses
**match the published schema** (body, content type). Each operation runs
twice: with random path ids, and with ids of seeded rows (an app with a build
and a scan, and a token) so the handlers behind the lookups get exercised.
Kubernetes and the viewer-auth proxy are stubbed.

A third tier turns **authentication on** and fuzzes every operation as an
authenticated creator of *another* team, aimed at a team's app, builds, scans
and tokens. A custom check fails the run if that caller ever gets a 2xx on the
other team's resources or on an admin endpoint, whatever the parameters, body
or method.

It runs as part of `make test` with 25 examples per operation (about 30 s),
and every night with 1000 (`.github/workflows/nightly.yml`, about 14 minutes;
run it by hand from the Actions tab with another budget). For a deeper search
before touching API code, raise the budget:

```bash
ORBITAL_FUZZ_EXAMPLES=500 .venv/bin/pytest tests/test_api_fuzz.py
```

A failure prints a `curl` command that reproduces it against the test app.
Checks deliberately left out (undocumented 4xx status codes, schema-valid
requests rejected by business rules, Starlette's `Allow` header on 405s) are
listed with their reasons at the top of the file.
## Authorization matrix

The API's access policy lives in
[`src/orbital/access.py`](../src/orbital/access.py) and is the source of
truth for who may call what:

- `POLICY` declares, for every operation, the access level it requires
  (authenticated, creator, visible, managed, admin, own token, public);
- `OUTCOMES` says what each kind of caller gets at each level (allowed, 401,
  403, or 404 for apps they can't see).

`tests/test_authz_matrix.py` calls every operation as six kinds of caller
(anonymous, a token mapping to no role, admin, owner, read-only viewer, and an
outsider from another team) through real personal API tokens, and fails when
the implementation disagrees with the policy. It also fails when the API
serves an operation the policy doesn't declare, or the policy lists one that
no longer exists.

**Adding or changing an endpoint:**

1. declare its access level in `POLICY` (with a note for anything unusual);
2. enforce it in the handler (`visible_app`, `managed_app`,
   `require_creator`, `require_admin` from `orbital.api.security`);
3. run `make access-doc` to regenerate the permission tables in
   [ADMIN.md](ADMIN.md#api-permissions) (`tests/test_access_doc.py` fails
   while they're stale).

## Console API types

The console's API types are generated from the control plane's OpenAPI
schema, not written by hand:

- `ui/openapi.json`: a committed snapshot of the schema
  (`python -m orbital.openapi`, version field blanked);
- `ui/src/lib/api-schema.ts`: generated from it by `openapi-typescript`;
  never edit it;
- `ui/src/lib/types.ts`: friendly aliases (`AppOut`, `BuildOut`...) over the
  generated types, plus the few UI-side refinements.

After changing an API model or endpoint, run:

```bash
make api-types          # rewrites ui/openapi.json and ui/src/lib/api-schema.ts
cd ui && npx tsc --noEmit   # shows console code that no longer matches the API
```

CI enforces it: `tests/test_openapi_snapshot.py` fails when the snapshot is
stale, `npm run api-types:check` (build-ui job) when the generated file is,
and the UI build's type-check when console code drifts from the API.

## Console end-to-end tests

`ui/e2e/*.spec.ts` drive the **built console** in headless Chromium with
[Playwright](https://playwright.dev), against a real control plane whose
Kubernetes side is simulated: the same `SimulatedReconciler` as the CLI's
local e2e tier ([`e2e/local_platform.py`](../e2e/local_platform.py)), so no
cluster is needed. Repository inspection (the New app dialog's check of a
pasted URL) answers from simulated git hosts
([`e2e/simulated_git.py`](../e2e/simulated_git.py)): which made-up URLs give
which answer is in its docstring. Playwright starts both servers itself
(`ui/playwright.config.ts`): the control plane on port 8765 and the console's
standalone server, as in its image, on port 3100.

They cover deploying a Streamlit app, a Python web app (from a framework
template) and a static site from the New app dialog until the state chip
reads running; app settings and secrets
persisting across a reload; creating, copying and revoking a token; and
timestamps rendered in the viewer's timezone (a browser at UTC+5:30, the
regression test for the UTC-offset bug fixed in #300).

```bash
make install ui-install
(cd ui && npx playwright install chromium)   # once
make ui-e2e                                  # npm run build, then npm run e2e
cd ui && npx playwright test --ui            # interactive, after a build
```

Tests wait on what the page shows (roles and labels; `data-testid` only
where there's nothing better), never on timers. Each test creates its own
apps and tokens under unique names, so they share one control plane and
run serially. CI runs them on every PR in the `build-ui` job; when they
fail, the `playwright-report` artifact has the HTML report plus a trace of
each failed test (`npx playwright show-trace <trace.zip>`).

## Documentation screenshots

The screenshots in the user manual, the README and the landing page
(`docs/images`) are taken from the real console by
`ui/screenshots/docs.spec.ts`, not by hand. It runs the built console against
the local platform in **demo mode** (`e2e/local_platform.py --demo`, which
serves [`e2e/demo_app.py`](../e2e/demo_app.py)). With no cluster behind it,
demo mode fills in what a real install shows:

- a named user;
- realistic commits and build durations;
- build and app logs;
- an app whose latest build failed (a dependency that doesn't resolve) while
  the previous one still serves, and one whose build stays in progress: the
  simulated reconciler's demo branches (`DEMO_FAILING_BRANCHES`,
  `DEMO_SLOW_BRANCHES` in `e2e/local_platform.py`);
- CPU and memory history, and restart counts;
- `orbital.example.com` and `apps.example.com` as the platform's addresses.

The spec seeds a small fleet of apps and saves each picture under a fixed
name that the docs reference.

```bash
make docs-screenshots        # npm run build, then npm run screenshots
```

To add a picture, add a `shot(...)` to the spec and reference it from the
docs as `![alt text](images/<name>.png)`. Use Markdown image syntax, not
`<img>`: the site rewrites only Markdown image paths for its page URLs, so
an `<img src>` breaks there (`tests/test_docs_images.py` checks). Keep the existing names, since they're
linked from the README and `docs/index.html`.

**In CI:**

- The `build-ui` job runs the spec on every PR so it can't silently break when
  the console changes, but it discards the images.
- To refresh the committed images, run the **Screenshots** workflow
  (`.github/workflows/screenshots.yml`) from the Actions tab. It regenerates
  them and opens a PR when any changed. This needs Settings → Actions →
  "Allow GitHub Actions to create and approve pull requests"; without it the
  workflow still pushes the branch.

Timestamps in the pictures are the time they were taken, so every
regeneration rewrites them. Review the diff for real changes.

**The monitoring screenshots** (docs/ADMIN.md, "Monitoring the platform")
show Grafana and Prometheus, so they need both, plus `helm`:
[`e2e/monitoring_demo.py`](../e2e/monitoring_demo.py) runs the demo platform,
the registry gateway's check, a Prometheus with the chart's alerting rules
and a Grafana with the chart's dashboard, sends 20 minutes of demo traffic
(apps deployed, redeployed, put to sleep and woken, a broken build, scans,
registry pulls), checks that every rule evaluates and every panel shows
data, then runs `ui/screenshots/monitoring.spec.ts`.

```bash
make docs-screenshots-monitoring PROMETHEUS=/path/to/prometheus GRAFANA_HOME=/path/to/grafana
```

Without `--check` or `--screenshots`, the script keeps everything running, to
try a dashboard or alert change in a browser. Their cluster counterpart is
`e2e/test_cluster_monitoring.py`, which runs against kube-prometheus-stack in
the cluster e2e job.

### Demo film

The film on the landing page and in the README
(`docs/images/deploy-demo.mp4`, `.gif` and `-poster.jpg`) is a
recording of the real console too: `ui/screenshots/film.spec.ts` deploys an
app the way a person would (the New app dialog's repository check, the
build log on the Builds tab, the Overview's Live card, the ⌘K palette), with
a drawn pointer, since headless Chromium has none, and pauses so a viewer
can read each step. It runs on
[`e2e/film_platform.py`](../e2e/film_platform.py): the demo platform, with
builds that take 12 seconds and a log that grows meanwhile
([`e2e/film_app.py`](../e2e/film_app.py)), where demo mode builds in one
tick. The spec saves Chromium's screencast frames;
`ui/screenshots/film.sh` encodes them with ffmpeg (libx264).

```bash
make docs-film               # npm run build, then npm run film
```

Its own config, `ui/playwright.film.config.ts`, uses the screenshots' ports
(`ORBITAL_SCREENSHOTS_*_PORT`), so don't run it next to
`make docs-screenshots`. Play the result before committing it: check the
pacing, and keep the GIF small (GitHub shows it in the README; the landing
page plays the video and falls back to the GIF).

## Kubernetes manifest policy

Two test files check the security of everything Orbital deploys, against the
Kubernetes Pod Security Standards (implemented offline in
`tests/pod_security.py`, with its own self-tests):

- `tests/test_manifest_policy.py`: the per-app objects generated by
  `src/orbital/k8s/` (app Deployments, build and scan Jobs) across app types,
  secrets, routing modes, build modes and registry TLS. App and scan pods must
  meet "restricted" plus the documented hardening; build pods may deviate
  only by the listed BuildKit exceptions (`BUILDKIT_EXCEPTIONS`).
- `tests/test_chart.py`: renders the Helm chart for a matrix of values, then
  validates every manifest with `kubeconform` (Kubernetes schemas), applies
  the same Pod Security checks to the chart's own pods, and checks chart
  logic (image tags follow `appVersion`, required values, optional
  components).

The chart tests need `helm` and `kubeconform` on your `PATH` (or `HELM_BIN`,
`KUBECONFORM_BIN`); they're skipped without them. CI installs both and sets
`ORBITAL_REQUIRE_CHART_TOOLS=1`, so there they can't silently skip.

If a change needs a new deviation (say, a capability for a new component),
add it to the exception list with the reason, and document it in the
[Pod security levels](ADMIN.md#pod-security-levels) table.

## Reconciler model test

`tests/test_reconciler_model.py` is a Hypothesis state machine over the real
API and `Reconciler`, with an in-memory Kubernetes (`tests/fake_k8s.py`). It
interleaves random user actions (create, deploy, reboot, delete, wake,
secrets, settings), cluster outcomes (builds and scans finishing or failing,
rollouts, crash loops, Kubernetes API errors anywhere in a tick, idle apps,
new commits) and reconciler ticks, and checks after every step that:

- every state transition is in the [SPEC §6](../SPEC.md) diagram (parsed:
  the diagram is the authoritative list, so changing the state machine means
  changing the diagram);
- `current_build_id` names one of the app's builds, every build Job has its
  Build and every running Build its Job;
- a tick only builds an app that was asked to build (secrets, reboots and
  wakes never rebuild);
- a deleted app leaves nothing in the cluster;

and that once the cluster cooperates, every app settles with no pending
action. `make test` runs a small budget; the nightly workflow
(`.github/workflows/nightly.yml`) a large one. A failure prints the shrunk
sequence of steps: replay it as a regression test at the bottom of the file.

## Concurrency tests

The model test runs one thing at a time. `tests/test_concurrency.py` runs
them at once, as production does: the API served by uvicorn in a thread (so
sync endpoints run in its threadpool), the real `Reconciler` ticking every
20 ms in another, a thread playing the cluster (finishing builds and
rollouts), and bursts of requests released together by a barrier. On SQLite
and PostgreSQL it checks that no request gets a 5xx and the control plane
logs no error (`database is locked` shows up there), that concurrent
deploys start exactly one build, that concurrent settings changes are all
kept, and that a delete wins over anything requested at the same moment.

The rules they hold the code to:

- a reconciler step runs in its own short transaction and re-reads its app
  under a row lock (`FOR UPDATE`); a request that changes an app loads it
  with the same lock (`_managed` in `src/orbital/api/apps.py`), so the two
  run one after the other and neither writes over the other with a stale
  read;
- on SQLite a session that writes (`session_scope(write=True)`: reconciler
  steps, and every request but GET/HEAD/OPTIONS) begins `IMMEDIATE`
  (`src/orbital/db.py`): a deferred transaction that reads, then writes after
  another connection wrote, fails at once with `database is locked`. Reads
  stay deferred so they never wait for a writer: a reconciler step holds the
  lock while it calls Kubernetes (`tests/test_sqlite_locking.py`).

`make test` runs 5 rounds per scenario, the nightly workflow 100
(`ORBITAL_CONCURRENCY_ROUNDS`).

## Mutation testing

Coverage says code ran during the tests, not that a test would notice if it
changed. [mutmut](https://mutmut.readthedocs.io/) checks that: it makes small
changes to the code (a `<` becomes `<=`, a condition is dropped, a value is
replaced), runs the tests that reach each one, and reports the **surviving
mutants**, the changes no test noticed.

It covers the modules listed under `[tool.mutmut]` in `pyproject.toml`, with
the fast, deterministic tests that exercise them:

- the security-critical ones: authentication and permissions
  (`api/security.py`, git credentials' included), secret encryption
  (`crypto.py`), git credentials for private repositories (`gitcred.py`:
  validation, the hosts a credential may reach, redaction, handing it to
  git), registry credentials (`registry_auth.py`) and input validation
  (`schemas.py`);
- what the platform does with apps: the app routes (`api/apps.py`), the
  reconciler (`k8s/reconciler.py`) and the Kubernetes objects it applies
  (`k8s/resources.py`).

(The permission table in `access.py` is data, which mutmut doesn't change:
the authorization matrix test checks it. Log statements are skipped: what
they say can't change what the code does.) All of their mutants are killed
today, so a survivor in the weekly run is new: a change that lost its test.
It runs in a few minutes; the **Mutation testing** workflow
(`.github/workflows/mutation.yml`) runs it on Sundays and on demand. Its
summary has each module's score, and the `mutation-report` artifact has
every survivor's diff. Survivors don't fail the run.

```bash
.venv/bin/mutmut run                     # in ./mutants (gitignored); reruns only what changed
.venv/bin/mutmut results                 # the survivors
.venv/bin/mutmut show <mutant>           # one survivor's diff
.venv/bin/python scripts/mutation_report.py   # the score table
```

Two **snapshot tests** do much of the work for the reconciler and the
Kubernetes objects. `tests/test_reconciler_golden.py` drives the real
reconciler through two apps' whole lives on the in-memory cluster
(`tests/fake_k8s.py`) and compares every object, app row, build, scan and
activity entry with `tests/snapshots/reconciler_lifecycle.yaml`;
`tests/test_resources_golden.py` does the same for the objects
`resources.py` builds in each configuration (`tests/snapshots/resources.yaml`).
When a change to them is intended, regenerate the records and review the
diff like any other change:

```bash
ORBITAL_UPDATE_SNAPSHOTS=1 .venv/bin/pytest tests/test_reconciler_golden.py tests/test_resources_golden.py
```

For each survivor, either:

- **add or sharpen a test** that fails with the mutant: the usual case, an
  assertion that checked too little; or
- **mark it equivalent** when the change can't alter behaviour (a log
  message, a default that's always overridden): `# pragma: no mutate` on the
  line, with a comment saying why.

"No tests" means none of the selected tests reaches that function. That's
either a gap or a test that isn't in the selection: add it to
`pytest_add_cli_args_test_selection` if it's fast and in-process.

## Upgrade tests

Every release's database must keep working after an upgrade. Two tiers
check it, both built on the [backup and restore](ADMIN.md#backup-and-restore)
procedure:

- `tests/test_db_upgrade.py` (every CI run): restores a backup of each
  earlier release, on SQLite (`tests/fixtures/db/<version>.db`) and on
  PostgreSQL (`<version>.postgres.dump`), the documented way, then
  checks the schema matches a fresh install's table by table, every seeded
  row survives and is served by the API (secrets decrypt, the old API token
  authenticates), the platform keeps working on the old data, and a second
  start changes nothing. A new model column without a migration in
  `src/orbital/db.py` fails here.
- The `upgrade` job in `.github/workflows/e2e.yml` (same triggers as the
  cluster e2e): installs the previous release's published chart and images,
  seeds it with that release's CLI, backs it up, runs `helm upgrade` to this
  commit's chart, checks the apps kept serving and the platform still works,
  then restores the pre-upgrade backup (`e2e/test_cli_upgrade.py`).

The fixtures are real installs, not hand-written SQL:
`tests/upgrade/make_fixture.py` checks the release out, installs its locked
dependencies, starts its control plane, seeds it through its own API
(`tests/upgrade/seed_release.py`) and backs it up while it serves.
`tests/fixtures/db/encryption-key.txt` is the fixtures' test-only key.

### PostgreSQL tests

Tests that need PostgreSQL (`tests/test_leader.py`, the PostgreSQL cases of
`tests/test_db_upgrade.py` and `tests/test_backup.py`) take a fresh database
per test on the server `ORBITAL_TEST_POSTGRES_URL` points at, and use
`pg_dump`/`pg_restore` from your `PATH`. They're skipped without it; CI runs
them against a real PostgreSQL with `ORBITAL_REQUIRE_POSTGRES=1`.

```bash
docker run -d --name orbital-pg -p 5432:5432 -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16
ORBITAL_TEST_POSTGRES_URL=postgresql+psycopg://postgres@127.0.0.1/postgres make test
```

## Releasing

Releases are cut from `main` through a release PR, then published by the
Release workflow (`.github/workflows/release.yml`). Versions follow semver:
a minor bump (`0.x.0`) for new features or operator-visible changes, a patch
(`0.x.y`) for fixes only. v0.3.0 was cut this way (#319, #320) and is a
complete worked example.

### 1. Prepare the release PR

On a branch off an up-to-date `main` (e.g. `release-X.Y.Z`):

1. **Bump the version everywhere it lives.** `tests/test_versions.py` lists
   every place and fails if one disagrees, so it doubles as the checklist:
   - `pyproject.toml` (`version`) and `src/orbital/__init__.py`
     (`__version__`), then refresh the lock: `uv lock`;
   - `cli/src/orbital_cli/__init__.py` (the CLI's version is read from it);
   - `metadata.version` in the agent skill,
     `cli/src/orbital_cli/skills/orbital-platform/SKILL.md`;
   - `ui/package.json` and both `version` fields in `ui/package-lock.json`;
   - `deploy/chart/orbital/Chart.yaml` (`version` and `appVersion`) and the
     image tags in `deploy/chart/orbital/examples/minikube-values.yaml`;
   - `Makefile` (`TAG ?=`) and the version in `docs/INSTALL.md`.

   `uv lock` may rewrite the `revision = N` line at the top of `uv.lock`
   depending on your uv version: keep the committed value (CI runs
   `uv lock --check`).

   **Add the release to `docs/CHANGELOG.md`** (`tests/test_versions.py`
   checks its latest entry is this version): its date, what's new and fixed
   for operators and users, and an **Upgrading** section for anything an
   upgrade needs beyond `helm upgrade`: a value to set, apps to redeploy, a
   default that changed, an outage. Leave the section out when there's
   nothing.
2. **Commit the bump**, then build the release's upgrade-test fixtures *from
   that commit*, on both databases (PostgreSQL needs a server, see
   [PostgreSQL tests](#postgresql-tests)):
   ```bash
   make db-fixture VERSION=vX.Y.Z REF=HEAD
   ORBITAL_FIXTURE_POSTGRES_URL=postgresql+psycopg://postgres@127.0.0.1/postgres \
     make db-fixture VERSION=vX.Y.Z REF=HEAD DB=postgres
   ```
   Each one checks the release out, starts it, seeds it through its API and
   backs it up (`tests/upgrade/make_fixture.py`). Commit
   `tests/fixtures/db/vX.Y.Z.{db,json}` and `vX.Y.Z.postgres.{dump,json}`:
   the Release workflow refuses to publish without them.
3. **Run the checks locally**: `make test` (with `ORBITAL_TEST_POSTGRES_URL`
   set, so the new fixtures are restored on PostgreSQL too), `make cli-test`.
4. **Open the PR** with the `e2e` label, so both cluster jobs and the
   upgrade job run on the release commit. Its description lists what's in the
   release (the GitHub release notes are generated from PR labels anyway,
   see CONTRIBUTING.md). Merge it once everything is green.

### 2. Publish

Either way publishes the same things from the merged release commit:

- **Run the workflow** from the Actions tab (or the API): *Release* → *Run
  workflow* on `main`, version `X.Y.Z` (no `v`). It creates the `vX.Y.Z` tag
  on that commit.
- **Or push a tag**: `git tag vX.Y.Z <release commit> && git push origin vX.Y.Z`.

The run checks the fixtures are committed, then publishes:

| What | Where |
|---|---|
| control-plane, console and CLI images, as `X.Y.Z` and `latest` | `ghcr.io/gggard/orbital/{control-plane,console,cli}` |
| the Helm chart | `oci://ghcr.io/gggard/orbital/charts/orbital`, version `X.Y.Z` |
| the CLI | PyPI, `orbital-client` (trusted publishing from the `pypi` environment; it checks the CLI's version matches) |
| the GitHub release, with generated notes and the chart `.tgz` | the repository's Releases page |

### 3. Verify, then test `main` as an upgrade from it

1. All the run's jobs are green, and the GitHub release exists with its notes
   and chart.
2. Point the e2e upgrade job at the new release: set `UPGRADE_FROM: X.Y.Z`
   in `.github/workflows/e2e.yml` and open that PR with the `e2e` label (#320
   did this for 0.3.0). Its upgrade job installs the *published* chart and
   images and seeds them with the *published* CLI, so a green run also proves
   the release installs from the public registries. Merge it.

### If something fails

- **"…vX.Y.Z.db is missing"** in the `upgrade-fixture` job: the fixtures
  weren't committed (step 1.2). Nothing was published; add them in a PR and
  run the workflow again.
- **`publish-cli` fails on the version check**: the CLI's `__version__`
  wasn't bumped. A failed PyPI publish doesn't block the images, chart or
  GitHub release; fix the version and re-run the job.
- **A job failed after others published**: re-run only the failed jobs. The
  image and chart pushes overwrite the same `X.Y.Z` tags, and a PyPI version
  can't be uploaded twice, so don't change what's already out; if the
  release itself is broken, cut `X.Y.Z+1` instead.
