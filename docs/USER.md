# Orbital — User Manual

Audience: developers deploying Streamlit apps, other Python web apps (Gradio,
Dash, Panel, Shiny, FastAPI, Flask…) and static sites (creator role), and app
viewers.
The screenshots come from the real console (regenerated with
`make docs-screenshots`, see docs/DEVELOPMENT.md).
If something in the console is missing for you (no "New app" button, no
Settings tab), your role doesn't include it — see your platform admin.

## 1. Deploying an app

1. Open the console and sign in with your organization account.
2. Click **New app** and fill in:
   - **Slug** — becomes your URL: `<slug>.<apps-domain>` (or
     `<apps-domain>/app/<slug>` on platforms configured for path routing).
     Lowercase letters, digits, dashes.
   - **Git repository URL** — any reachable git host: `https://host/org/repo`,
     or for SSH `git@host:org/repo`.
   - **Repository access** — *None* for a public repository; for a private
     one, a credential (see [Private repositories](#private-repositories)).
   - **Branch** (default `main`) and **app type**: *Streamlit*, *Python web
     app* (see [Python web apps](#python-web-apps-gradio-dash-fastapi)) or
     *Static site*.
   - For a Streamlit app, the **main file** (default `streamlit_app.py`), the
     path of the Streamlit script relative to the repository root.
   - **Python version**.
   - **Public / Private** and, for private apps, the viewer groups.
   - Optional **persistent storage**, e.g. `1Gi`, if your platform offers it
     (see [Persistent storage](#persistent-storage)).
   - Optional **secrets** (TOML).

   ![The New app dialog with a slug, repository, branch, main file and Python version filled in](images/user-new-app-dialog.png)

3. Click **Deploy**. You land on the app page; the state chip walks through
   *queued → building → deploying → running*. The Builds tab streams the
   build log. First builds typically take 1–3 minutes.

![An app's Overview tab: its definition and the build it runs](images/app-detail.png)

### Private repositories

A private repository needs a **git credential**: an HTTPS token, or an SSH
deploy key. Pick one under *Repository access* in the New app dialog (or in
**Settings → Repository access** for an existing app), or choose *New
credential…* and paste it:

| Kind | Repository URL | What to paste |
|---|---|---|
| HTTPS token | `https://host/org/repo` | a **read-only** token, and the user name your host wants with it: `x-access-token` (GitHub, the default), `oauth2` (GitLab), `x-token-auth` (Bitbucket) |
| SSH deploy key | `git@host:org/repo` or `ssh://host/org/repo` | an **unencrypted** private key whose public half you added to the repository as a read-only deploy key, and the host's `known_hosts` lines (`ssh-keyscan host`; check them against the fingerprints your git host publishes) |

![The New app dialog with Repository access set to a new HTTPS token for the app](images/user-private-repo.png)

- **Access is tested when you save**: the platform lists the branch with the
  credential (`git ls-remote`), so a wrong token is refused right away, not
  at the first build. Changing the credential doesn't rebuild: click
  **Redeploy** to build with it.
- **A credential is write-only**: once saved, nobody can read it back
  through the console, the CLI or the API, not even you. Lists show its name,
  kind, host, creator and when it was last used.
- **It's only sent to its own host**: a credential for `github.com` can't be
  used with a repository anywhere else, and a token only goes over HTTPS.
- **Who can use it**: a new credential is your app's own (it's deleted with
  the app, or when the app switches to another one). Turn on *Share with my
  groups* to let the other apps of your groups use it too: a team then
  enters a token once instead of in every app. Admins can also create
  platform-wide credentials, which every app may use. Only creators of a
  credential's groups (and admins) can attach or delete it; a credential an
  app still uses can't be deleted.
- **Prefer narrow credentials**: a deploy key or a fine-grained token that
  reads only the repositories you deploy. Anyone who can manage an app can
  deploy any repository its credential reads — and a shared credential
  reaches everything it can read for all of its groups' creators.

**Git credentials** (top bar → *Credentials*) lists the credentials you can
see: their kind, host, who may use them, the apps using them, who created
them and when they were last used — never their secret. Create one there to
share it with your groups' apps (or, for admins, with every app), and delete
the ones nothing uses any more; one still in use can't be deleted until its
apps switch to another (deleting it doesn't revoke it at the git host: do
that too if it may have leaked).

![The Git credentials page: a group's token used by an app, a deploy key not attached yet and a platform-wide token](images/user-git-credentials.png)

![The New git credential dialog: an HTTPS token for the apps of a group](images/user-new-git-credential.png)

From a terminal or CI: `orbital credentials create` (the secret from an
environment variable such as `ORBITAL_GIT_TOKEN`, a file or a prompt), then
`orbital apps create … --git-credential NAME` (see the
[CLI guide](CLI.md#private-repositories)).

### Dependencies

The platform installs your Python dependencies from **exactly one** file,
searched first next to your main file, then in the repository root (a
Python web app has no main file: the repository root only):

| Priority | File | Handling |
|---|---|---|
| 1 | `uv.lock` (+ `pyproject.toml`) | exact locked versions (recommended) |
| 2 | `requirements.txt` | pip-style, installed with uv |
| 3 | `pyproject.toml` | dependencies resolved then installed |

Notes:

- Pin your versions (`streamlit==1.x`, `pandas>2` …) to avoid surprise
  upgrades on rebuilds.
- Linux (apt) packages: see [System packages](#system-packages) below.
- `Pipfile` and conda `environment.yml` are not supported.
- Streamlit itself is preinstalled; add it to your requirements only to pin
  a specific version.

#### System packages

Some Python packages need a system library or tool: `graphviz`,
`poppler-utils` (for `pdf2image`), `tesseract-ocr`, `libgl1` (OpenCV),
fonts for matplotlib, `ffmpeg`... List the Debian packages your app needs in
a `packages.txt`, as on Streamlit Community Cloud, next to your main file or
in the repository root (searched like the dependency file):

```text
# PDF to image
poppler-utils
graphviz
```

One package name per line; blank lines and `#` comments are fine. Your admin
decides which packages apps may install:

- if **every** package is on the platform's allowlist, the build installs
  them (from the base image's Debian release, without recommended packages)
  before your Python dependencies;
- if **any** isn't, the build fails, and its log names the packages that
  aren't allowed and lists the ones that are. Remove them, or ask your admin
  to allow them;
- if the platform allows no packages at all (the default), `packages.txt` is
  ignored with a warning and the build goes on without them.

Package names only: no versions (`graphviz=2.42`), architectures or
wildcards. The packages are part of your app's image, so they show up in its
vulnerability scan, and installing them adds a little to each build. Your
app still runs as a non-root user on a read-only filesystem: tools that
write next to themselves need a writable path such as `/tmp` or `$HOME`.

### App runtime facts

- Your working directory is the repository root; use relative paths for data
  files.
- Streamlit apps and Python web apps are served on port `$PORT` (8501): a
  Python web app must listen there, on all interfaces.
- The filesystem is read-only except `/tmp` and `$HOME`; anything written is
  lost on restart, except in the app's persistent volume, if it has one
  (below).
- Default resources per app: ~1 CPU / 2 GiB memory (platform-configurable).
  The app is restarted if it exceeds its memory limit.
- Your repo's `.dockerignore` is honored for Streamlit and Python web apps: files it
  excludes are not copied into the app (handy for local data or a `.venv`).
  It is **not** applied to static sites, whose whole repository is
  available to the build.
- Your repo's `.streamlit/config.toml` (repo root) is honored — except a few
  locked options (error details hidden from viewers, XSRF protection on).
  (Streamlit apps.)

### Python web apps (Gradio, Dash, FastAPI…)

Pick **Python web app** as the app type to run anything that a Python
command serves over HTTP and websockets: Gradio, Dash, Panel, Shiny for
Python, NiceGUI, or a FastAPI or Flask service next to your dashboards. It's
built like a Streamlit app (same [dependencies](#dependencies), from the
repository root, and [system packages](#system-packages)) and runs the same
way (sharing, sign-in, hibernation, storage, logs), started by your own
command:

![The New app dialog for a Python web app: the FastAPI template fills in the start command and health check path](images/python-app-create-dialog.png)

- **Framework** fills in the start command for the common ones (you can
  edit it):

  | Framework | Start command | Your code |
  |---|---|---|
  | Gradio | `env GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=$PORT python app.py` | `app.py` calls `demo.launch()` |
  | Dash | `gunicorn app:server --bind 0.0.0.0:$PORT` | `server = app.server`; `gunicorn` in your dependencies |
  | Panel | `panel serve app.py --address 0.0.0.0 --port $PORT --allow-websocket-origin=*` | `.servable()` |
  | Shiny for Python | `shiny run app.py --host 0.0.0.0 --port $PORT` | `app` in `app.py` |
  | FastAPI | `uvicorn main:app --host 0.0.0.0 --port $PORT` | `app = FastAPI()` in `main.py` |
  | Flask | `gunicorn app:app --bind 0.0.0.0:$PORT` | `gunicorn` in your dependencies |

- **Start command** runs from the repository root, **without a shell**: it's
  split into words like a shell would (quotes work), but pipes, `&&`,
  redirections and variables don't — except `$PORT`, replaced by the port
  the app must listen on, on all interfaces (`0.0.0.0`). Set environment
  variables with `env NAME=value command…`. Changing it rebuilds the app.
- **Health check path** (default `/`) must answer 200 once the app is ready:
  the platform checks it to know when the app can take traffic, and restarts
  the app if it stops answering. Pick a cheap page (`/healthz`, or `/docs`
  for FastAPI). Changing it restarts the app, without a rebuild.
- **Secrets** are the same TOML, in the file named by `ORBITAL_SECRETS_FILE`
  (`/etc/orbital/secrets.toml`; the variable is set when the app has
  secrets):

  ```python
  import os, tomllib
  with open(os.environ["ORBITAL_SECRETS_FILE"], "rb") as f:
      secrets = tomllib.load(f)
  ```

- **Path routing**: on platforms configured for it (`<apps-domain>/app/<slug>`),
  the prefix is in `ORBITAL_BASE_PATH` and `SCRIPT_NAME` (gunicorn honours
  the latter). Pass it to your framework, e.g. `demo.launch(root_path=...)`
  in Gradio or `FastAPI(root_path=...)`; a framework that can't serve under a
  prefix may not work there. Subdomain routing needs nothing.
- In a monorepo, point your server at the app's directory from the root,
  e.g. `uvicorn --app-dir services/api main:app …`; the dependency file is
  still the root's.

### Persistent storage

Where your platform offers it (the field shows in **New app** only then), a
Streamlit app or Python web app can have a volume of its own: a SQLite database, uploaded
files, a cache worth keeping. Ask for a size when you create the app, or add
one later in **Settings → Persistent storage**, up to the platform's maximum
shown there.

- It's mounted at `/data`, and its path is in the `ORBITAL_DATA_DIR`
  environment variable:

  ```python
  import os, sqlite3
  db = sqlite3.connect(os.path.join(os.environ["ORBITAL_DATA_DIR"], "app.db"))
  ```

- Its files survive restarts, redeploys and hibernation.
- It can **grow** (Settings, or `orbital apps update --storage-size`), never
  shrink. Adding or growing it restarts the app. If your platform's storage
  can't grow volumes, the app keeps its size and the activity feed says why.
- **Deleting the app deletes the volume and everything on it.** The delete
  dialog says so. The platform doesn't back volumes up: keep anything you
  can't lose elsewhere too, or ask your admin about volume snapshots.
- An app with storage redeploys with a few seconds of downtime: its volume
  can be attached to one pod at a time, so the old pod stops before the new
  one starts. Apps without storage keep switching over with no downtime.
- The Metrics tab shows how full it is, where the platform reports volume
  usage.
- Not offered to static sites.

## 2. Updating your app

- **On push**: in Settings → *Deploy webhook*, copy the webhook URL into your
  git host (GitHub/GitLab/Gitea → Webhooks, trigger on push). Every push to
  the tracked branch redeploys automatically; pushes to other branches and
  tags are ignored, and so is a push of the commit the app already runs. A
  push that arrives during a build is deployed by the next build, which
  starts as soon as the current one ends.
- **Webhook secret** (recommended): in the same section, *Generate secret*
  shows a secret once. Paste it into the webhook's *Secret* field (GitHub,
  Gitea) or *Secret token* (GitLab). From then on, deliveries that aren't
  signed with it are refused, so the webhook URL alone no longer lets
  anyone trigger a redeploy. *Rotate secret* replaces it (update the git
  host too); *Remove secret* accepts unsigned deliveries again.
- **By polling**: if your git host can't reach this cluster to deliver a
  webhook, enable *Poll for updates* in Settings instead — the platform
  periodically checks the tracked branch for new commits (default interval
  set by your admin) and redeploys when it has moved. You can shorten the
  interval, down to a platform-wide minimum shown in Settings.
- **Manually**: the **Redeploy** button rebuilds from the branch head.
- **Reboot** restarts the app without rebuilding (clears memory and
  `st.cache_*`).
- Changing branch / main file / Python version / start command in
  **Settings** triggers a rebuild; a new health check path only restarts
  the app. Changing *Repository access* doesn't: redeploy to build with the
  new credential.

![The Settings tab: tags, source, repository access, deploy webhook, polling, hibernation](images/user-app-settings.png)

## 3. Secrets

The **Secrets** tab holds TOML that your app reads via `st.secrets` —
identical to local development with `.streamlit/secrets.toml` (a Python web
app reads the file named by `ORBITAL_SECRETS_FILE`, see
[Python web apps](#python-web-apps-gradio-dash-fastapi)). Static sites have
no secrets:

```toml
api_key = "sk-..."

[db]
host = "db.internal"
password = "..."
```

Saving restarts the app (no rebuild). Never commit secrets to your repo; a
committed `secrets.toml` is shadowed and a warning is logged.

![The Secrets tab: the app's secrets as TOML](images/user-app-secrets.png)

## 4. Sharing your app

**Sharing** tab, *Viewer access*:

- **Public** — anyone with the URL can use the app. (On some platforms this
  is restricted to specific groups; the switch is greyed out if you are not
  allowed to publish publicly.)
- **Private** — viewers must sign in through the organization's identity
  provider; access is limited to the OIDC groups you list (empty list = any
  signed-in user). Changes apply live.

Private-app viewers hitting the URL are redirected to the login page; users
outside the allowed groups get a 403.

![The Sharing tab of a private app: allowed viewer groups and owner groups](images/console-sharing.png)

## 5. Ownership (who can manage the app)

*Sharing → Ownership* lists the **owner groups**: members of these groups see
the app in the console (and manage it, if they have the creator role).
You can add or remove co-owner groups, but must keep at least one group you
belong to — transferring an app entirely to another team is done by an admin.

## 6. Observing your app

- **Logs** tab: live runtime logs (Follow toggle, download).
- **Builds** tab: build history; click a row for that build's log.
- **Metrics** tab: CPU and memory over the last ~30 minutes, with the current
  value and its share of the app's limit. Memory climbing toward 100% means
  the app risks an out-of-memory restart — cache less or ask your admin for a
  higher tier. (Requires the cluster's metrics-server; if it's absent the tab
  says so.) For an app with persistent storage, a **Storage** stat shows how
  much of its volume is used, where the platform reports it.
- **Overview**: current state, commit, build times, ownership, visibility.

![The Builds tab with a build's log expanded](images/user-app-builds.png)

![The Metrics tab: CPU and memory over the last 30 minutes, against the app's limits](images/console-metrics.png)

![The Logs tab: the app's runtime log](images/user-app-logs.png)

## 7. Hibernation

Apps with no traffic for 12 hours (platform default) scale to zero and show
as **Sleeping**. The next visit to the app's URL wakes it automatically — the
visitor sees a "waking up" page for a few seconds while it starts back up,
then lands on the app. No sign-in beyond what the app normally requires.
An app's persistent volume, if it has one, keeps its files while it sleeps.

In Settings you can raise or lower your app's timeout — up to a
platform-wide maximum shown there — or turn hibernation off entirely if it
needs to stay warm (e.g. it's polled by another system).
A sleeping app can also be woken from the console with the **Wake now**
button on the app page.

## 8. Limits & good practices

- One dependency file; Python packages only.
- Files the app writes are lost on restart, except in its persistent volume
  (`$ORBITAL_DATA_DIR`) where the platform offers one. A volume isn't backed
  up and goes with the app: keep data you can't lose in external services
  (S3, databases, …).
- Webhook redeploys are rate-limited (bursts are coalesced).
- Keep memory below the app limit; cache with `st.cache_data` judiciously.
- A Streamlit app is a standard Streamlit script: the platform runs
  `streamlit run <main file>`. For anything else Python serves — a custom
  server, Gradio, Dash, FastAPI… — use a
  [Python web app](#python-web-apps-gradio-dash-fastapi): one command, one
  port (`$PORT`), no Procfile or Dockerfile.
