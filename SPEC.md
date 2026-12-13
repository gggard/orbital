# Specification: Orbital — Self-Hosted Streamlit Hosting Platform on Kubernetes

**Status:** Draft v1
**Date:** 2026-07-18

---

## 1. Overview & Goals

This document specifies Orbital, a self-hosted platform for deploying, running, and managing [Streamlit](https://streamlit.io) applications — and, alongside them, other Python web apps (Gradio, Dash, Panel, Shiny, FastAPI, Flask…) and static sites — on a Kubernetes cluster. A developer points the platform at a git repository, and minutes later the app is live on its own subdomain, with secrets management, logs, automatic redeploys on push, and hibernation of idle apps.

### Goals

- **Frictionless developer experience**: deploy from a git repo in a few clicks, manage apps from a web dashboard.
- **Self-contained**: runs entirely on the operator's Kubernetes cluster; no dependency on external SaaS beyond the git hosts users deploy from and the organization's OIDC identity provider.
- **Safe multi-tenancy**: apps are untrusted code; they are isolated from each other and from the platform.
- **Reproducible builds**: each app version is an immutable container image.

### Non-Goals (v1)

- **No arbitrary Linux (apt) packages.** Apps install Python packages with pip/uv into the shared base image, plus Debian packages from an admin-approved allowlist (FR-3.3); packages outside the allowlist, other package sources (PPAs, third-party apt repositories) and custom Dockerfiles are out of scope.
- No in-browser code editing.
- No conda/`environment.yml` or Pipfile support (see §4.3).
- No multi-cluster or multi-region deployment.
- No public app gallery / user profile pages.

---

## 2. Personas & Roles

| Role | Description | Capabilities |
|---|---|---|
| **Admin** | Platform operator | Everything Developers can do, for all apps; configure platform defaults (resource limits, base images, Python versions, hibernation timeout, domain); manage users. |
| **Developer** | Deploys and manages apps | Create/delete apps they own; view logs; edit secrets; reboot; configure sharing; view analytics. |
| **Viewer** | Uses deployed apps | Open public apps; open private apps they are allowlisted for (after OIDC login). |

Developers and Admins authenticate to the dashboard via the organization's OIDC identity provider. Roles are derived from IdP group claims (configurable mapping) or assigned by an Admin.

As implemented, console roles are **admin**, **creator** (the Developer persona) and **viewer** (read-only console access to their groups' apps; distinct from the app-viewer persona above). The authoritative per-operation access policy is `src/orbital/access.py`, rendered in [ADMIN.md §2](docs/ADMIN.md#api-permissions) and enforced by `tests/test_authz_matrix.py`.

---

## 3. User Journeys

### 3.1 Deploy a new app

1. Developer signs in to the dashboard and clicks **New app**.
2. Fills in the deploy form:
   - **Git repository URL** (https or ssh; any host — GitHub, GitLab, Gitea, Bitbucket, internal).
   - **Credentials** for private repos: a per-app or workspace-level access token / deploy key.
   - **Branch** (default: repository default branch).
   - **Main file path** (entrypoint, e.g. `src/app.py`; default `streamlit_app.py`).
   - **Subdomain slug** (default: derived from repo name; must be unique; DNS-safe).
   - **Advanced settings** (optional): Python version (from the platform's supported list, default latest), initial secrets (TOML).
3. Platform clones the repo, resolves dependencies (§4.3), builds an image (§6.3), and deploys it (§6.4). The dashboard shows live build/deploy status and streams build logs.
4. The app is reachable at `https://<slug>.<apps-domain>` and the developer is shown a webhook URL + secret to configure push-triggered redeploys on their git host.

### 3.2 View a private app

1. Viewer opens `https://<slug>.<apps-domain>`.
2. The auth proxy finds no valid session and redirects to the OIDC IdP.
3. After login, the platform checks the viewer's email/groups against the app's viewer allowlist. Allowed → proxied to the app (websocket included). Denied → 403 page ("You don't have access — ask the app owner to invite you").
4. If the app is hibernated, the viewer sees a "Waking up…" interstitial while it scales from zero (§4.8).

---

## 4. Functional Requirements

### 4.1 App deployment

- **FR-1.1** An app is defined by: git URL, git credentials (optional), branch, app type (`streamlit`, `python` or `static`), subdomain slug, secrets, sharing settings, resource tier, plus type-specific fields: `streamlit` apps take a main file path and Python version; `python` apps take a start command, a health check path and a Python version (§4.3b); `static` apps take an optional build command and an output directory (§4.3a). The app type can't change after creation: a clone of the app (FR-1.7) can have another. The git URL can change: the app is rebuilt from the new repository (and unpinned, FR-1.6), its git credential is checked against the new URL, and its earlier builds, of another repository, can no longer be redeployed.
- **FR-1.2** The main file path is interpreted relative to the repository root. The app's working directory at runtime is the repository root.
- **FR-1.3** Deploys are asynchronous; the dashboard shows the state machine (§7.2) and streams build logs.
- **FR-1.4** Redeploying the same app replaces the running version with zero-config rollover (new pods must be Ready before old pods terminate).
- **FR-1.5** The platform retains the last N (default 5) built images per app to support one-click rollback.
- **FR-1.6** A rollback redeploys one of the app's last N succeeded builds of its current repository without rebuilding (its image, by digest), and a deploy can build a given commit instead of the branch head. Either pins the app to that commit: pushes and polling don't redeploy it (FR-2.1, FR-2.2), and a rebuild (a settings change) builds the pinned commit, until a deploy without a commit, or a change of branch or repository, unpins it. An image the registry no longer has ends the rollback in `DeployFailed`, saying so.
- **FR-1.7** An app can be cloned: a new app with its settings, secrets, storage size (an empty volume) and git credential, each overridable, including the app type; not its builds, pinned commit, webhook or data. Cloning needs the right to manage the source.
- **FR-1.8** Each build records what queued it (app creation, a manual deploy, a push webhook, the git poll, a settings change that rebuilds, or a change of branch or repository) and who, for a person's request, and its commit's subject line and author name (never the email), read by the build's clone step, kept on one line without control characters and with credentials redacted. Each app says which build it runs, its commit, and when that build was rolled out (a deploy or a rollback; restarts don't count): a failed or running build leaves them alone, so the dashboard can say what still serves. A rollback builds nothing and has no build to record.

### 4.2 Automatic redeploys

- **FR-2.1** Each app has a unique webhook endpoint (`POST /webhooks/apps/{id}/{token}`) accepting generic, GitHub, GitLab, and Gitea push payloads. A push to the tracked branch triggers a redeploy; pushes to other refs, other events, and a push of the commit the app already runs or is building are acknowledged and ignored. A body that isn't a git host's payload (a generic sender) always redeploys. A push received during a build schedules a redeploy once that build ends. Pushes to a pinned app (FR-1.6) are ignored. An optional per-app webhook secret makes the git host's signature mandatory (HMAC-SHA256 `X-Hub-Signature-256` / `X-Gitea-Signature`, or GitLab's `X-Gitlab-Token`). The app records its last delivery with a valid token (time, outcome — accepted, or why it was ignored or refused — and the pushed commit), so a misconfigured webhook shows before someone wonders why nothing deployed.
- **FR-2.2** As a fallback for git hosts that cannot deliver webhooks into the cluster, per-app polling can be enabled (configurable interval, default 10 min, platform-configurable minimum 1 min) comparing the remote branch head to the deployed commit. A pinned app (FR-1.6) is not polled. The app shows when it was last polled and, if the branch couldn't be read, why (credentials redacted).
- **FR-2.3** If the changed commit does not touch the dependency file (§4.3) or the Python version, the build reuses the cached dependency layer — only the code layer is rebuilt (fast path). Dependency changes trigger a full dependency install.
- **FR-2.4** Redeploy triggers are rate-limited per app (default: max 5 per minute); excess triggers are coalesced into one trailing redeploy.

### 4.3 Dependency resolution

- **FR-3.1** The platform searches for exactly one Python dependency file, first in the main file's directory, then in the repository root (`python` apps, which have no main file: the repository root only). Detection priority:
  1. `uv.lock` (with `pyproject.toml`)
  2. `requirements.txt`
  3. `pyproject.toml` (PEP 621 / poetry — installed via `uv pip install .` or exported deps)
  Only the first file found is used; others are ignored (a build-log warning lists ignored files).
- **FR-3.2** `Pipfile` and `environment.yml` (conda) are **not supported** in v1. If found and no supported file exists, the build fails with a clear message. If found alongside a supported file, a warning is logged.
- **FR-3.3** System packages: `packages.txt` (Debian package names, one per line; `#` comments and blank lines allowed), searched like the dependency file (FR-3.1; `streamlit` and `python` apps), is honoured when **every** package it lists is on the admin's allowlist (`builds.systemPackages.allowed`, empty by default). Otherwise the build fails and the log names the packages that are not allowed (and any word that is not a Debian package name: names are checked against Debian's syntax before they reach the Dockerfile or a shell). With an empty allowlist, `packages.txt` is ignored with a warning and the build proceeds. The packages are installed with `apt-get install --no-install-recommends` from the base image's Debian release, in a build stage of their own ahead of the dependency file and the code, so the layer depends only on the set of packages (FR-2.3); apt's package lists and downloads stay in cache mounts, out of the image. Builds reach Debian's mirrors through their internet egress, or through an admin-configured apt proxy or mirror. The final image still runs as non-root with a read-only root filesystem, and the vulnerability scan covers the installed packages.
- **FR-3.4** Installation uses `uv` (with pip-compatible resolution) into a virtualenv layered on the base image.
- **FR-3.5** Streamlit is preinstalled in the base image at a platform-pinned version; an app's dependency file may override it with its own pinned `streamlit==x.y.z`.
- **FR-3.6** Supported Python versions: the set of CPython minor versions currently receiving security updates (admin-configurable list; one base image per version). Default: latest supported.

### 4.3a Static site builds

- **FR-3a.1** `static` apps have no Python dependency resolution (§4.3 does not apply). With no `build_command` set, the app's `output_dir` (default the repository root) is served as-is.
- **FR-3a.2** If `build_command` is set, it requires a `package.json` at the repository root (npm-based builds only in v1 - Hugo/Jekyll/other generators are out of scope, extensible later) and runs in an isolated `node` build stage; the resulting `output_dir` is what gets served.
- **FR-3a.3** Static apps are served by a shared platform-maintained static-file-server base image (nginx), analogous to the Streamlit base image (§5.2), with the app's files layered on top at build time.
- **FR-3a.4** Static builds ignore the repository's `.dockerignore`: it is written for the repo's own Dockerfile, not the generated one, and could exclude the very `output_dir` being served (#296). The build step writes an Orbital-owned, pattern-free `Dockerfile.orbital.dockerignore`, which BuildKit uses instead of the root `.dockerignore`. Streamlit builds keep honouring `.dockerignore` (e.g. to keep local data or a `.venv` out of the image).

### 4.3b Python web apps

- **FR-3b.1** `python` apps (issue #361) run any Python package served over HTTP and websockets — Gradio, Dash, Panel, Shiny for Python, NiceGUI, FastAPI, Flask… They are built like `streamlit` apps: same dependency resolution (§4.3, from the repository root), `packages.txt` (FR-3.3), Python versions (FR-3.6) and base images (§5.2; the preinstalled Streamlit is unused and harmless).
- **FR-3b.2** `start_command` (required, at most 500 characters) starts the app, from the repository root. It is split into words like a shell would (`shlex`) and run **without a shell**: no pipes, redirections, `&&` or variable expansion — except `$PORT` / `${PORT}`, replaced by the platform's port. The control plane refuses a command it can't split (an unclosed quote), one with control characters (a newline), or one that starts with an option. The command becomes the image's `CMD`, as a JSON array (exec form): changing it rebuilds the app. Environment variables can be set with `env NAME=value command…`.
- **FR-3b.3** The app must listen on `$PORT` (set by the platform, today 8501) on all interfaces (`0.0.0.0`).
- **FR-3b.4** `health_path` (default `/`) is requested by the readiness and liveness probes: it must answer 2xx/3xx once the app is ready. Changing it restarts the app without a rebuild.
- **FR-3b.5** Streamlit-specific parts don't apply: no locked `config.toml` (§4.9). Secrets are mounted as TOML at `/etc/orbital/secrets.toml`, the path in `ORBITAL_SECRETS_FILE` (set when the app has secrets). Persistent storage (FR-5.7), hibernation, sharing and OIDC work as for Streamlit apps; the ingress keeps websockets open as long (§5.4).
- **FR-3b.6** Under `routing_mode=path`, the app's prefix is passed as `ORBITAL_BASE_PATH` and `SCRIPT_NAME` (which WSGI servers such as gunicorn honour); serving under a prefix depends on the framework and is best-effort (§9).

### 4.4 Secrets management

- **FR-4.1** Each `streamlit` and `python` app has a secrets blob in TOML format, edited in the dashboard (create/view/update), validated as TOML on save. `static` apps have no runtime process to consume secrets and reject them (422).
- **FR-4.2** Secrets are stored as a Kubernetes `Secret` and mounted into the app container at `<repo-root>/.streamlit/secrets.toml`, so `st.secrets` works exactly as it does locally; `python` apps get them at `/etc/orbital/secrets.toml`, named by `ORBITAL_SECRETS_FILE` (FR-3b.5).
- **FR-4.3** Secret updates do **not** require a rebuild. Saving secrets triggers a rolling restart of the app pods (propagation within ~1 minute).
- **FR-4.4** A `secrets.toml` committed to the repository is ignored (the mounted secret shadows it) and a build warning is emitted.
- **FR-4.5** Secrets are write/replace-visible only to the app's owner(s) and Admins; audit-logged on change.

### 4.5 App management

- **FR-5.1 Logs**: live-streaming runtime logs (stdout/stderr of the app container) in the dashboard; downloadable as a file; build logs retained per build.
- **FR-5.2 Reboot**: restarts the app's pods (clears memory and `st.cache_*` state) without rebuilding.
- **FR-5.3 Delete**: removes the app and all its Kubernetes resources, images (per retention policy), secrets, and analytics. An app's persistent volume (FR-5.7) is deleted with it, data included; the dashboard's delete confirmation says so.
- **FR-5.4 Favorites**: developers can pin apps to the top of their workspace list.
- **FR-5.5 Settings**: change branch, main file, Python version (triggers rebuild), subdomain slug (triggers ingress update), sharing, secrets, resource tier.
- **FR-5.6 Resource indicators**: the dashboard shows per-app memory/CPU usage vs. limits and flags apps that were OOM-killed or restarted.
- **FR-5.7 Persistent storage** (opt-in per Streamlit app, off platform-wide unless the admin enables it): an app may ask for a volume of its own (`storage_size`, e.g. `1Gi`, up to an admin-set maximum, on an admin-chosen StorageClass). It is mounted at `/data` and named in `ORBITAL_DATA_DIR`, and survives restarts, redeploys and hibernation. It can grow (when the StorageClass allows expansion; otherwise the app keeps its size and the activity feed says why) but never shrink. Adding or growing it restarts the app. Apps with storage redeploy with the `Recreate` strategy (a few seconds of downtime, §5.3). The Metrics tab shows its usage when the platform's Prometheus reports kubelet volume stats. Platform backups (the database) don't include volumes. Not offered to static apps.

### 4.6 Sharing & viewer access

- **FR-6.1** Each app is **public** (anyone with the URL) or **private** (OIDC login + allowlist). Default: private.
- **FR-6.2** Private-app allowlists contain email addresses and/or IdP group names. Matching is against the OIDC ID-token `email` (verified) and group claims.
- **FR-6.3** Owners manage the allowlist from the dashboard ("invite viewers"). Optionally, the platform sends an email notification with the app link (requires SMTP configuration; feature is disabled if SMTP is not configured).
- **FR-6.4** Public apps can be embedded in other sites (`?embed=true` supported as in upstream Streamlit); the platform does not block framing for public apps, and blocks it for private apps.
- **FR-6.5** No limit on the number of private apps.

### 4.7 Analytics

- **FR-7.1** Per app: total view count, unique viewers per day/week/month, last-visited timestamp.
- **FR-7.2** For private apps, the viewer list shows authenticated identities; public app viewers are counted anonymously (no cookies beyond the auth session; counting is based on ingress/proxy logs).
- **FR-7.3** Analytics are visible to the app's owner(s) and Admins.

### 4.8 Hibernation

- **FR-8.1** An app receiving no HTTP/websocket traffic for the hibernation timeout (default **12 h**, configurable per platform and per app up to a platform-configurable maximum, default 7 days; can be disabled per app) is scaled to zero replicas. State: `Sleeping`. Its persistent volume (FR-5.7), if any, is kept.
- **FR-8.2** Any incoming request wakes the app: the wake proxy returns an interstitial "This app is waking up" page (auto-refreshing), scales the Deployment to 1, and routes traffic once the pod is Ready. Target cold-start: < 30 s (image already on a node) / < 2 min (image pull needed).
- **FR-8.3** Waking does not require authentication beyond what the app's sharing mode requires.

### 4.9 Locked runtime configuration

- **FR-9.1** The platform mounts a `config.toml` that overrides app-supplied config for:
  - `client.showErrorDetails = false` (no tracebacks to viewers)
  - `server.enableXsrfProtection = true`
  - `server.enableCORS = true`
  - `server.headless = true`, `server.port`, `server.address` (platform-controlled)
  - `browser.gatherUsageStats = false` (self-hosted default is telemetry off)
- **FR-9.2** All other options from the repo's `.streamlit/config.toml` (repo root only) are honored — theming in particular.

---

## 5. Architecture

```mermaid
flowchart LR
    subgraph external [Outside cluster]
        Dev[Developer browser]
        Viewer[Viewer browser]
        Git[(Git hosts)]
        IdP[OIDC IdP]
    end

    subgraph cluster [Kubernetes cluster]
        subgraph platformns [namespace: orbital-platform]
            CP[Control plane API + Dashboard - FastAPI]
            DB[(PostgreSQL)]
            Reg[(Container registry)]
            WakeP[Wake proxy]
            HibCtl[Hibernation controller]
            AuthP[Auth proxy - oauth2-proxy]
        end
        subgraph buildns [namespace: streamlit-builds]
            BuildJob[Build Jobs - BuildKit]
        end
        subgraph appsns [namespace: streamlit-apps]
            App1[App deployment and service]
            App2[App deployment and service]
        end
        Ingress[Ingress controller - wildcard *.apps.domain]
    end

    Dev -->|manage apps| CP
    CP --> DB
    CP -->|create Jobs, Deployments, Services, Ingresses, Secrets| appsns
    CP --> BuildJob
    BuildJob -->|clone| Git
    BuildJob -->|push image| Reg
    App1 -->|image pull| Reg
    Git -->|push webhook| CP
    Viewer --> Ingress
    Ingress -->|private apps| AuthP
    AuthP --> IdP
    AuthP --> App1
    Ingress -->|public apps| App2
    Ingress -->|sleeping apps| WakeP
    HibCtl -->|scale to zero / one| appsns
    IdP --- Dev
```

### 5.1 Control plane (FastAPI, Python)

The single stateful brain of the platform.

- **REST API** (§8) consumed by the dashboard and by automation.
- **App registry** in PostgreSQL: apps, owners, builds, deploy history, allowlists, analytics aggregates, audit log.
- **Reconciler**: a background loop (Kubernetes Python client, `kubernetes` package) that drives each app from desired state (DB) to actual state (cluster objects), and watches pod/job status to update app state. The reconciler owns all Kubernetes writes; the API only mutates the DB.
- **Webhook receiver** and **git poller** (§4.2).
- **Log streamer**: server-sent events / websocket endpoint proxying `read_namespaced_pod_log(follow=True)` and build-job logs.
- **Dashboard**: server-rendered or SPA web UI served by the same FastAPI service. Screens: workspace (app list + favorites + states), deploy wizard, app detail (logs, analytics, settings, secrets editor, sharing, danger zone).

### 5.2 Build system

- **Base images**: one platform-maintained image per supported Python version (Debian-slim + CPython + `uv` + pinned Streamlit + a small curated set of common system libraries, e.g. `libgomp`, CA certs), plus one shared static-site base image (nginx, non-root, §4.3a). Admins choose the upstream images they are built on (e.g. hardened images from their own registry), and rebuild/update base images on their own cadence; the tag is pinned per app build for reproducibility.
- **Builder**: a Kubernetes `Job` per build in the `streamlit-builds` namespace running **BuildKit** (rootless) — chosen over Kaniko because BuildKit is actively maintained and has robust cache-mount support for pip/uv caches. The job:
  1. Clones the repo at the target commit (token/deploy-key from a build-scoped secret).
  2. Generates a Dockerfile from a platform template, branching on app type:
     - `streamlit`: detects the dependency file (§4.3) — `FROM base:pyX.Y` → allowed system packages from `packages.txt`, if any (`apt-get`, own stage, FR-3.3) → copy dependency file → `uv pip install` (cache mount) → copy app code → set entrypoint `streamlit run <main file>`.
     - `python`: the same, with the dependency file and `packages.txt` from the repository root, and the app's start command as `CMD` (a JSON array, `$PORT` replaced; FR-3b.2).
     - `static`: with a `build_command` — a `node` build stage runs it, then `FROM static-base` copies the build output; with no `build_command` — `FROM static-base` copies `output_dir` directly (§4.3a).
  3. Pushes the image to the internal registry, tagged `apps/<app-id>:<commit-sha>`.
- **Registry**: an in-cluster registry (e.g. `registry:2` or Harbor) or any registry the operator configures. Retention: keep the last N images per app (FR-1.5); a garbage-collection job prunes the rest.
- **Isolation**: build jobs run as non-root, with no cluster credentials beyond registry push and the app's read-only git credential; NetworkPolicy allows egress only to git hosts and the registry.

### 5.3 App runtime

Per app, in the shared `streamlit-apps` namespace (one namespace for all apps — simpler quota and NetworkPolicy management than namespace-per-app; per-pod isolation is enforced instead, see §9):

| Object | Purpose |
|---|---|
| `Deployment` (1 replica) | Runs the app image; `streamlit run <main file>` (python: the app's start command, with `PORT` set; static: nginx serving `output_dir`) |
| `Service` | ClusterIP for the pods |
| `Ingress` | `<slug>.<apps-domain>` → Service (or auth proxy for private apps) |
| `Secret` | The app's `secrets.toml` + git credential (`streamlit` and `python` apps) |
| `PersistentVolumeClaim` | `app-<id>`, ReadWriteOnce, labeled like the app's other objects, mounted at `/data` (FR-5.7; apps with storage only) |
| `ConfigMap` | Locked `config.toml` (§4.9, `streamlit` apps only) |
| `NetworkPolicy` | Default-deny between app pods (§9) |

- **Resources**: default tier `requests: 500m CPU / 1 GiB`, `limits: 1 CPU / 2 GiB`. Admins define tiers; developers pick from allowed tiers.
- **Replicas**: 1 by default (Streamlit sessions are sticky to a process; horizontal scaling requires session affinity and is a future-work item — v1 supports 1 replica per app).
- **Health**: readiness/liveness probes on Streamlit's `/_stcore/health` endpoint; `python` apps on their `health_path` (default `/`, FR-3b.4); static apps probe `/` (nginx has no equivalent healthcheck path).
- **Ephemeral storage**: apps get a writable ephemeral volume (`emptyDir`, size-limited, default 1 GiB); contents do not survive restarts or hibernation.
- **Persistent storage** (FR-5.7): the reconciler creates the app's claim before the Deployment that mounts it, grows it when `storage_size` grows, and deletes it with the app; the orphan sweep deletes claims whose app is gone, like the app's other objects. A ReadWriteOnce volume can't be shared by an old and a new pod, so these apps roll out with the `Recreate` strategy: the old pod stops before the new one starts (a few seconds of downtime per redeploy or restart). Other apps keep the rolling update with no downtime.

### 5.4 Ingress, routing, TLS

- Wildcard DNS `*.<apps-domain>` (e.g. `*.apps.example.com`) points at the ingress controller (NGINX Ingress or equivalent with websocket support — Streamlit, and most Python web frameworks, require long-lived websockets; proxy read timeouts set ≥ 1 h for `streamlit` and `python` apps).
- TLS via cert-manager with a wildcard certificate (DNS-01) — one cert covers all app subdomains; no per-app issuance latency.
- The dashboard lives at a dedicated host, e.g. `streamlit.<domain>`.

### 5.5 Authentication layer

- **Dashboard**: OIDC login (authorization-code flow) handled by the control plane; sessions in signed cookies.
- **Private apps**: an `oauth2-proxy` deployment (shared, multi-host) fronts private-app ingresses via auth-request annotations. After OIDC login, oauth2-proxy calls the control plane's authorization endpoint (`GET /authz?host=<slug>&email=…&groups=…`) which evaluates the app's allowlist. Decisions are cached briefly (60 s) so allowlist edits propagate quickly.
- **Public apps**: ingress routes directly to the app service; no auth.

### 5.6 Hibernation controller & wake proxy

- The **hibernation controller** (part of the control plane or a sidecar process) reads per-app last-activity timestamps. Activity is measured at the ingress/auth-proxy layer (access-log shipping or a lightweight traffic-mirroring counter) and covers websocket traffic. Measuring it never makes a public app depend on the control plane: the ingress mirrors public apps' requests to it and ignores the mirror's answer and failures, so they keep serving while the control plane is down (e.g. restarting for an upgrade). Private apps' activity is recorded by their authorization check, which needs the control plane anyway. Apps idle past their timeout are scaled to 0 and their ingress is repointed at the wake proxy; state → `Sleeping`.
- The **wake proxy** serves the interstitial page, asks the control plane to scale the app to 1, polls readiness, then the control plane repoints the ingress back at the app service. Requests arriving during wake-up get the interstitial (auto-refresh every 2 s).

---

## 6. App State Machine

```mermaid
stateDiagram-v2
    [*] --> Created: app registered
    Created --> Building: build job started
    Building --> Deploying: image pushed
    Building --> BuildFailed: build error
    BuildFailed --> Building: retry / new push
    Deploying --> Running: pods Ready
    Deploying --> DeployFailed: crash loop / image pull error
    Deploying --> Building: redeploy triggered
    DeployFailed --> Building: new push / retry
    DeployFailed --> Deploying: reboot / secrets changed / rollback
    Running --> Building: redeploy triggered
    Running --> Deploying: reboot / secrets changed / routing change / rollback
    Running --> Sleeping: idle > timeout
    Sleeping --> Deploying: wake request / rollback
    BuildFailed --> Deploying: rollback
    Sleeping --> Building: redeploy triggered
    Created --> BuildFailed: branch can't be resolved
    Running --> BuildFailed: redeploy, branch can't be resolved
    Sleeping --> BuildFailed: redeploy, branch can't be resolved
    Deploying --> BuildFailed: redeploy, branch can't be resolved
    DeployFailed --> BuildFailed: redeploy, branch can't be resolved
    Created --> Deleting: delete requested
    Building --> Deleting: delete requested
    BuildFailed --> Deleting: delete requested
    Deploying --> Deleting: delete requested
    DeployFailed --> Deleting: delete requested
    Running --> Deleting: delete requested
    Sleeping --> Deleting: delete requested
    Deleting --> [*]
```

A reboot or a secrets change restarts the current image in place (`Deploying`,
no rebuild); a redeploy always builds. An app that goes to sleep before a
requested reboot runs drops the reboot: waking it starts fresh pods anyway. A rollback deploys an earlier build's
image (`Deploying`, no rebuild), from any state but `Building`, and pins the
app to that build's commit until the next deploy (FR-1.6). `Deleting` is final: nothing moves an
app out of it except the delete completing. Every transition the reconciler
and API make is checked against this diagram by `tests/test_reconciler_model.py`.

Naming/labeling conventions: all per-app objects are named `app-<app-id>` and labeled `app.orbital.io/id=<app-id>`, `app.orbital.io/managed-by=control-plane`. The reconciler only touches objects carrying the managed-by label.

---

## 7. API Surface (v1)

All endpoints under `/api/v1`, authenticated by dashboard session or personal API token. OpenAPI schema published by FastAPI.

| Method & path | Purpose |
|---|---|
| `POST /apps` | Create app (git URL, branch, main file, slug, python version, …) |
| `GET /apps` / `GET /apps/{id}` | List / get apps (with state, URL, last deploy) |
| `PATCH /apps/{id}` | Update settings (branch, main file, slug, tier, sharing, `storage_size`…) |
| `DELETE /apps/{id}` | Delete app and all resources |
| `POST /apps/{id}/deploy` | Trigger redeploy (optional `commit`) |
| `POST /apps/{id}/reboot` | Restart pods without rebuild |
| `POST /apps/{id}/rollback` | Redeploy a previous retained image (`build_id`) |
| `GET /apps/{id}/logs?follow=true` | Stream runtime logs (SSE) |
| `GET /apps/{id}/metrics` | CPU/memory usage series vs. limits (FR-5.6; needs metrics-server), and the persistent volume's usage (FR-5.7; needs Prometheus) |
| `GET /apps/{id}/builds` / `GET /builds/{id}/logs` | Build history / build logs |
| `GET /apps/{id}/secrets` / `PUT /apps/{id}/secrets` | Read / replace secrets TOML |
| `GET /git-credentials` / `POST /git-credentials` / `DELETE /git-credentials/{id}` | List (never the secret) / create / delete credentials for private repositories (§8); apps reference one by `git_credential_id` |
| `GET /apps/{id}/viewers` / `PUT /apps/{id}/viewers` | Manage private-app allowlist |
| `GET /apps/{id}/analytics` | View counts, unique viewers, last visited |
| `POST /webhooks/apps/{id}/{token}` | Git push webhook (unauthenticated; token in path + optional HMAC) |
| `POST /apps/{id}/webhook-secret` / `DELETE /apps/{id}/webhook-secret` | Generate (shown once) / remove the webhook secret |
| `GET /authz` | Internal: allowlist decision for auth proxy |
| `GET /platform/config` | Supported Python versions, tiers, domains (admin: PATCH) |

---

## 8. Security Considerations

App code is **untrusted**. Controls, in the app runtime:

- **Pod hardening**: `runAsNonRoot`, no privilege escalation, all capabilities dropped, seccomp `RuntimeDefault`, read-only root filesystem (writable `emptyDir` mounts for `/tmp`, repo dir, uv cache).
- **No cluster access**: `automountServiceAccountToken: false`; a dedicated no-permission ServiceAccount.
- **NetworkPolicy**: app pods — default deny; egress allowed to the internet (apps legitimately call external APIs) but **denied** to cluster-internal CIDRs (control plane, DB, registry, kubelet, cloud metadata endpoints e.g. `169.254.169.254`); ingress only from the ingress controller / auth proxy.
- **Quotas**: per-pod CPU/memory limits (tier), `emptyDir` size limits, a maximum persistent volume size per app, `ResourceQuota` (including the number and total size of volumes) + `LimitRange` on the apps namespace, PID limits.
- **Optional stronger sandboxing**: the spec recommends noting gVisor (`RuntimeClass: gvisor`) or Kata Containers as an admin opt-in for hostile-tenant scenarios; not required for v1 trusted-organization use.
- **Secrets**: app secrets are only mounted into that app's pods; API access restricted to owners/admins; audit log on read-of-value and write.
- **Git credentials** for private repos (an HTTPS token or an SSH deploy key; scoped to one app, to an owner group, or platform-wide by admins): encrypted at rest like app secrets and write-only through the API. A build gets its app's credential in a build-scoped Kubernetes Secret mounted only into the clone step (never BuildKit or the app's pods), deleted when the build ends; the control plane's own `git ls-remote` (access test on attach, commit lookup, polling) gets it through files read by `GIT_ASKPASS` / `GIT_SSH_COMMAND`, never in the URL or a command line. A credential is only sent to its own host (tokens over HTTPS only; SSH host keys pinned by the credential's `known_hosts`), and is redacted from build logs and app errors.
- **Build isolation**: rootless BuildKit, no shared daemon, per-build ephemeral workspace, egress restricted (§5.2). A static app's `build_command` runs as an ordinary shell command inside this same isolated build job — the same trust boundary as `uv pip install`/dependency resolution for `streamlit` apps, not a new privilege crossing. So do allowed system packages (FR-3.3): their install scripts run in the same build sandbox, and the Admin vouches for each package by allowing it; app pods cannot gain privileges from what they install (no privilege escalation, non-root, read-only root filesystem).
- **Platform**: XSRF on for apps (locked config), CSRF protection on the dashboard, webhook endpoints validated by per-app token and optional provider HMAC signature.

---

## 9. Constraints & Limitations (platform "Status" page)

- Only pip/uv-installable **Python** packages, plus the Debian packages the Admin allows (`packages.txt`, FR-3.3); with no allowlist (the default), `packages.txt` is ignored with a warning.
- Exactly one dependency file per app; detection order as in §4.3. `Pipfile`/conda unsupported.
- Supported Python versions: security-supported CPython only, as configured by the Admin.
- One replica per app; no horizontal scaling of a single app in v1.
- Files written by the app do not survive restarts or hibernation, except in its persistent volume (`$ORBITAL_DATA_DIR`), where the platform offers one (FR-5.7). A volume can grow but never shrink, isn't backed up by the platform, and is deleted with its app; apps with one redeploy with a few seconds of downtime.
- Locked config values (§4.9) override the repo's `config.toml`.
- Redeploy triggers rate-limited to 5/min per app.
- Only one `.streamlit/config.toml` (repo root) is honored (`streamlit` apps only).
- Python web apps (§4.3b): the start command runs without a shell, from the repository root, and the dependency file is looked for at the root only; the app must listen on `$PORT`. Under `routing_mode=path`, the prefix is passed as `ORBITAL_BASE_PATH` and `SCRIPT_NAME`, but a framework that can't serve under a prefix breaks there (best-effort, like static SPAs). Subdomain routing is unaffected.
- Static apps: npm-based builds only in v1 (§4.3a); no runtime secrets. Under `routing_mode=path`, static apps have no equivalent of Streamlit's base-path env var, so serving under a `/prefix` is best-effort — plain multi-page HTML works, but a built SPA bundle with absolute root-relative asset paths may break unless the build itself is configured for that prefix. Subdomain routing is unaffected.

---

## 10. Out of Scope / Future Work

- Conda (`environment.yml`) and `Pipfile` support.
- Admin-maintained base image variants (e.g. `py3.12-ocr`, `py3.12-geo`) selectable per app, alongside the system-package allowlist (FR-3.3); a slimmer base image without Streamlit for `python` apps.
- A working directory for `python` apps in a subdirectory of a monorepo (today: the repository root; `--app-dir`-style flags work around it).
- Horizontal scaling of a single app (requires websocket session affinity).
- In-browser editing / dev containers.
- Deep GitHub App integration (repo picker, status checks on PRs, preview deploys per PR).
- Backups and snapshots of app volumes from the platform (FR-5.7; admins use their storage's volume snapshots), and shrinking a volume.
- App gallery and public developer profiles.
- Multi-cluster / multi-region.
