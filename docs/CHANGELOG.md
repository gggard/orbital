# Changelog

What changed in each release of Orbital, and what to do when you upgrade to
it. The full list of pull requests of each release is in its
[GitHub release notes](https://github.com/gggard/orbital/releases).

## Upgrading

The usual procedure is `helm upgrade` with the new chart version
([INSTALL.md, Upgrades](INSTALL.md#5-upgrades)). The control plane migrates
its database at startup, and running apps keep serving. Take a
[backup](ADMIN.md#backup-and-restore) first.

A release's **Upgrading** section lists only what differs from that
procedure. When you skip releases, read the section of every release in
between: from 0.3.2 to 0.5.0, read 0.4.0's and 0.5.0's.

## 0.6.0 — 2026-12-06

**New features**

- **Rollback, and deploying a given commit** (#383): an app can go back to
  one of its latest succeeded builds without a rebuild (5 by default:
  `builds.rollbackBuilds`), or deploy a commit you name. Either one pins the
  app to that commit: pushes, the git poll and `orbital apply` leave it
  alone until a plain deploy. `orbital rollback`, `orbital deploy --commit`,
  and in the console from the Builds tab.
  [USER.md, Rolling back](USER.md#rolling-back).
- **Cloning an app** (#387): a copy of an app's settings, secrets and git
  credential under a new name, with its own empty volume and no build
  history. A clone can take another app type, which is how an app changes
  type. `orbital apps clone`, and **Clone** in the console.
  [USER.md](USER.md#cloning-an-app-and-changing-its-type).
- **Changing an app's repository** (#392): `repo_url` can change in place,
  keeping the app's webhook, builds, activity and volume. The app is
  rebuilt from the new repository; builds of the old one can no longer be
  redeployed. [USER.md](USER.md#moving-to-another-repository).
- **Trusted CA certificates** (#388): CAs of your own (`trustedCA.*`), for
  an internal git server, OIDC provider, package mirror or TLS-inspecting
  proxy. They are added to the public roots for the control plane, builds
  and scans, and for apps too with `trustedCA.apps: true`. Never written
  into an image.
  [ADMIN.md, Trusted CA certificates](ADMIN.md#trusted-ca-certificates).
- **A redesigned console** (#408): an apps overview that shows first what
  needs attention, an app page that leads with its status and recent
  deploys, build logs grouped by stage with the failure open, settings
  saved in one go from a single bar, a New app dialog that starts from the
  repository and detects its type, and a ⌘K palette with keyboard
  shortcuts. Builds now record their trigger, who asked and the commit's
  message and author; apps report the last webhook delivery and poll error.

**Fixes**

- A settings change that needs a rebuild, made while the app was building,
  is now built when that build ends. It used to wait for the next deploy
  (#392).
- Integer query parameters (`tail`, `limit`) refuse values such as `0.0` or
  `1e2` with a 422 instead of reading them as integers (#393).

**Upgrading**

- A rollback redeploys a build's image from the registry. If you prune the
  registry, keep at least `builds.rollbackBuilds` images per app
  ([ADMIN.md, Registry hygiene](ADMIN.md#registry-hygiene)).
- Builds made before 0.6.0 have no trigger or commit message, so the
  console shows less about them.

## 0.5.0 — 2026-12-04

**New features**

- **Python web apps** (#379): a third app type, `python`, runs any Python
  web server started by a command: Gradio, Dash, Panel, Shiny, NiceGUI,
  FastAPI, Flask and so on. It uses the same build and runtime as Streamlit
  apps. The [user manual](USER.md#python-web-apps-gradio-dash-fastapi) has
  a tested example for each framework (#380).
- **Persistent storage per app** (#378): an app can ask for a volume of its
  own, mounted at `/data`. It survives restarts, redeploys and hibernation,
  and is deleted with the app.
  [ADMIN.md, Persistent storage](ADMIN.md#persistent-storage).
- **System packages** (#376): apps can install the Debian packages listed
  in a `packages.txt`, provided the admin has allowed every one of them.
  [ADMIN.md, System packages](ADMIN.md#system-packages).

**Fixes**

- Public apps keep serving while the control plane restarts, for example
  during an upgrade on SQLite. Their Ingress used to ask the control plane
  about each request to record activity for hibernation. It now sends the
  control plane a copy of each request, and doesn't wait for an answer
  (#376).

**Upgrading**

- The new features are off by default: persistent storage
  (`apps.storage.enabled`) and system packages
  (`builds.systemPackages.allowed` is empty, so `packages.txt` is still
  ignored with a warning in the build log).
- With hibernation on, public apps' Ingresses change to ingress-nginx's
  `mirror-target` annotation. The reconciler rewrites them on its first pass
  after the upgrade. On SQLite, public apps can answer 500 for a few seconds
  during this one upgrade, while their old Ingresses are still in place and
  the control plane is down.
- The `mirror-target` annotation is of ingress-nginx's `High` risk level,
  which its default `annotations-risk-level` accepts. If you have lowered
  that setting, raise it to `High`: otherwise ingress-nginx won't accept
  public apps' Ingresses.

## 0.4.0 — 2026-12-02

**New features**

- **Private git repositories** (#373): apps can build from private
  repositories with an HTTPS token or an SSH deploy key, owned by one app,
  shared with owner groups or platform-wide.
  [ADMIN.md, Private repositories](ADMIN.md#private-repositories).
- **Monitoring** (#351): Prometheus metrics, ServiceMonitors, alerts and a
  Grafana dashboard, all off by default (`monitoring.*`).
  [ADMIN.md](ADMIN.md#monitoring-the-platform-with-prometheus-and-grafana).
- **Scoped registry credentials** (#348): the chart's internal registry
  sits behind a gateway, on by default (`registry.internal.auth.enabled`).
  A build can push and pull only its own app's images; nodes and scans pull
  with a read-only credential.
  [ADMIN.md, Registry access](ADMIN.md#registry-access).
- **NetworkPolicy enforcement check** (#347): the control plane checks at
  startup, then every hour, that the CNI enforces the default-deny
  NetworkPolicies, and reports it when it doesn't.

**Fixes**

- The push webhook builds only for pushes to the tracked branch, can check
  the git host's signature, and no longer drops a push made during a build
  (#366).
- The console's apps table fits at laptop widths (#353).

**Upgrading**

- If your apps run from the chart's internal registry
  (`registry.internal.enabled`), **redeploy them** after upgrading. Until
  its next deploy, an app's Deployment has no credential for the registry's
  new gateway, so a pod moved to a node that doesn't have the image cached
  can't pull it. With a registry you provide, nothing changes.
- The check runs a pod, `orbital-netpol-probe`, in the apps namespace. If
  the console shows a banner saying your NetworkPolicies aren't enforced,
  see [ADMIN.md, Network policies](ADMIN.md#network-policies). For clusters
  isolated another way, turn it off with `networkPolicy.check.enabled: false`.

## 0.3.2 — 2026-11-30

**New features**

- Builds, deployments, reboots, wakes and scans use images by digest, and
  builds use the chart's base images by digest (#328). A tag pushed over in
  the registry no longer changes what runs.

**Upgrading**

- **Redeploy your apps** after upgrading: apps deployed before 0.3.2 keep
  their tag reference until their next deploy. A build that was running
  during the upgrade is deployed by tag, with a warning.

## 0.3.1 — 2026-11-30

**Fixes**

- **Security:** `repo_url` must be a remote git URL (https, http or ssh),
  `branch` a valid branch name and `main_file` a file. Git is called with
  `--` (#323). All installs should upgrade.
- The reconciler no longer overwrites changes made through the API while
  it reconciles. A delete could be lost on PostgreSQL, or fail with
  `database is locked` on SQLite (#322).

## 0.3.0 — 2026-11-29

**New features**

- **PostgreSQL**, with several control-plane replicas, tested end to end
  (#317).
- **Backup and restore** of the database and its encryption key,
  documented and tested on every past release (#315).
  [ADMIN.md, Backup and restore](ADMIN.md#backup-and-restore).
- An authoritative API access policy, checked by a role matrix and
  cross-tenant fuzzing (#311). Hardening of the generated manifests and the
  chart to the Pod Security Standards (#313).

**Fixes**

- App restarts drop no requests: pods drain before they stop (#316).
- Bugs found by API fuzzing (#300) and by a model-based test of the
  reconciler (#318).

**Upgrading**

- From 0.1.0, upgrade straight to 0.3.0 or later, not to 0.2.0 (see 0.2.0's
  section).

## 0.2.0 — 2026-11-28

**New features**

- The `orbital` CLI, published on PyPI as `orbital-client` (#294, #297).
- App secrets encrypted at rest (#83).
- Default-deny NetworkPolicies for the platform's namespaces (#106), and
  ResourceQuotas and LimitRanges for apps and builds (#102).
- Optional TLS for the in-cluster registry (#103). Rate limits on login and
  webhooks (#104). Pod restart counts per app (#70).

**Upgrading**

- **Set `secrets.encryptionKey`**: the chart and the control plane refuse
  to start without it
  ([ADMIN.md, Secrets encryption](ADMIN.md#secrets-encryption)). Keep it
  with your backups: without it, apps' secrets can't be read. Upgrade from
  0.1.0 straight to 0.3.0 or later, which encrypts 0.1.0's plaintext
  secrets at startup. With 0.2.0 itself they can't be read, and each app's
  secrets would have to be entered again.
- **NetworkPolicies are on by default** (`networkPolicy.enabled`). Set
  `networkPolicy.ingressNamespaceSelector` to your ingress controller's
  namespace, or all ingress is denied, including to the console. They need
  a CNI that enforces NetworkPolicy; with another, set
  `networkPolicy.enabled: false`
  ([INSTALL.md, Prerequisites](INSTALL.md#1-prerequisites)).
- **ResourceQuotas are on by default**, sized for about 50 apps. Raise them
  for a bigger platform
  ([ADMIN.md](ADMIN.md#namespace-quotas-and-limit-ranges)).
- With console auth on, `auth.console.sessionSecret`, if you set it, must be
  at least 32 characters. Left unset, the chart generates one.

## 0.1.0 — 2026-07-24

The first release: Streamlit apps and static sites built from git and run on
Kubernetes, with hibernation, analytics, git polling, security scans, API
tokens and an admin dashboard.
