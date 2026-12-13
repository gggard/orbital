# Orbital — Administrator Manual

Audience: platform operators (members of `auth.console.adminGroups`).

## 1. Architecture at a glance

```
console (Next.js) ──proxy──> control plane (FastAPI + reconciler) ──> Kubernetes
                                     │                                  ├── streamlit-apps:   per app Deployment/Service/Ingress/Secret
                                     └── registry (app images)          └── streamlit-builds: BuildKit build Jobs
```

- The **reconciler** inside the control plane is the only component that
  writes to Kubernetes. It drives each app through
  `created → building → deploying → running` (§6 of [SPEC.md](../SPEC.md)).
- Each deploy builds an **immutable image** per app from a shared base image;
  app pods are hardened (non-root, read-only rootfs, no service-account
  token, dropped capabilities).

## 2. Roles and access control

RBAC is group-based, resolved from the OIDC `groups` claim at login:

| Role | Granted by | Rights |
|---|---|---|
| **admin** | `auth.console.adminGroups` | sees and manages every app; may set any `owner_groups` |
| **creator** | `auth.console.creatorGroups` | creates apps; manages apps whose `owner_groups` intersect their groups |
| **viewer** | `auth.console.viewerGroups` | read-only (overview, logs, builds) on apps shared with their groups |

Users in none of these groups cannot use the console at all. Changes to a
user's groups take effect at their next login.

### API permissions

The tables below are the platform's **authoritative access policy**: exactly
what each kind of caller may do through the management API (and so through
the console and the `orbital` CLI, which use it). They are generated from
[`src/orbital/access.py`](../src/orbital/access.py), and the test suite calls
every operation as every kind of caller to verify the implementation matches
them (`tests/test_authz_matrix.py`). Personal API tokens carry the groups of
the user who created them, so they get the same access.

<!-- BEGIN GENERATED ACCESS POLICY: edit src/orbital/access.py, run `make access-doc` -->

#### Access levels

What each kind of caller gets, for an app owned by `owner_groups`. ✅ = the request reaches the operation (which may still refuse it for business reasons, e.g. 409); otherwise the HTTP status. Apps you can't see answer 404, so their existence doesn't leak.

| Level | Anonymous (no session or token) | Signed in, groups map to no role | Creator, not in the app's `owner_groups` | Viewer in the app's `owner_groups` | Creator in the app's `owner_groups` | Admin |
|---|---|---|---|---|---|---|
| **authenticated**: Any signed-in user with a role | 401 | 403 | ✅ | ✅ | ✅ | ✅ |
| **creator**: Creators and admins | 401 | 403 | ✅ | 403 | ✅ | ✅ |
| **visible**: Members of the app's `owner_groups` (any role), and admins | 401 | 403 | 404 (hidden) | ✅ | ✅ | ✅ |
| **managed**: Creators in the app's `owner_groups`, and admins | 401 | 403 | 404 (hidden) | 403 | ✅ | ✅ |
| **admin**: Admins only | 401 | 403 | 403 | 403 | 403 | ✅ |

**own_token**: Only the user who created the token; anyone else, admins included, gets 404. **public**: No console authentication (see each operation's note).

#### Operations

| Operation | Level | Notes |
|---|---|---|
| `GET /api/v1/me` | authenticated | your identity and role |
| `GET /api/v1/groups` | authenticated | group directory for pickers |
| `GET /api/v1/platform` | authenticated | what the platform offers apps |
| `GET /api/v1/me/tokens` | authenticated | lists only your tokens |
| `POST /api/v1/me/tokens` | authenticated | token gets your current groups |
| `GET /api/v1/apps` | authenticated | lists only apps you can see |
| `GET /api/v1/tags` | authenticated | tags of apps you can see |
| `GET /api/v1/git-credentials` | authenticated | lists only credentials you can see (platform-wide, your groups', your apps'), never their secret |
| `POST /api/v1/apps` | creator | non-admins must keep one of their groups in `owner_groups`; a `git_credential_id` must be one you may use |
| `POST /api/v1/git-credentials` | creator | group credentials must include one of your groups; platform-wide ones: admins only |
| `POST /api/v1/repos/inspect` | creator | whoever may create apps; contacts the git host (rate limited per user); a `git_credential_id` must be one you may give an app, or your app's own |
| `GET /api/v1/apps/{app_id}` | visible |  |
| `POST /api/v1/apps/{app_id}/wake` | visible | anyone who can open the app may wake it (SPEC FR-8.3) |
| `GET /api/v1/apps/{app_id}/builds` | visible |  |
| `GET /api/v1/apps/{app_id}/builds/{build_id}/logs` | visible |  |
| `GET /api/v1/apps/{app_id}/logs` | visible |  |
| `GET /api/v1/apps/{app_id}/metrics` | visible |  |
| `GET /api/v1/apps/{app_id}/analytics` | visible |  |
| `GET /api/v1/apps/{app_id}/scans` | visible |  |
| `GET /api/v1/apps/{app_id}/scans/{scan_id}/vulnerabilities` | visible |  |
| `PATCH /api/v1/apps/{app_id}` | managed | making an app public may be restricted to `publicSharingGroups`; only admins may transfer ownership away from their groups; a `git_credential_id` must be one you may use |
| `POST /api/v1/apps/{app_id}/clone` | managed | managing the source (its secrets are copied) and the creator role; the clone follows the rules of `POST /apps` |
| `DELETE /api/v1/apps/{app_id}` | managed |  |
| `POST /api/v1/apps/{app_id}/deploy` | managed |  |
| `POST /api/v1/apps/{app_id}/reboot` | managed |  |
| `POST /api/v1/apps/{app_id}/rollback` | managed |  |
| `GET /api/v1/apps/{app_id}/secrets` | managed | viewers never see secrets |
| `PUT /api/v1/apps/{app_id}/secrets` | managed |  |
| `POST /api/v1/apps/{app_id}/webhook-secret` | managed | the new secret is shown once, in this response |
| `DELETE /api/v1/apps/{app_id}/webhook-secret` | managed |  |
| `POST /api/v1/apps/{app_id}/scan` | managed |  |
| `DELETE /api/v1/git-credentials/{credential_id}` | managed | relative to the credential's `owner_groups` (an app's credential: its app's); platform-wide ones: admins only; 409 while an app uses it |
| `GET /api/v1/admin/overview` | admin |  |
| `GET /api/v1/admin/activity` | admin |  |
| `GET /api/v1/admin/scans` | admin |  |
| `GET /api/v1/admin/scans/{scan_id}/vulnerabilities` | admin |  |
| `GET /api/v1/admin/logs` | admin |  |
| `DELETE /api/v1/me/tokens/{token_id}` | own_token |  |
| `GET /` | public | console landing page |
| `GET /healthz` | public | liveness probe |
| `GET /metrics` | public | Prometheus metrics, not proxied by the console |
| `GET /api/auth/login` | public | starts the OIDC login |
| `GET /api/auth/callback` | public | OIDC redirect target |
| `GET /api/auth/logout` | public | ends the session |
| `GET /authz/{app_id}` | public | nginx auth_request for app *viewers*: checks the oauth2-proxy session against the app's `allowed_groups` |
| `GET /activity/{app_id}` | public | public apps' activity, mirrored by the ingress; always 200 |
| `POST /activity/{app_id}` | public | public apps' activity, mirrored by the ingress; always 200 |
| `POST /webhooks/apps/{app_id}/{token}` | public | git push webhook; authenticated by the secret token in the path, and by the git host's signature when the app has a webhook secret |

<!-- END GENERATED ACCESS POLICY -->

**Ownership.** Every app has `owner_groups` (default: creator's groups).
Non-owners don't see the app (API returns 404). Owners can add/remove
co-owner groups but must keep one of their own; **full transfers and
admin-only apps are admin actions** (console: app → Sharing → Ownership).

**App viewer access** is separate from console access: public apps are open
to the internet; private apps require OIDC login through oauth2-proxy and a
match against the app's `allowed_groups`.

**Group directory (picker suggestions).** The group pickers in the console
(viewer access, ownership, new-app dialog) suggest a directory of known
groups. It always contains the role-config groups above; extend it with:

- `auth.console.knownGroups` (`ORBITAL_KNOWN_GROUPS`) — a static list, works with
  any IdP;
- `auth.console.groupsFromKeycloak` (`ORBITAL_GROUPS_FROM_KEYCLOAK`) — list the
  Keycloak realm's groups live (cached 60 s, subgroups flattened). The OIDC
  client must have **service accounts enabled** and its service account
  granted the `query-groups` and `view-users` roles of the realm's
  `realm-management` client. If the lookup fails, the console silently falls
  back to the configured lists. The demo realm in `deploy/auth/` ships with
  this pre-configured.

The directory is advisory: pickers still accept free-typed group names, and
authorization always evaluates the OIDC `groups` claim at request time.

**Restricting public sharing.** By default anyone who can manage an app may
make it public. Set `auth.console.publicSharingGroups`
(`ORBITAL_PUBLIC_SHARING_GROUPS`) to limit that right to specific groups — other
users can then only deploy private apps (the console greys out the Public
switch; the API rejects the transition with 403). Admins are always allowed.
Already-public apps stay public until someone flips them; the policy gates
the private→public transition.

## 3. Routine operations

### Monitoring apps

- Console home shows every app (admins see all) with live states, owner
  groups and CPU/memory (cards and table both), and lets you filter by
  name, repository, tag, state or owner — built for fleets in the hundreds,
  not just a handful of apps. Failed and in-progress apps come first, under
  *Needs attention*: a failed one with its error, what still serves, its
  build log and *Redeploy*. The filters, sort and view are kept in the
  page's URL. The card/table view toggle in the header switches to a table
  (slug, state, owner groups, CPU, memory, deployed); for admins this is
  fleet-wide (every app, backed by `GET /api/v1/admin/overview`) and the
  page's subtitle gives the fleet's total
  CPU/memory consumption (latest **metrics-server** samples, same source as
  the per-app Metrics tab; a plain sum, not measured against a platform
  total — apps have per-app limits, not a shared pool). Other roles see the
  same cards/table scoped to their own apps, with CPU/memory blank (no bulk
  metrics endpoint outside the admin role).
- The **Metrics** tab on each app charts CPU and memory usage against the
  platform limits (sampled from **metrics-server** every 15 s, last ~30 min
  kept in memory — history resets when the control plane restarts). If the
  cluster has no metrics-server, the tab reports "no metrics" and everything
  else works normally. For apps with [persistent storage](#persistent-storage),
  a Storage stat shows the volume's usage, from Prometheus.
- Admins also get an **Admin** page (the shield icon in the top bar,
  `/admin` in the console): a live tail of the control plane's in-memory log
  buffer (reconciler + API), for a namespace-level view without shelling
  into the cluster. Same in-memory/per-replica caveat as the Metrics tab and
  the fleet overview: history resets on restart, and with
  `controlPlane.replicas > 1` (only possible with `database.url` set) each
  replica only reflects what it has seen itself.
- Cluster level:
  ```bash
  kubectl -n streamlit-apps get deploy,pods       # runtime health
  kubectl -n streamlit-builds get jobs,pods        # builds in flight
  kubectl -n orbital-platform logs deploy/orbital-control-plane
  ```

### Monitoring the platform with Prometheus and Grafana

The control plane serves Prometheus metrics at `/metrics` on port 8000, and
the internal registry's gateway on port 9102. The chart can also add what
the [Prometheus Operator](https://prometheus-operator.dev/) and Grafana pick
up: ServiceMonitors, alerting rules and a dashboard.

![Orbital's Grafana dashboard: apps by state, builds, wait times](images/monitoring-grafana-overview.png)

**Turning it on.** With [kube-prometheus-stack](https://github.com/prometheus-community/helm-charts/tree/main/charts/kube-prometheus-stack)
installed as release `kps` in namespace `monitoring`:

```yaml
monitoring:
  scrapeFrom:            # lets Prometheus through the control plane's NetworkPolicy
    namespaceSelector:
      matchLabels: {kubernetes.io/metadata.name: monitoring}
  serviceMonitor:
    enabled: true
    labels: {release: kps}   # what your Prometheus's serviceMonitorSelector matches
  prometheusRule:
    enabled: true
    labels: {release: kps}   # likewise its ruleSelector
  grafanaDashboard:
    enabled: true
    namespace: monitoring    # where Grafana's dashboard sidecar looks
```

Install kube-prometheus-stack first: the ServiceMonitor and PrometheusRule
kinds come with it. Without the Prometheus Operator, scrape the control-plane
Service's port `http` and the registry Service's port `metrics` at
`/metrics`, load the alerting rules from the rendered PrometheusRule (`helm
template ... --show-only templates/monitoring.yaml`), and import
`deploy/chart/orbital/files/grafana-dashboard.json` into Grafana.

**The metrics.**

| Metric | What |
|---|---|
| `orbital_apps{state, app_type}` | apps by state (SPEC §6) and type (`streamlit`, `python`, `static`) |
| `orbital_app_state{app, app_type, state}` | 1 per app, labelled with its state |
| `orbital_builds_in_progress` | builds pending or running |
| `orbital_build_duration_seconds{app_type, outcome}` | histogram: builds from start to image pushed, `outcome` `succeeded` or `failed` |
| `orbital_rollout_duration_seconds{kind, outcome}` | histogram: time until an app runs after its build (`kind="deploy"`), a reboot or new secrets (`restart`), a rollback to an earlier build (`rollback`), or a visitor's request to wake it (`wake`: what that visitor waits); `outcome="failed"` when it ended in `deploy_failed` |
| `orbital_app_vulnerabilities{app, severity}` | findings of each app's latest successful image scan |
| `orbital_reconciler_leader` | 1 on the replica that runs the reconciler |
| `orbital_reconciler_tick_duration_seconds` | histogram: the reconciler's passes over every app |
| `orbital_reconciler_last_tick_timestamp_seconds` | when the reconciler last finished a pass |
| `orbital_reconciler_step_errors_total{app}` | failed reconciler steps (the app's `error` says why) |
| `orbital_http_requests_total{method, route, status}`, `orbital_http_request_duration_seconds{method, route}` | API requests by route template (`/api/v1/apps/{app_id}`, not the app's id) |
| `orbital_network_policy_status{status}`, `orbital_tenant_isolation_enforced` | the [NetworkPolicy check](#network-policies) |
| `orbital_registry_requests_total{verdict, principal, action}` | the registry gateway's verdicts: `allowed`, `unauthenticated` (401) or `forbidden` (403), by credential (`build`, `puller`, `admin`, `none`) and action (`pull`, `push`, `delete`) ([Registry access](#registry-access)) |
| `orbital_info{version}`, `process_*`, `python_*` | version, and the control plane's CPU, memory and runtime |

The counters and histograms count what one process saw since it started.
Only the replica that runs the reconciler records builds, rollouts and
passes, and a rollout under way when the reconciler moves to another replica
isn't timed. The app, scan and NetworkPolicy metrics come from the database,
so every replica reports the same values: the dashboard and the alerts take
`max` across replicas.

**The alerts.**

| Alert | Fires when | Severity |
|---|---|---|
| `OrbitalControlPlaneDown` | no control-plane replica answers Prometheus for 5 min | critical |
| `OrbitalReconcilerStalled` | no reconciler pass for 5 min | critical |
| `OrbitalNoReconcilerLeader` | no replica runs the reconciler for 5 min | critical |
| `OrbitalTenantIsolationNotEnforced` | the NetworkPolicy check finds policies ignored or disabled | critical |
| `OrbitalAppDeployFailed` | an app stays in `deploy_failed` for 10 min (one alert per app) | warning |
| `OrbitalBuildsFailing` | at least 3 builds failed in the last hour, and more than half (`monitoring.prometheusRule.buildFailureRatio`) | warning |
| `OrbitalSlowWakes` | the 90th percentile of the wake wait exceeds 60 s (`slowWakeSeconds`) over 30 min | warning |
| `OrbitalCriticalVulnerabilities` | an app's latest scan has critical findings, for an hour | warning |
| `OrbitalApiErrors` | over 5% of API requests fail with a 5xx for 10 min | warning |
| `OrbitalBuildDeniedByRegistry` | the registry gateway refused a build's request (it reached outside its own app) | warning |

![The alerting rules in Prometheus](images/monitoring-prometheus-alerts.png)

**The dashboard** ("Orbital", in Grafana's "Orbital" folder) shows, for the
namespace you pick:

- the platform: apps running, sleeping and failed, builds in progress,
  whether tenant isolation is enforced, and the time since the last
  reconciler pass;
- how long users wait: build duration, deploy time and the wake wait
  (median and 90th percentile);
- the control plane: API requests and latency, reconciler passes and step
  errors, memory and CPU per replica, and the registry gateway's verdicts;
- the apps needing attention: failed apps, and vulnerabilities by app.

![The whole dashboard](images/monitoring-grafana-dashboard.png)

**Who can read the metrics.** `/metrics` has no authentication, like
`/healthz`, and it names apps and counts their vulnerabilities. It stays in
the cluster: the console doesn't forward it, an app's address never serves
it, and the control plane's NetworkPolicy admits only the console, the
ingress controller and `monitoring.scrapeFrom`. Where NetworkPolicies aren't
enforced, though, any pod in the cluster can read it (as the
`OrbitalTenantIsolationNotEnforced` alert tells you). The gateway's metrics
are counts only.

To try a dashboard or alert change without a cluster,
`e2e/monitoring_demo.py` runs the whole chain locally (docs/DEVELOPMENT.md,
"Documentation screenshots").

### Python versions & base images

Supported versions come from `baseImages.pythonVersions`. To add one:

1. Add it to the list and `helm upgrade` — the post-install job builds and
   pushes `streamlit-base:py<version>`.
2. The base image pins the platform's default Streamlit version; apps can
   override Streamlit in their own requirements.

Python web apps (`app_type=python`: Gradio, Dash, FastAPI…, SPEC §4.3b)
use the same `streamlit-base:py<version>` images: their own dependencies go
on top, and the preinstalled Streamlit is simply unused. There's no other
image to build, pull or scan.

To refresh base images (e.g. for security updates), just `helm upgrade` —
the build job re-runs. Apps pick the new base at their next rebuild
(push or **Redeploy**).

Static-site apps (`app_type=static`) share a single base image
(`baseImages.staticTag`, default `static-base:latest`) — nginx, non-root,
built from `deploy/base-image/static/`. It's controlled by
`baseImages.buildStatic` (default `true`) and rebuilt the same way as the
Python base images. Its bundled `nginx.conf` listens on `ORBITAL_APP_PORT`
(default `8501`) — if you change that setting, rebuild the static base image
to match, or static apps will fail their readiness probe.

The npm build stage of a static app with a `build_command` runs on
`builds.nodeImage` (`ORBITAL_NODE_IMAGE`, default `node:24-alpine`).

### Choosing the upstream images

The base images are built on public images by default. To build them on
hardened images instead (Docker Hardened Images, Chainguard, or the images
your organization approves), or to pull everything from your own registry
when builds can't reach Docker Hub, set:

| Value | Default | Built into |
|---|---|---|
| `baseImages.pythonFrom` | `python:{version}-slim-bookworm` | `streamlit-base:py<version>`, once for each of `baseImages.pythonVersions`: `{version}` becomes the version |
| `baseImages.staticFrom` | `nginx:1.30-alpine` | `static-base` (`baseImages.staticTag`) |
| `builds.nodeImage` | `node:24-alpine` | not a base image: the build stage of static apps with a `build_command` |

```yaml
baseImages:
  pythonFrom: registry.example.com/hardened/python:{version}-dev
  staticFrom: registry.example.com/hardened/nginx:1.30
builds:
  nodeImage: registry.example.com/hardened/node:24-dev
```

Each value is an image reference (`registry[:port]/path:tag`, optionally
`@sha256:<digest>`); the chart and the control plane refuse anything else.
Pin a digest for base images that only change when you change it. The
change takes effect at the next `helm upgrade`, which rebuilds the base
images; apps pick them up at their next build.

What each image must provide:

- **Python** (`pythonFrom`): that Python version as `python`, with `pip`, and
  a POSIX shell; glibc-based (Debian, Ubuntu, Wolfi…), since the base image
  installs Streamlit and uv from wheels only and most packages have no musl
  (Alpine) wheels. The base image runs its installs as root and leaves the
  user as root, whatever the upstream's default user, because each app's
  build installs its dependencies before switching to uid 1000. For
  [system packages](#system-packages) the image must be Debian-based, with
  `apt-get`: a "dev" or "builder" variant of a hardened image, not its
  distroless runtime.
- **Static** (`staticFrom`): nginx on `PATH`, `/etc/nginx/mime.types` and
  `/usr/share/nginx/html`. Nothing else: the static base image has no `RUN`
  step and starts nginx without a shell or entrypoint script, so a
  distroless nginx image works.
- **Node.js** (`nodeImage`): `npm` and a shell, as for `node:24-alpine`. It
  runs the app's build only; nothing from it reaches the app's image but the
  build output and the npm manifest (for the vulnerability scan).

Either way, app pods run as uid 1000 on a read-only root filesystem with no
service-account token, and the periodic vulnerability scans (Trivy)
report what the images contain.

### System packages

Many Python packages need a system library or tool (graphviz, poppler-utils
for pdf2image, tesseract-ocr, libgl1 for OpenCV, fonts, ffmpeg). Apps list
the Debian packages they need in a `packages.txt`, as on Streamlit Community
Cloud ([USER.md](USER.md#system-packages)), and you decide which ones they
may install (issue #362):

```yaml
builds:
  systemPackages:
    allowed: [graphviz, poppler-utils, tesseract-ocr, libgl1, fonts-dejavu-core]
```

(`ORBITAL_SYSTEM_PACKAGES_ALLOWED`, a JSON list.) Empty, the default, keeps
the base images as the only system packages: `packages.txt` is ignored with
a warning. Otherwise a build whose `packages.txt` lists only allowed packages
installs them; one that lists anything else fails, naming the packages that
aren't allowed and listing those that are, so the app's developer can drop
them or ask you. Names only, checked against Debian's syntax by the chart,
the control plane at startup, and the build for each `packages.txt`, before
they reach the generated Dockerfile.

How they're installed: `apt-get install --no-install-recommends`, from the
base image's own Debian release and apt sources (bookworm for the default
base images), in a build stage of its own ahead of the app's Python
dependencies. apt's package lists and downloads stay in BuildKit cache
mounts, outside the image. The app image still runs as uid 1000 on a
read-only root filesystem, and the vulnerability scan covers the installed
packages, so what you allow shows up in the apps' vulnerability reports.

Choosing what to allow:

- Each package's install scripts run as root inside the build (the same
  sandbox as `uv pip install` of the app's dependencies), and its files end
  up in the app's image: allow packages from Debian's own archive that you'd
  install on a server yourself. App pods can't gain privileges from them
  (no privilege escalation, so setuid binaries don't help).
- Recommended packages are left out: allow the ones apps actually need too
  (e.g. a font package next to `graphviz`).
- A name must exist in every base image's release. If you add a base image
  on another Debian release, check the allowlist against it.
- An allowlist is a list of names: it allows those packages whatever they
  depend on. Allowing a metapackage allows its dependencies.

**Network.** Builds reach Debian's mirrors (`deb.debian.org`) over the
internet, which the builds NetworkPolicy allows. Without that egress, point
apt at a proxy or a mirror:

```yaml
builds:
  systemPackages:
    # apt's HTTP and HTTPS requests go through this proxy (e.g. apt-cacher-ng, squid)
    aptProxy: http://apt-cacher-ng.infra.svc.cluster.local:3142
    # replaces http://deb.debian.org in the base image's apt sources: it must serve
    # /debian and /debian-security below it, as deb.debian.org does (e.g. an
    # Artifactory or Nexus remote of the whole host)
    aptMirror: https://artifactory.example.com/artifactory/deb.debian.org
networkPolicy:
  builds:
    # the builds' internet rule excludes privateCidrs: allow an in-cluster proxy
    egress:
      - namespaceSelector:
          matchLabels: {kubernetes.io/metadata.name: infra}
        podSelector:
          matchLabels: {app: apt-cacher-ng}
```

(`ORBITAL_APT_PROXY`, `ORBITAL_APT_MIRROR`.) Both are plain `http://` or
`https://` URLs, without credentials, a query or a fragment: they are written
into the generated Dockerfile, which every build log shows. A proxy or
mirror that needs credentials isn't supported; restrict it by network
instead. `networkPolicy.builds.egress` takes NetworkPolicy peers
(`ipBlock`, `namespaceSelector`, `podSelector`) for build pods only.

### Routing modes

Apps are routed by **subdomain** (`<slug>.<apps-domain>`, needs wildcard DNS)
or by **path** (`<apps-domain>/app/<slug>`, one host — for environments
without wildcard DNS). Set `apps.routing` (`ORBITAL_ROUTING_MODE`) and optionally
`apps.pathPrefix`. Switching modes is safe on a live platform: the reconciler
migrates every running app's ingress and redeploys it with the matching
Streamlit `baseUrlPath` (a brief rolling restart per app). Bookmarked URLs
from the old mode stop working — announce the change to users.

Static apps have no equivalent of Streamlit's `baseUrlPath` env var, so path
mode is best-effort for them: plain multi-page HTML works, but a built SPA
bundle with absolute root-relative asset paths may break under a `/prefix`
unless the build itself was configured for it. Prefer subdomain routing for
static apps where possible.

Python web apps get the prefix in `ORBITAL_BASE_PATH` and `SCRIPT_NAME` (the
reconciler restarts them with the new value when the mode changes, like
Streamlit apps), but whether they serve under it depends on the framework
and the app: path mode is best-effort for them too.

### Hibernation

Apps idle past a timeout (default **12h**, matching Streamlit Community
Cloud) are scaled to zero replicas — state `Sleeping`. Any request to a
sleeping app's URL shows an auto-refreshing "waking up" page while the
control plane scales it back to one replica and repoints its ingress; no
extra authentication is required beyond the app's normal sharing mode.

- Platform default: `hibernation.enabled` / `hibernation.timeoutHours`
  (`ORBITAL_HIBERNATION_ENABLED` / `ORBITAL_HIBERNATION_TIMEOUT_SECONDS`).
- Platform maximum: `hibernation.maxTimeoutHours`
  (`ORBITAL_HIBERNATION_MAX_TIMEOUT_SECONDS`), default **7 days**. Caps how high
  an app's timeout can go, whether raised per-app or via the platform
  default — apps are guaranteed to eventually be reclaimed. Must be `>=`
  the default timeout (checked at startup).
- Per app: developers can raise/lower the timeout — up to the platform
  maximum — or disable hibernation entirely from the app's Settings tab.
- Mechanism: a public app's Ingress mirrors each request to the control
  plane (`/activity/<id>`, ingress-nginx's `mirror-target` annotation), which
  records it; a private app's activity is recorded by its authorization
  check (`auth_request`). No ingress-log pipeline required. nginx ignores
  the mirror's answer and its failures, so a public app keeps serving while
  the control plane is down, as during an upgrade on SQLite. The mirror
  annotations are of ingress-nginx's `High` risk level, which its default
  `annotations-risk-level` accepts. While sleeping,
  the app's Ingress is repointed at the control plane (via the in-namespace
  `sh-wake-proxy` `ExternalName` Service) which doubles as the wake proxy.
  Requires `hibernation.enabled` and a control plane Service reachable from
  the ingress controller (`ORBITAL_CONTROL_PLANE_SERVICE_HOST/PORT`, set
  automatically by the chart).

### Git-poll auto-update

Push webhooks (Settings → *Deploy webhook*) are the primary way apps redeploy
on new commits. For git hosts that can't reach this cluster to deliver a
webhook, developers can opt an app into polling instead: the reconciler
periodically runs `git ls-remote` on the tracked branch and redeploys if the
head has moved since the last deployed build.

- Platform default interval: `gitPoll.defaultIntervalMinutes`
  (`ORBITAL_GIT_POLL_DEFAULT_INTERVAL_SECONDS`), default 10 minutes.
- Platform minimum: `gitPoll.minIntervalMinutes`
  (`ORBITAL_GIT_POLL_MIN_INTERVAL_SECONDS`), default **1 minute**. Floors how low
  an app's interval can go, whether lowered per-app or via the platform
  default — keeps `git ls-remote` traffic against developers' git hosts
  bounded. Must be `<=` the default interval (checked at startup).
- Per app: developers enable polling and may override the interval — down to
  the platform minimum — from the app's Settings tab (*Poll for updates*);
  disabled by default.
- Failures (host unreachable, bad credentials, renamed branch) are logged and
  retried at the next interval — same as a webhook delivery that never
  arrives needs a fresh push.

### Private repositories

Apps can build from private repositories with a **git credential** (issue
#356): an HTTPS token or an SSH deploy key, created by their developers (see
[USER.md](USER.md#private-repositories)). Three scopes: one app's own (the
default, deleted with the app), a group's (`owner_groups`: their creators
may attach and delete it), and platform-wide, which only admins create and
every app may use — create one only for a credential that may read every
repository it can reach on behalf of every creator. Who may do what is in
the generated permission tables above.

Where a credential lives:

- **In the database**, its secret (the token or the private key) encrypted
  with the same key as app secrets (see
  [Secrets encryption](#secrets-encryption)), in `git_credentials`. The API
  never returns it: lists show its name, kind, host, scope, creator, the
  apps using it and its last use.
- **For a build**, in a build-scoped Secret `build-<build-id>-git` in the
  builds namespace (`kubernetes.io/basic-auth` or `kubernetes.io/ssh-auth`),
  mounted only into the build pod's `fetch` init container, which clones —
  not into `detect`, never into BuildKit or the app's pods. Git gets it
  through `GIT_ASKPASS` or `GIT_SSH_COMMAND` from files, never in the URL
  or on a command line, so the clone (and the image) holds no credential.
  The Secret is owned by the build Job and the reconciler deletes it as
  soon as the build ends, without waiting for the Job's TTL. (The chart lets
  the control plane create, list, patch and delete Secrets in the builds
  namespace for this - never read them back.)
- **For the control plane's own `git ls-remote`** (the access test when a
  credential is attached, each build's commit lookup, polling), in files of
  a private temporary directory, deleted when git exits.

A credential is only sent to its own host: the API refuses to attach it to
an app on another host, HTTPS tokens only go over `https://`, the reconciler
checks again before each use, and the askpass helper answers no other host
(a redirect elsewhere gets nothing). SSH host keys are always checked
against the credential's `known_hosts` (`StrictHostKeyChecking=yes`).
Credentials are redacted from build logs, build errors and app errors.

Network: the control plane needs to reach the git hosts (it already does
for polling and commit lookups; the image ships `git` and `ssh`). Build
pods reach the internet but, with the chart's NetworkPolicies, not
`networkPolicy.privateCidrs`: for a git host **inside** your network (on a
private address), add a NetworkPolicy in the builds namespace that allows
egress to it (policies add up; the chart's own stays as is).

**Rotation**: create the new credential, switch each app to it (each switch
tests access), then delete the old one, which is refused while an app still
uses it. For an app's own credential, *Settings → Repository access → New
credential…* replaces it in one step. Changing an app's credential doesn't
rebuild it: the next deploy (or poll) uses the new one. The activity feed
records each change ("repository access: NAME"), and each credential's last
use shows which ones are stale. Revoke a leaked token at the git host first:
deleting it here doesn't invalidate it there.

### Resource tiers

Per-app requests/limits are platform-wide (`apps.resources.*`). Raising them
requires a `helm upgrade`; running apps apply the new limits at their next
deploy/reboot.

#### Namespace quotas and limit ranges

App creation is available to any `creator`-role user with no per-user or
per-group cap on how many apps they own. To stop a single tenant (or a
compromised account) from creating enough apps to exhaust the whole
cluster's CPU/memory - a noisy-neighbor denial of service against every
other tenant - the chart also installs a `ResourceQuota` in each of
`apps-namespace` and `builds-namespace` bounding the *total* pod count and
aggregate CPU/memory requests/limits across all apps (or build Jobs) in that
namespace:

- `apps.resourceQuota.*` (default: 50 pods, 20/50 cores requested/limited,
  40Gi/100Gi memory requested/limited) - sized to roughly 50-100x a single
  app's default per-pod request/limit (`apps.resources.*`), so a handful of
  legitimate apps never comes close to it; it only kicks in as a backstop.
- `builds.resourceQuota.*` (default: 30 pods, 10/40 cores requested/limited,
  20Gi/40Gi memory requested/limited) - sized for roughly 20 concurrent
  per-app build Jobs at their hardcoded per-job limits (2 CPU / 2Gi memory
  each, set in `builder.py`), plus headroom for the one-off base-image build
  Jobs (`builds.resources.*`).

Each namespace also gets a `LimitRange` whose `default`/`defaultRequest`
exactly match `apps.resources.*` / `builds.resources.*`. Every pod the
control plane creates already sets explicit requests/limits (which always
take precedence over a `LimitRange` default), so this is a pure
belt-and-suspenders fallback - it should never actually be exercised in
practice, but keeps any future pod that omits resources from being
unbounded.

Both are enabled by default (`apps.resourceQuota.enabled` /
`builds.resourceQuota.enabled`) and sized generously enough not to interfere
with normal use, including the minikube quick-start
(`deploy/chart/orbital/examples/minikube-values.yaml`). For a larger
deployment, raise the `requestsCpu`/`requestsMemory`/`limitsCpu`/
`limitsMemory`/`pods` fields via `helm upgrade`; there's no need to disable
the quota entirely unless you're intentionally relying on some other
enforcement mechanism.

This is a coarse, cluster-wide backstop, not a fair-share mechanism between
tenants - a per-owner-group cap on app count (enforced in `api/apps.py`'s
`create_app`) would be a more targeted follow-up but is out of scope here.

### Persistent storage

Off by default. Turned on, a Streamlit app may ask for a volume of its own
(`storage_size`, e.g. `1Gi`): the control plane creates a
PersistentVolumeClaim `app-<id>` in the apps namespace, labeled like the
app's other objects (`app.orbital.io/app-id`), ReadWriteOnce, and the app
mounts it at `/data` (`ORBITAL_DATA_DIR`). Static apps can't have one.

```yaml
apps:
  storage:
    enabled: true
    storageClass: ""     # empty: the cluster's default StorageClass
    maxSize: 10Gi        # the largest volume one app may ask for
```

(`ORBITAL_APP_STORAGE_ENABLED`, `ORBITAL_APP_STORAGE_CLASS`,
`ORBITAL_APP_STORAGE_MAX_SIZE`; the control plane refuses to start if the
maximum isn't a storage quantity.)

- **The StorageClass** must provision volumes dynamically. Apps can grow
  their volume (never shrink it) only if the class has
  `allowVolumeExpansion: true`. Otherwise Kubernetes refuses: the app
  restarts on its current volume, its `storage_size` goes back to that size
  and the activity feed says why. Its `reclaimPolicy` decides what happens
  to the data when a claim is deleted: with `Delete` (most classes'
  default) it's gone with the app; with `Retain` the PersistentVolume and
  its data stay behind (Released) for you to recover or delete by hand.
- **Lifetime.** A volume survives restarts, redeploys and hibernation.
  Deleting the app deletes its claim, and the console's and the CLI's
  delete confirmations say so. The reconciler's orphan sweep deletes claims
  whose app is gone from the database, like the app's other objects (see
  the restore warning in [App volumes](#app-volumes)).
- **Rollouts.** A ReadWriteOnce volume can't be shared by an old and a new
  pod (they may land on different nodes), so apps with storage roll out with
  the `Recreate` strategy: every redeploy or restart stops the old pod
  before the new one starts, a few seconds of downtime. Apps without storage
  keep the rolling update with no downtime.
- **Adding or growing** a volume restarts the app (a sleeping app gets it
  when it wakes).
- **Turning storage off** again: apps keep their volumes and mount them, but
  no app can add or grow one; deleting an app still deletes its volume. The
  control plane's RBAC on claims (get, list, create, patch, delete in the
  apps namespace) is granted whether storage is on or off, for that reason.
- **Quota.** The apps namespace's ResourceQuota also bounds the number of
  claims and their total size (`apps.resourceQuota.persistentVolumeClaims`,
  default 50, and `.requestsStorage`, default 200Gi). A claim past it is
  refused: the app shows Kubernetes' message as its error, and the
  reconciler tries again until there's room.

**Usage in the Metrics tab.** The control plane asks a Prometheus that
scrapes the kubelets (kube-prometheus-stack does by default) for
`kubelet_volume_stats_used_bytes` and `kubelet_volume_stats_capacity_bytes`
in the apps namespace, one query per sample (every 15 s) while apps with
storage are running:

```yaml
monitoring:
  prometheusUrl: http://kps-kube-prometheus-stack-prometheus.monitoring.svc:9090
```

(`ORBITAL_PROMETHEUS_URL`.) Without it, or for volumes whose driver doesn't
report stats (hostPath and local-path provisioners don't), the tab shows the
volume's size without its usage. A Prometheus that doesn't answer is logged
once, as a warning, and again when it answers. The control plane's
NetworkPolicy doesn't restrict its egress; if yours does, let it reach
Prometheus.

### Registry hygiene

Every build pushes an image tagged `apps/<app-id>:<build-id>`. The platform
does not garbage-collect the registry in v1 — configure your registry's own
retention (or run its GC) periodically. Deleting an app removes its
Kubernetes resources; images remain in the registry until GC.

Developers can **roll an app back** to one of its latest succeeded builds,
which redeploys that build's image without rebuilding it (USER.md,
"Rolling back"). How many is `builds.rollbackBuilds` (default 5;
`ORBITAL_ROLLBACK_BUILDS`):

```yaml
builds:
  rollbackBuilds: 5
```

Keep at least that many images per app (`apps/<app-id>`, the newest tags)
when you prune the registry. A rollback to an image that's gone ends in
`deploy_failed`, with an error saying the image may have been removed.

### Registry access

A build runs the app's own code: its dependencies' install scripts, or a
static site's build command. Whatever a build can do in the registry, that
code can do too. With the chart's internal registry
(`registry.internal.enabled`), a **gateway** in the registry pod checks every
request before the registry sees it (`registry.internal.auth.enabled`,
default `true`). The gateway is nginx asking a small sidecar
(`orbital.registry_auth`). The registry itself listens on localhost only.

| Who | Credential | May |
|---|---|---|
| a build of app *X* | `build.<X>.<expiry>`, minted by the control plane per build, expiring with it | push and pull `apps/<X>`; pull the base images (anything outside `apps/`) |
| nodes (app pods), scans | `puller`, in the `orbital-registry-pull` image pull secret (apps namespace) and the scan Jobs | pull anything |
| the chart's base-image Jobs | `admin` (a random password the chart generates) | anything, including listing the catalog |

Anything else gets 401, and a valid credential reaching outside its scope
gets 403. That includes another app's images, a cross-repository mount from
one, and the catalog. The gateway checks the request line, not the body, so
it also refuses writes with a form body
(`application/x-www-form-urlencoded`, `multipart/form-data`): the registry
reads a mount's source from those too. Docker clients never send them.

Credentials are signed with a key in the `<release>-registry-auth` Secret
(kept across upgrades), so the gateway holds no state and never calls the
control plane. Rotating the key (delete the Secret, `helm upgrade`, then
restart the control plane) invalidates every credential in use.

A credential's password is an HMAC-SHA256 of its user name with that key,
on purpose. Code scanners (CodeQL's "use of a broken or weak cryptographic
hashing algorithm on sensitive data") flag it as a fast hash of a password,
and that alert is dismissed as a false positive:

- Slow password hashes (bcrypt, scrypt, argon2, PBKDF2) protect passwords
  people choose, whose stored hashes might leak and be guessed offline.
  Here nothing is stored, and the only secret is the key: 48 random
  characters (about 285 bits), out of reach at any hash speed. Forging a
  credential means knowing the key, and a slower hash doesn't change that.
- The gateway checks the credential on every registry request, about 75
  for a typical deploy (a build pulling its base image and pushing the app's,
  a scan and a node pulling it). Measured on one core: HMAC-SHA256 takes
  0.001 ms; argon2id 63 ms, PBKDF2-SHA256 (600,000 iterations) 104 ms,
  bcrypt (cost 12) 289 ms and scrypt (N=2¹⁷) 372 ms, so seconds of CPU per
  deploy, and queueing when layers are pulled in parallel.

This is the construction JWT's HS256, AWS request signing and the Docker
registry's own tokens use.

Nodes pull through `registry.pullPrefix`. Point it at an address the nodes'
container runtime can reach that leads to the registry Service: a node-local
proxy (CI uses one: `e2e/registry-proxy.yaml`), or an
ingress/LoadBalancer with TLS.

**A registry you provide** (`registry.internal.enabled: false`). Orbital
gives builds no credentials there, so the registry must accept pushes from
build pods without them, and every build can read and write all of it.
Restrict that on the registry's side:

- **Harbor:** one project for Orbital's app images, with immutable tag rules
  for `apps/**` and the base images. Limit pushes by network, so only the
  builds namespace can reach it.
- **ECR / Artifact Registry:** immutable tags on the repositories, and
  repository policies that only the cluster's build identity can push.

Since 0.3.2, images are referenced by digest, so overwriting a tag can't
change what runs. Reads stay open on a registry you provide.

### Privileged builds

Build Jobs execute untrusted, user-supplied repository content (arbitrary
`Dockerfile.orbital` / `RUN` steps generated from an app owner's own repo).
`builds.rootless` (`ORBITAL_BUILDKIT_ROOTLESS`) defaults to `true`, which
runs BuildKit rootless with a capability-restricted `securityContext`.
Setting it to `false` switches the build container to
`securityContext.privileged: true` instead — one of the most direct paths to
node/host compromise in Kubernetes, since a build that escapes the
container lands directly on the node. Only set it `false` where rootless
BuildKit is confirmed unsupported (e.g. nested containers/LXC without
user-namespace support — see the Troubleshooting table below). The control
plane logs a `WARNING` at startup whenever it resolves to `false`, so this
can't silently pass unnoticed.

### Registry TLS

By default, build pods push/pull the in-cluster registry over plain HTTP
(`registry.tls.enabled=false`) — this is the minikube/dev quick-start path
and needs no setup. On any cluster where the pod network isn't otherwise
segmented, that means built app images travel unencrypted and the registry's
identity isn't verified (a compromised pod on the same network could snoop
or tamper with pushes/pulls). Two ways to bound that risk, and they're
complementary, not exclusive:

1. **Enable registry TLS** (`registry.tls.enabled: true`). With
   `registry.internal.enabled: true` (the chart's own dev/demo registry),
   the chart generates a self-signed CA and a server certificate for the
   registry Service's in-cluster DNS name at `helm install`/`upgrade` time
   (via Sprig's `genCA`/`genSignedCert`), stores them in a Secret
   (`<release>-registry-tls`), and reuses that Secret across upgrades (via
   `lookup`) so the cert doesn't rotate and break trust on every release.
   The registry container picks it up via `REGISTRY_HTTP_TLS_CERTIFICATE`/
   `REGISTRY_HTTP_TLS_KEY`; the control plane and build Jobs get the CA
   cert's PEM text plumbed in as `ORBITAL_REGISTRY_CA_CERT`
   (`registry_ca_cert` / `registry_tls_enabled` in `config.py`), and
   `buildkitd.toml` is generated with a `ca=[...]` trust entry instead of
   `http = true`.

   **Bringing your own registry** (`registry.internal.enabled: false`, e.g.
   Harbor/ECR/GCR reachable in-cluster): the chart has no CA of its own to
   generate for a registry it doesn't run, so set
   `registry.tls.existingSecret` to a Secret you create with keys
   `tls.crt`/`tls.key`/`ca.crt` — the control plane and build Jobs trust its
   `ca.crt` the same way.

   **Tradeoff**: this is a self-signed CA trusted only by this chart's own
   components (control plane, build Jobs) via the explicit `ca=[...]`/
   `ORBITAL_REGISTRY_CA_CERT` plumbing above — it is *not* added to any pod's
   OS root trust store, so nothing outside those two paths will trust it.
   That's the right tradeoff for registry traffic that never leaves the
   cluster; it would not be appropriate for a registry meant to be reachable
   (and trusted) from outside.

2. **NetworkPolicy** (tracked separately, issue #79): restrict which
   namespaces/pods can reach the registry Service at all, regardless of
   whether TLS is enabled. This is the recommended baseline even when TLS is
   on (defense in depth) and the minimum recommended mitigation if you keep
   the default plaintext path.

**First-install bootstrap note**: the post-install Jobs that build/push the
platform's base images (`baseImages.build`/`baseImages.buildStatic`, both
`true` by default) also need the registry's CA trust when
`registry.tls.enabled=true`. That CA is generated by a normal chart resource
in the *same* install, but Helm's `lookup` can only see cluster state from
*before* the current `helm install`/`upgrade` began — so on a **brand-new**
install with both `registry.tls.enabled=true` and the base-image builds
enabled, those Jobs fail fast with an explicit error the first time. Either
run `helm upgrade` again right after (the Secret exists by then, and these
hooks re-run on every install/upgrade) to build and push the base images, or
set `baseImages.build=false`/`baseImages.buildStatic=false` on that first
install to build them out-of-band instead. This only affects the very first
install with both settings on; normal upgrades are unaffected, and the guard
doesn't fire at all when both `baseImages.build` and `baseImages.buildStatic`
are `false`.

### Trusted CA certificates

When the services Orbital talks to have certificates from a private CA (an
internal GitLab or Gitea, the IdP, a registry, a PyPI or Debian mirror, a
TLS-inspecting proxy), give the chart that CA:

```yaml
trustedCA:
  certificates: |
    -----BEGIN CERTIFICATE-----
    ...
    -----END CERTIFICATE-----
  apps: false   # true: app pods trust it too
```

or keep the certificates in a ConfigMap of your own, in the release
namespace:

```bash
kubectl -n orbital-platform create configmap corp-ca --from-file=ca.crt=corp-root.pem
```

```yaml
trustedCA:
  existingConfigMap: corp-ca
  key: ca.crt
```

The file may hold several certificates (PEM). They're **added to** the
public roots (Mozilla's, as the [certifi](https://pypi.org/project/certifi/)
package ships them), never used in their place, so github.com and pypi.org
keep working. The control plane checks the file at startup and refuses to
start if it isn't a list of PEM certificates (`ORBITAL_TRUSTED_CA_FILE`).

Who trusts them:

| Where | What | How |
|---|---|---|
| control plane | OIDC login and group lookup, oauth2-proxy, Prometheus | an SSL context with both |
| control plane | `git ls-remote` (git poll, credential check) | `GIT_SSL_CAINFO` |
| build pods | `git clone` (`fetch`) | `GIT_SSL_CAINFO` |
| build pods | BuildKit's own pulls (base images, `builds.nodeImage`) | `SSL_CERT_FILE` |
| build pods | the Dockerfile's `RUN` steps that download: `uv`, `npm`, `apt` (`packages.txt`, an `https://` `aptMirror`) | a BuildKit secret: `SSL_CERT_FILE`, `NODE_EXTRA_CA_CERTS`, `Acquire::https::CAInfo` |
| scan pods | Trivy's vulnerability database download | `SSL_CERT_FILE` |
| base-image Jobs | BuildKit's pulls, and `pip` (Python base images) | `SSL_CERT_FILE`, a BuildKit secret |
| app pods, with `trustedCA.apps: true` | apps calling internal HTTPS services (Streamlit and python apps; static sites make no calls) | `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, the bundle at `/etc/orbital/trusted-ca/ca.crt` |

The control plane writes the bundle (the public roots, then your CAs) into
the namespaces of the pods that use it: a key of `orbital-build-support` in
the builds namespace, a ConfigMap `orbital-trusted-ca` in the scans namespace
and, with `trustedCA.apps`, the apps namespace. In builds, the `RUN` steps
mount it as a BuildKit secret: it is **never stored in an image** or in its
layers, and changing it doesn't change image digests.

**Changing the certificates.** With `trustedCA.certificates`, `helm upgrade`
restarts the control plane (a checksum annotation). With
`trustedCA.existingConfigMap`, restart it yourself after changing the
ConfigMap (`kubectl -n orbital-platform rollout restart
deployment/orbital-control-plane`). New builds and scans use the new
certificates from then on. **Running apps don't**: an app gets them at its
next deploy. To redeploy every app (pinned apps stay on their commit):

```bash
orbital apps list -o json \
  | jq -r '.[] | if .pinned_commit then "\(.slug) --commit \(.pinned_commit)" else .slug end' \
  | while read -r args; do orbital deploy $args; done
```

**Registry TLS.** The [registry's CA](#registry-tls) stays separate
(`registry.tls`). With registry TLS on, scan pods also get the registry's CA
and verify the registry; without it, Trivy pulls over plain HTTP
(`--insecure`), as before.

Not covered: client certificates (mTLS), and the nodes' own trust when they
pull app images, which is your container runtime's configuration (containerd:
`/etc/containerd/certs.d`).

**PostgreSQL.** The control plane connects with the CA your `database.url`
names: to verify the server with these certificates, add
`?sslmode=verify-full&sslrootcert=/etc/orbital/trusted-ca/ca.crt` (with
`existingConfigMap`, the file is named after `trustedCA.key`).

### Database

- Default: SQLite on a PVC — fine for small teams, single replica.
- Production: set `database.url` to PostgreSQL
  (`postgresql+psycopg://user:password@host:5432/db`; images up to v0.2.0
  lacked the psycopg driver, so PostgreSQL needs a later release). The schema is
  created at startup; copy rows from SQLite with any SQLite→Postgres tool.
- With PostgreSQL, `controlPlane.replicas` can be above 1 for API
  availability. One replica at a time runs the reconciler (it holds a
  PostgreSQL advisory lock; the others stand by and take over within a
  reconcile interval if it goes away), so builds and state changes never
  happen twice. Each replica still samples metrics for its own API.
- Schema changes to existing tables (e.g. new columns added by a platform
  upgrade) are also applied automatically at startup — the control plane
  checks the live schema against the current model and backfills anything
  missing before serving traffic. There's no separate migration step to run.
- Back it up: it holds app definitions, build history, webhook and API
  tokens, and app secrets (encrypted, see below). See
  [Backup and restore](#backup-and-restore).

### Secrets encryption

Every app's `secrets.toml` (`App.secrets_toml`) is encrypted at rest with a
platform-wide symmetric key before it's written to the database, and only
decrypted at the two points that need plaintext: the owner-facing
`GET /api/v1/apps/{id}/secrets` response, and the Kubernetes `Secret` the
control plane builds for the running app. The secrets of
[git credentials](#private-repositories) are encrypted with the same key,
and decrypted only for git: the build's credential Secret and the control
plane's own `git ls-remote` (no API response contains them).

- **Provisioning**: set `secrets.encryptionKey` (a 32-byte, base64-encoded
  key) or `secrets.existingSecret` (name of a pre-existing Secret with an
  `encryption-key` key) in the Helm values. Generate a key with:
  ```
  python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
  ```
  The control plane refuses to start if `ORBITAL_SECRETS_ENCRYPTION_KEY` is
  missing or malformed - unlike `auth.console.sessionSecret`, the chart
  never auto-generates this key, since a value that changed across a `helm
  upgrade` would make every already-encrypted `secrets_toml` row
  permanently undecryptable.
- **Rotation**: there's no live re-encryption in v1 - rotating the key does
  not re-encrypt existing rows. After rotating, re-enter each app's secrets
  once via `PUT /api/v1/apps/{id}/secrets` (or the console) using the new
  key; until then, apps whose secrets predate the rotation will fail to
  redeploy (decryption error surfaces in the reconciler logs). Git
  credentials too: create them again and switch the apps to them; until
  then their builds fail with "can't be decrypted with the platform's
  encryption key".
- **Upgrading from a version before this feature** (v0.1.0): set the key;
  at startup the control plane encrypts the plaintext `secrets_toml` rows
  that version wrote (logged as "encrypted the plaintext secrets of N
  app(s)"). Nothing to re-enter.

### Backup and restore

A backup is three things, kept apart:

| What | Where | Why |
|---|---|---|
| The database | below | apps, builds, scans, tokens, activity, encrypted secrets and git credentials |
| The secrets encryption key | your secret store, **not** next to the backups | without it the backup's app secrets and git credentials can't be decrypted; with it, anyone holding a backup can |
| Your Helm values | version control | to reinstall the same platform |

Running apps don't need backing up: the reconciler recreates them from the
database (rebuilding images if the registry was lost too).

#### SQLite (the default)

**Back up**, while the platform keeps serving - a consistent online copy:

```bash
kubectl -n orbital-platform exec deploy/orbital-control-plane -- \
  python -m orbital.backup create - > orbital-$(date +%F).db
```

The manifest printed to stderr records the Orbital version, row counts, a
checksum and the encryption key's fingerprint (`sha256:...`, which identifies
the key without revealing it). Keep it with the backup.

Releases before `orbital.backup` (v0.2.0 and earlier) use the same SQLite
online-backup API directly:

```bash
kubectl -n orbital-platform exec deploy/orbital-control-plane -- python -c \
  "import sqlite3, sys; src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close()" \
  /data/orbital.db /tmp/backup.db
kubectl -n orbital-platform cp orbital-platform/$(kubectl -n orbital-platform get pod \
  -l app.kubernetes.io/component=control-plane -o name | cut -d/ -f2):/tmp/backup.db orbital.db
```

**Verify** a backup at any time, without touching the live database. It
checks integrity, upgrades a temporary copy to the running version, and
checks the configured key decrypts every app's secrets and git credential:

```bash
kubectl -n orbital-platform exec -i deploy/orbital-control-plane -- \
  python -m orbital.backup verify - < orbital-2026-11-29.db
```

**Restore** - a backup from this release or any earlier one (it's upgraded
on the way in, like the live database on `helm upgrade`):

```bash
# 1. stage it: verified, then placed next to the live database
kubectl -n orbital-platform exec -i deploy/orbital-control-plane -- \
  python -m orbital.backup stage - < orbital-2026-11-29.db
# 2. restart: the control plane swaps it in before serving
kubectl -n orbital-platform rollout restart deploy/orbital-control-plane
kubectl -n orbital-platform rollout status deploy/orbital-control-plane
```

- The previous database is kept on the volume as
  `/data/orbital.db.pre-restore-<timestamp>`: to undo, stage that file the
  same way. Delete old ones once you're satisfied.
- A staged file that fails its integrity check at startup is set aside as
  `orbital.db.restore-rejected` and the current database kept.
- The restored state replaces everything since the backup. Every app with
  an image is re-applied from the restored records (no rebuild; this also
  resyncs its secrets), so apps deleted since come back; workloads of apps
  created since are removed by the reconciler's orphan sweep, **persistent
  volumes included** (see [App volumes](#app-volumes)).
- Restoring into a fresh install (disaster recovery): install the chart with
  the **same encryption key**, then stage and restart as above.
- The control plane runs with the `Recreate` strategy on SQLite, so two pods
  never share the database during the restart.

**Schedule** nightly backups with a CronJob next to the release, e.g. one
that runs `python -m orbital.backup create /data/backups/orbital-$(date +%F).db`
in the control-plane image with the data volume mounted, then copies the
file off the cluster. Off-cluster copies are what survive losing the volume.

#### PostgreSQL

Use the database's own tools; the control plane can keep serving while you
back up. Run them wherever `pg_dump`/`pg_restore` (same major version as the
server, or newer) can reach the database:

```bash
# back up: a consistent snapshot, while the platform serves
pg_dump --format=custom --no-owner --no-privileges \
  --file=orbital-$(date +%F).dump "postgresql://user@db.example.com/orbital"

# restore: stop the control plane, restore, start it, then resync
kubectl -n orbital-platform scale deploy/orbital-control-plane --replicas=0
pg_restore --clean --if-exists --no-owner --no-privileges \
  --dbname="postgresql://user@db.example.com/orbital" orbital-2026-11-29.dump
kubectl -n orbital-platform scale deploy/orbital-control-plane --replicas=<your replicas>
kubectl -n orbital-platform exec deploy/orbital-control-plane -- python -m orbital.backup resync
```

- A dump from an earlier release restores too: the control plane upgrades
  the schema at startup, as on `helm upgrade`.
- `resync` has the reconciler re-apply every deployed app from the restored
  records (no rebuild; it also resyncs their secrets), so apps deleted since
  the backup come back. A SQLite restore does this by itself; a restore made
  outside the control plane needs the command.
- Keep the encryption key with the same care as above.

#### App volumes

Apps' [persistent volumes](#persistent-storage) are not in these backups:
`orbital.backup` and `pg_dump` cover the database only. Back volumes up
with your storage's own tools, e.g. scheduled CSI
[VolumeSnapshots](https://kubernetes.io/docs/concepts/storage/volume-snapshots/)
of the claims labeled `app.orbital.io/app-id` in the apps namespace, or
Velero. A StorageClass with `reclaimPolicy: Retain` also keeps a deleted
app's data until you delete its PersistentVolume.

Restoring an older database makes the orphan sweep delete the claims of
apps created since the backup, with their data where the class's
`reclaimPolicy` is `Delete`. Snapshot those volumes first if you need them.
An app deleted since the backup comes back with a new, empty volume.

## 4. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| App stuck `building` | `kubectl -n streamlit-builds logs job/build-<id>` (containers `fetch`, `detect`, `buildkit`); commonest causes: bad main-file path, unresolvable dependencies, registry unreachable, a private repository without (or with a revoked) git credential |
| `build_failed`: "not supported" | repo uses `Pipfile`/conda only — Python deps from `uv.lock`, `requirements.txt` or `pyproject.toml` only (see [USER.md](USER.md)) |
| `build_failed`: "not allowed on this platform" | the app's `packages.txt` lists Debian packages that aren't in `builds.systemPackages.allowed`: the app drops them or you allow them (see [System packages](#system-packages)) |
| Build log: apt `Could not resolve` / `Unable to locate package` | build pods can't reach Debian's mirrors: check their egress, or set `builds.systemPackages.aptProxy` / `aptMirror`; or the package doesn't exist in the base image's Debian release |
| Rootless build fails with `newuidmap` errors | cluster lacks user-namespace support → `builds.rootless=false` |
| `deploy_failed`: ImagePullBackOff | nodes can't resolve `registry.pullPrefix` — verify a node can pull the app image manually |
| `deploy_failed`: CrashLoopBackOff | app crashes at start — Logs tab shows stderr; often a missing secret or bad entrypoint |
| App killed / restarts (OOM) | raise `apps.resources.memLimit` or fix the app's memory use |
| Console login loop / state mismatch | `console.url` must exactly match the browser-facing URL; check IdP redirect URIs |
| 403 after login | user's groups map to no role, or the groups claim is missing from the ID token (check the IdP's group mapper) |
| Webhook doesn't trigger | webhook URL must be reachable from the git host; check per-app rate limit (5/min, `ORBITAL_WEBHOOK_RATE_LIMIT_PER_MINUTE`) |
| Login intermittently fails with 429 | per-IP login rate limit (20/min, `ORBITAL_LOGIN_RATE_LIMIT_PER_MINUTE`) tripped — expected under a flood, but if it fires for normal traffic check whether many real users share one IP (corporate NAT/VPN egress) and raise the limit |

## 5. Security notes

- App code is untrusted: pods run as non-root with read-only rootfs, no SA
  token, dropped capabilities (Pod Security "restricted", enforced by the
  test suite: see [Pod security levels](#pod-security-levels)), and
  (recommended) rootless builds — see
  [Privileged builds](#privileged-builds) for the risk of disabling the
  latter. The chart also ships default-deny NetworkPolicies isolating
  apps/builds/scans from each other, the control plane, and cloud metadata
  endpoints (SPEC §8) — see [Network policies](#network-policies) below.
  This requires a NetworkPolicy-enforcing CNI; without one they would be
  silently unenforced, so the control plane checks and reports it (see
  [Network policies](#network-policies), "Enforcement check").
- Images are used by digest, not by tag. Each build reports the digest it
  pushed, and the app is deployed (and rebooted, woken, scanned) as
  `<repo>@sha256:...`. Builds use the chart-built base images
  (`baseImages.build`/`buildStatic`) by the digest their Job reported, so
  those Jobs are kept until the next upgrade replaces them. Base images you
  provide yourself are used as configured: pin `baseImages.staticTag` with
  `@sha256:...`. Apps deployed before 0.3.2 keep their tag reference until
  their next deploy: redeploy them after upgrading.
- The in-cluster registry is plaintext HTTP by default (dev/minikube
  quick-start); enable `registry.tls.enabled` for TLS-protected build
  push/pull, and see [Registry TLS](#registry-tls) for the tradeoffs and the
  complementary NetworkPolicy hardening described in
  [Network policies](#network-policies) below.
- Never expose the control plane without `auth.console.enabled=true`; an
  unauthenticated control plane treats every caller as admin.
- `ORBITAL_SESSION_SECRET` signs the console session cookie (identity +
  role); the control plane refuses to start with `ui_auth_enabled=true` if
  it's left at the insecure built-in default or is under 32 characters. The
  Helm chart auto-generates a strong value when `auth.console.sessionSecret`
  is left unset (recommended) and fails the render if you set it explicitly
  to something too short.
- The console session cookie is `Secure` by default
  (`auth.console.sessionCookieSecure` / `ORBITAL_SESSION_COOKIE_SECURE`),
  which requires the console to be served over TLS — see
  [INSTALL.md](INSTALL.md) prerequisites. Only set it to `false` for a
  plain-HTTP dev/demo console (e.g.
  [examples/minikube-values.yaml](../deploy/chart/orbital/examples/minikube-values.yaml)),
  never in production.
- App secrets live in the platform database (encrypted at rest, see
  [Secrets encryption](#secrets-encryption)) **and** as plaintext Kubernetes
  Secrets in `streamlit-apps` (required so app pods can read them) —
  restrict access to both. Git credentials of private repositories are in
  the database (encrypted) and, while a build clones, in a build-scoped
  Secret in the builds namespace: restrict who may read Secrets there too
  (see [Private repositories](#private-repositories)).
- The demo Keycloak in `deploy/auth/` runs in dev mode with fixed passwords:
  demos only, never production.
- **Rate limiting** (issue #82): `/api/auth/login` and `/api/auth/callback`
  (per client IP, default 20/min, `ORBITAL_LOGIN_RATE_LIMIT_PER_MINUTE`) and
  the per-app git-push webhook (per `app_id`, default 5/min,
  `ORBITAL_WEBHOOK_RATE_LIMIT_PER_MINUTE`) are throttled in-process, returning
  `429` with `Retry-After` once tripped. So is repository inspection
  (`POST /api/v1/repos/inspect`, the New app dialog's check of a pasted
  URL), per user (default 20/min, `ORBITAL_REPO_INSPECT_RATE_LIMIT_PER_MINUTE`),
  with at most 4 inspections at once and each limited to
  `ORBITAL_REPO_INSPECT_TIMEOUT_SECONDS` (default 20): it makes the control
  plane contact the git host a creator names, as the git poll does, so a
  host reachable from the control plane but not from build pods answers it
  (reachable or not, never its content beyond file names and the first
  bytes of a few Python and dependency files). Code scanners (CodeQL's
  "uncontrolled command line") flag the git command it runs, since the URL
  and branch come from the request; that alert is dismissed as by design:
  git gets an argument list (no shell) with the URL after `--`, both values
  are validated first, and only the https, http and ssh transports are allowed
  (`gitutil._run`). This is defense-in-depth, not an
  auth control — token/state entropy already makes brute force impractical
  on these routes — the goal is to stop a request flood from exhausting
  control-plane capacity or tripping the IdP's own rate limits (both
  `callback()` and `authz()` call out synchronously to an external service).
  Two things to know before relying on it:
  - **Single process, in-memory counters.** There's no shared store (no
    Redis) across replicas. `controlPlane.replicas > 1` is only reachable
    when `database.url` (Postgres) is set — see
    `deploy/chart/orbital/templates/control-plane.yaml` — and in that mode
    each replica enforces its own independent counter, so the *effective*
    limit scales roughly with replica count (e.g. 3 replicas behind a
    load balancer that spreads requests evenly behave closer to 3x the
    configured per-key limit). Accepted as a documented limitation for a
    backstop control, not a blocker.
  - **`/authz/{app_id}` is deliberately NOT limited in-app.** It's on the hot
    path for every request to every private app (the ingress `auth_request`
    target), so per-request limiter overhead there is the wrong tradeoff,
    and the SPEC's own hardening guidance allows scoping it out explicitly.
    If you want protection against a flood of `/authz` calls, configure your
    ingress controller's own rate limiting instead — e.g. nginx-ingress's
    `nginx.ingress.kubernetes.io/limit-rps` (or `limit-rpm`/`limit-burst-multiplier`)
    annotation on the app Ingress. This is intentionally the primary
    mitigation layer for that endpoint, not a fallback.

### Pod security levels

Every pod Orbital creates is checked against the Kubernetes
[Pod Security Standards](https://kubernetes.io/docs/concepts/security/pod-security-standards/)
by the test suite (`tests/test_manifest_policy.py` for the per-app objects,
`tests/test_chart.py` for the chart), across configurations. A change that
weakens any of this fails CI.

| Pods | Level | Notes |
|---|---|---|
| App pods (`streamlit-apps`) | **restricted** | also: read-only root filesystem, no service-account token, CPU/memory limits, size-limited scratch volumes, secrets as a read-only file; an app's persistent volume (a `persistentVolumeClaim` volume, which **restricted** allows) is made writable for the app through its `fsGroup` |
| Scan pods (`streamlit-scans`) | **restricted** | no service-account token |
| NetworkPolicy probe pod (`streamlit-apps`) | **restricted** | also: read-only root filesystem, no service-account token, CPU/memory limits; see [Network policies](#network-policies) |
| Control plane, console | **restricted** | run as uid 1000 |
| Build pods: `fetch` and `detect` init containers | **restricted** | they clone and inspect untrusted repositories, so they get none of BuildKit's exceptions |
| Build pods: `buildkit` container, rootless (default) | baseline, except confinement | unconfined seccomp and AppArmor, and privilege escalation for the setuid `newuidmap`: what [rootless BuildKit requires](https://github.com/moby/buildkit/blob/master/docs/rootless.md) |
| Build pods: `buildkit` container, `builds.rootless=false` | privileged | see [Privileged builds](#privileged-builds) |
| In-cluster registry (`registry.internal.enabled`, off by default) | **baseline** | the upstream `registry:2` image runs as root; its gateway and authz containers meet **restricted** |

The same build exceptions apply to the chart's base-image build Jobs. To
enforce these levels at admission as well, label the namespaces for the
PodSecurity admission controller, e.g. `pod-security.kubernetes.io/enforce:
restricted` on `streamlit-apps` and `streamlit-scans` (builds need
`privileged`, or `baseline` with an exemption, because of BuildKit).

### Network policies

`networkPolicy.enabled` (default `true`) ships default-deny `NetworkPolicy`
resources (issue #79) for the three workload namespaces plus the
control-plane namespace, since none of them are otherwise network-segmented
from each other, from cluster-internal services, or from cloud metadata
endpoints:

- **`streamlit-apps`**: ingress only from the ingress controller; egress
  only DNS plus `networkPolicy.apps.egressAllowlist` (see below). No
  ingress/egress to/from `streamlit-builds`, `streamlit-scans`, or the
  control-plane namespace.
- **`streamlit-builds`**: no ingress at all (the control plane creates
  BuildKit Jobs and reads their logs via the Kubernetes API, never a direct
  pod connection). Egress: DNS, the registry, and otherwise-arbitrary
  internet (git clone/pip/npm/apt need it) — but never cluster-internal
  (RFC1918) ranges or the cloud metadata endpoint, unless you add peers in
  `networkPolicy.builds.egress` (e.g. an in-cluster apt proxy, see
  [System packages](#system-packages)).
- **`streamlit-scans`**: same as builds, but with no arbitrary internet
  egress — Trivy only needs to pull the image it's scanning from the
  registry.
- **control-plane namespace** (this release's namespace): ingress restricted
  to the console (in-namespace) and the ingress controller; apps/builds/scans
  never get direct network access to the control plane (the
  authz/activity-beacon/wake-proxy paths are all ingress-controller ->
  control-plane, not app-pod -> control-plane).

**Prerequisite**: your cluster's CNI must enforce `NetworkPolicy` (Calico,
Cilium, etc. — see [INSTALL.md](INSTALL.md) prerequisites). If it doesn't,
either switch to one or set `networkPolicy.enabled=false`; shipping
unenforced policies is a false sense of isolation.

**Enforcement check.** A CNI that doesn't enforce `NetworkPolicy` (minikube's
default bridge, some managed-cluster defaults) ignores these policies without
a word, so the control plane checks. At startup and every
`networkPolicy.check.intervalMinutes` (default 60), the replica that runs the
reconciler starts a short-lived probe pod, `orbital-netpol-probe`, in
`streamlit-apps`. The apps namespace's policy applies to it as to any app;
it tries an HTTP request to the control-plane Service
(`ORBITAL_CONTROL_PLANE_SERVICE_HOST`/`_PORT`, `/healthz`) with a 5-second
timeout, and the connection must time out or be refused. A refused
connection is retried for about a minute first, because a Service with no
ready endpoint (the control plane still starting) refuses too. The first
probe runs 30 seconds after the reconciler starts. The pod is then
deleted. It meets Pod Security "restricted", mounts no service-account
token, and uses the git image (`alpine/git`, for its busybox `wget`) unless
`networkPolicy.check.image` names another image with `sh`, `timeout` and
`wget`. The chart grants the control plane `create` on pods in
`streamlit-apps`, and `delete` on that one pod by name, only while the check
is on.

The result is stored in the database, so every replica reports the same:

| Status | Meaning | Reported as |
|---|---|---|
| `enforced` | the probe was blocked | |
| `not_enforced` | the probe reached the control plane: **tenant isolation is not enforced** | `WARNING` in the control-plane log after each probe; red banner on the console home page and Admin page |
| `disabled` | `networkPolicy.enabled=false`: nothing is probed, and nothing isolates tenants | `WARNING` at startup; red banner |
| `error` | the probe pod couldn't run (image pull, quota, RBAC...); retried within 5 minutes | `WARNING` with the reason; yellow banner |
| `pending` | no probe has finished yet since the policies were turned on | |
| `not_checked` | `networkPolicy.check.enabled=false` | |

Admins read it in `GET /api/v1/admin/overview` (`network_policy`), and
Prometheus on the control plane's `GET /metrics` (port 8000, not proxied by
the console; allow your Prometheus in the control-plane NetworkPolicy):
`orbital_network_policy_status{status="..."}` (1 for the current status),
`orbital_tenant_isolation_enforced` (1 or 0; absent while unknown) and
`orbital_network_policy_last_check_timestamp_seconds`. Alert on
`orbital_tenant_isolation_enforced == 0`.

If the cluster isolates tenants another way (its own policies, a service
mesh, one node pool per tenant), set `networkPolicy.check.enabled=false`
(`ORBITAL_NETWORK_POLICY_CHECK_ENABLED=false`): the status becomes
`not_checked` and no banner or warning shows, whether or not the chart's
policies are on. The probe only tests apps-to-control-plane traffic; if
that is blocked, the CNI enforces policies, but an over-broad
`networkPolicy.apps.egressAllowlist` entry covering the control plane's
address also shows as `not_enforced`, and rightly so.

**Required configuration**: `networkPolicy.ingressNamespaceSelector` must be
set to your ingress controller's namespace selector (see
[INSTALL.md](INSTALL.md) for a worked nginx-ingress example) — left at its
empty default, ingress is denied entirely rather than opened to every
namespace.

**Extending the apps-namespace egress allowlist.** Apps that legitimately
call external APIs (payment providers, SaaS webhooks, etc.) need more than
DNS egress. Add CIDR ranges to `networkPolicy.apps.egressAllowlist`:

```yaml
networkPolicy:
  apps:
    egressAllowlist:
      - 203.0.113.0/24   # e.g. a third-party API's published IP range
```

Each entry is rendered as its own `NetworkPolicy` egress rule with the
cloud metadata endpoint (`networkPolicy.metadataCidr`) always excepted, even
if the CIDR you add would otherwise cover it. Prefer the narrowest CIDR your
external dependency documents; a broad range (e.g. a whole `/16` or `0.0.0.0/0`)
defeats the point of the allowlist. If a dependency doesn't publish a stable
IP range (common with CDN-fronted APIs), there's no way to allowlist it via
`ipBlock` alone — you'd need per-app NetworkPolicies (out of scope for this
chart) or to accept broader egress for that namespace.

## 6. Demo identity stack

For evaluation without a corporate IdP:

```bash
bash deploy/auth/setup-auth.sh    # Keycloak (dev mode) + oauth2-proxy
```

Demo users: `carol/carol123` (admins), `alice/alice123` (data-team),
`bob/bob123` (viewers). Keycloak admin console: `keycloak.<apps-domain>`
(admin/admin).
