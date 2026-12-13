<img src="ui/src/app/icon.svg" width="72" align="right" alt="Orbital logo">

# Orbital

[![Quality Gate Status](https://sonarcloud.io/api/project_badges/measure?project=gggard_orbital&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=gggard_orbital)
[![Coverage](https://sonarcloud.io/api/project_badges/measure?project=gggard_orbital&metric=coverage)](https://sonarcloud.io/summary/new_code?id=gggard_orbital)
[![Bugs](https://sonarcloud.io/api/project_badges/measure?project=gggard_orbital&metric=bugs)](https://sonarcloud.io/summary/new_code?id=gggard_orbital)
[![Vulnerabilities](https://sonarcloud.io/api/project_badges/measure?project=gggard_orbital&metric=vulnerabilities)](https://sonarcloud.io/summary/new_code?id=gggard_orbital)

Self-hosted platform for deploying, running, and managing [Streamlit](https://streamlit.io)
apps — other Python web apps (Gradio, Dash, Panel, Shiny, FastAPI, Flask…)
and plain static sites too — on Kubernetes. Point it at a git repository
and the app is live on its own subdomain minutes later, with secrets
management, logs, automatic redeploys on push, and hibernation of idle apps.

**[orbital project site →](https://gggard.github.io/orbital/)**

<p align="center">
  <img src="docs/images/console-apps.png" width="720" alt="Orbital console: the apps overview, with a failed build and a build in progress under Needs attention and the running apps below">
</p>

## Capabilities

- **Deploy from git** — give a repo URL, branch and main file; the platform
  clones, resolves dependencies (`uv.lock` / `requirements.txt` /
  `pyproject.toml`), builds an immutable container image, and deploys it
  behind `https://<slug>.<apps-domain>`. Build/deploy status and logs stream
  live to the dashboard.
- **Any Python web app** — Gradio, Dash, Panel, Shiny for Python, NiceGUI,
  or a FastAPI or Flask service next to your dashboards: give the command
  that starts it (the console has one ready for the common frameworks) and
  it gets the same build, hardened runtime, sign-in, hibernation and
  storage as a Streamlit app. It listens on `$PORT`; no Dockerfile needed.
- **Static sites too** — deploy a plain static site (or an npm-built SPA)
  the same way, as a third app type. No build step
  needed by default; set a build command (e.g. `npm run build`) and output
  directory for anything that needs one.
- **Private repositories** — an HTTPS token or SSH deploy key per app, or
  shared by a team's apps; encrypted at rest, write-only, tested when it's
  entered, and handed only to the build's clone step.
- **Automatic redeploys** — a per-app webhook (GitHub, GitLab, Gitea, or
  generic) triggers a rebuild on push; unchanged dependencies reuse the
  cached layer for fast rebuilds.
- **Secrets management** — TOML secrets edited in the dashboard, mounted at
  `.streamlit/secrets.toml` so `st.secrets` works exactly as it does locally
  (Python web apps: in the file `$ORBITAL_SECRETS_FILE` names).
  Updates restart the app without a rebuild.
- **Sharing & access control** — apps are public or private. Private apps sit
  behind OIDC login (any provider with a groups claim) with per-app viewer
  allowlists; the console itself has group-based admin/creator/viewer roles
  and per-app ownership.
- **App management** — live log streaming, reboot (clears cached state
  without rebuilding), rollback to a previous build, per-app CPU/memory
  indicators, and delete.
- **Hibernation** — idle apps scale to zero and wake automatically on the
  next request.
- **CLI for CI and agents** — `orbital deploy my-app --wait`, declarative
  `orbital apply -f orbital.toml`, JSON output and stable exit codes; ships
  as a Python package, a container image and a GitHub Action.
- **Analytics** — per-app view counts and unique-viewer trends for owners and
  admins.
- **Safe multi-tenancy** — every app is an isolated, hardened Deployment
  (non-root, read-only rootfs, no service-account token); builds run in a
  separate namespace via rootless BuildKit.

<p align="center">
  <img src="docs/images/deploy-demo.gif" width="720" alt="Deploying an app: paste a repository URL, Orbital detects a Streamlit app and fills in the rest, the build log streams stage by stage, then the app is live">
</p>

See [SPEC.md](SPEC.md) for the full functional specification and architecture.

## Documentation

| Guide | Audience |
|---|---|
| [docs/INSTALL.md](docs/INSTALL.md) | Install the Helm chart on a real cluster |
| [docs/CHANGELOG.md](docs/CHANGELOG.md) | What changed in each release, and how to upgrade to it |
| [docs/ADMIN.md](docs/ADMIN.md) | Operate the platform (roles, RBAC, upgrades) |
| [docs/USER.md](docs/USER.md) | Deploy and manage your own apps |
| [docs/API.md](docs/API.md) | Deploy and monitor apps via the REST API |
| [docs/CLI.md](docs/CLI.md) | Deploy and manage apps from a terminal, CI pipeline or AI agent with the `orbital` CLI |
| [docs/AI-AGENTS.md](docs/AI-AGENTS.md) | Set up an AI agent to deploy and debug your apps, with the `orbital-platform` skill |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | Contribute to Orbital (local dev on minikube) |
| [CONTRIBUTING.md](CONTRIBUTING.md) | PR/issue workflow and contribution guidelines |
| [SPEC.md](SPEC.md) | Full specification |

## Status

**Current milestone**: core deploy pipeline — create an app from a git URL via
API/dashboard, in-cluster BuildKit image build (Python packages, plus Debian
packages from an admin-approved allowlist), deploy behind ingress, logs, redeploy webhook, secrets, reboot,
delete, OIDC auth, hibernation, analytics (see SPEC §4.6–4.8).

## Contributing

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) for the
workflow and [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for local setup.

## License

[GPL-3.0](LICENSE)
