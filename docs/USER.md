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
2. Click **New app** and paste your repository's URL first — any reachable
   git host: `https://host/org/repo`, or for SSH `git@host:org/repo`. The
   platform looks into the repository right away and says what it found,
   e.g. *Reachable · public · branch main · found app.py and
   requirements.txt*, or why it couldn't read it (not found, private, host
   unreachable…). That check only helps: you can deploy whatever it says.
   It fills in the rest, and you can change any of it (what you change
   stays as you set it):
   - **App type**: *Streamlit*, *Python web app* (see
     [Python web apps](#python-web-apps-gradio-dash-fastapi)) or *Static
     site*; the one the repository looks like is marked *detected*.
   - **Name** — from the repository's name; it becomes your URL, shown
     below the field (`<name>.<apps-domain>`, or `<apps-domain>/app/<name>`
     on platforms configured for path routing). Lowercase letters, digits,
     dashes.
   - For a Streamlit app, the **main file** (the Streamlit script the
     repository has, else `streamlit_app.py`), relative to the repository
     root, and the **Python version**.
   - **Who can open it**: *Anyone with the link*, or *Only some groups*
     (then pick the viewer groups).
   - Under the collapsed rows: optional **secrets** (TOML); the **branch**
     (the repository's default branch), **tags** and optional **persistent
     storage**, e.g. `1Gi`, if your platform offers it (see
     [Persistent storage](#persistent-storage)); **repository access** —
     *None* for a public repository; for a private one, a credential (see
     [Private repositories](#private-repositories)). This row opens by
     itself when the repository asks for a credential.

   ![The New app dialog: the repository check found a Streamlit app and filled in its name and main file](images/user-new-app-dialog.png)

   The *orbital.toml* link at the bottom shows the same app as an
   [`orbital.toml`](CLI.md#declarative-apps-orbitaltoml) for `orbital apply`,
   ready to copy (secrets are never in it).

3. Click **Deploy *name***. You land on the app page; the state chip walks through
   *queued → building → deploying → running*. The Builds tab streams the
   build log. First builds typically take 1–3 minutes.

![An app's Overview tab: the Live card (deployed build, restarts, CPU and memory), its recent deploys and its source](images/app-detail.png)

### Private repositories

A private repository needs a **git credential**: an HTTPS token, or an SSH
deploy key. Pick one under *Repository access* in the New app dialog (or in
**Settings → Source → Repository access** for an existing app), or choose *New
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

- **Framework** fills in the start command and health check path for the
  common frameworks (you can edit both); *Other (custom command)* leaves
  them to you. Each framework has its own section below, with a complete
  example.

  | Framework | Template | Start command | Health check path | Path routing |
  |---|---|---|---|---|
  | [Gradio](#gradio) | Gradio | `env GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=$PORT python app.py` | `/` | `root_path` |
  | [Dash](#dash) | Dash | `gunicorn app:server --bind 0.0.0.0:$PORT` | `/` | `requests_pathname_prefix` |
  | [Panel](#panel) | Panel | `panel serve app.py --address 0.0.0.0 --port $PORT --allow-websocket-origin=*` | `/` | start with `pn.serve(prefix=...)` |
  | [Shiny for Python](#shiny-for-python) | Shiny for Python | `shiny run app.py --host 0.0.0.0 --port $PORT` | `/` | mount the app under the prefix |
  | [NiceGUI](#nicegui) | Other | `uvicorn main:app --host 0.0.0.0 --port $PORT` | `/` | `ui.run_with(mount_path=...)` |
  | [FastAPI](#fastapi) | FastAPI | `uvicorn main:app --host 0.0.0.0 --port $PORT` | `/docs` (better: `/healthz`) | `root_path` |
  | [Flask](#flask) | Flask | `gunicorn app:app --bind 0.0.0.0:$PORT` | `/` | nothing to do |

- **Start command** runs from the repository root, **without a shell**: it's
  split into words like a shell would (quotes work), but pipes, `&&`,
  redirections and variables don't — except `$PORT`, replaced by the port
  the app must listen on, on all interfaces (`0.0.0.0`). Set environment
  variables with `env NAME=value command…`. Changing it rebuilds the app.
- **Health check path** (default `/`) must answer 200 once the app is ready:
  the platform checks it to know when the app can take traffic, and restarts
  the app if it stops answering. It must answer within about 50 seconds of
  the app starting (the first check is after 20 seconds, then every 15; three
  failures in a row restart the app). Pick a cheap page (`/healthz`, or
  `/docs` for FastAPI). Changing it restarts the app, without a rebuild.
- **Secrets** are the same TOML, in the file named by `ORBITAL_SECRETS_FILE`
  (`/etc/orbital/secrets.toml`; the variable is set when the app has
  secrets):

  ```python
  import os, tomllib
  with open(os.environ["ORBITAL_SECRETS_FILE"], "rb") as f:
      secrets = tomllib.load(f)
  ```

- **Path routing**: on platforms configured for it (`<apps-domain>/app/<slug>`),
  the app is served under a prefix, and requests reach it **with** the prefix
  (`/app/<slug>/...`): the app must serve its pages there and build its links
  and websocket URLs with it. The prefix is in `ORBITAL_BASE_PATH` and
  `SCRIPT_NAME` (gunicorn honours the latter). The examples below read
  `ORBITAL_BASE_PATH`, so the same code works with and without path routing;
  a framework that can't serve under a prefix may not work there. Subdomain
  routing (`<slug>.<apps-domain>`) needs nothing.
- **Read-only files**: your code runs as a non-root user and only `/tmp`,
  `$HOME` and the app's [persistent storage](#persistent-storage) (`/data`)
  are writable. A framework that writes next to your code (a cache, a
  storage file) must be pointed at one of those.
- In a monorepo, point your server at the app's directory from the root,
  e.g. `uvicorn --app-dir services/api main:app …`; the dependency file is
  still the root's.

The examples below were checked with the versions in their
`requirements.txt`, started with the exact command shown, with and without
path routing, as a non-root user on read-only files. Pin the versions you
test with.

#### Gradio

[Gradio](https://www.gradio.app) builds a web UI around a Python function
(a model demo, a form, a chatbot).

Repository:

```text
app.py
requirements.txt
```

`requirements.txt`:

```text
gradio==6.33.0
```

`app.py`:

```python
import os

import gradio as gr


def greet(name: str) -> str:
    return f"Hello, {name}!"


demo = gr.Interface(fn=greet, inputs="text", outputs="text", title="Greeter")

# root_path: the prefix under path routing ("" otherwise)
demo.launch(root_path=os.environ.get("ORBITAL_BASE_PATH", ""))
```

In **New app**, pick *Python web app* and the **Gradio** template:

- Start command: `env GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=$PORT python app.py`
- Health check path: `/`

Or with the CLI, in `orbital.toml`:

```toml
app_type = "python"
start_command = "env GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=$PORT python app.py"
health_path = "/"
```

Good to know:

- `GRADIO_SERVER_NAME` and `GRADIO_SERVER_PORT` make `demo.launch()` listen
  on all interfaces and on the app's port; don't pass `server_name` or
  `server_port` in the code, or pass the same values.
- Don't use `share=True`: the platform already gives the app its URL.
- Gradio sends usage analytics when it starts. To turn them off, add
  `GRADIO_ANALYTICS_ENABLED=False` after `env` in the start command.
- Uploaded files and temporary outputs go to `/tmp/gradio`, which is
  writable and emptied on restart.
- `demo.launch()` only starts serving once everything before it has run:
  the app must answer within about 50 seconds of starting (see *Health check
  path* above). Load a model once, at start, rather than on every request,
  keep it within the app's memory limit, and prefer models that load
  quickly.

#### Dash

[Dash](https://dash.plotly.com) builds dashboards with Plotly charts and
callbacks. It runs on Flask, served here by gunicorn.

Repository:

```text
app.py
requirements.txt
```

`requirements.txt`:

```text
dash==4.5.2
gunicorn==27.0.1
```

`app.py`:

```python
import os

from dash import Dash, Input, Output, dcc, html

# requests_pathname_prefix: the prefix under path routing, "/" otherwise
app = Dash(__name__, requests_pathname_prefix=os.environ.get("ORBITAL_BASE_PATH", "") + "/")
server = app.server  # the Flask app gunicorn runs

app.layout = html.Div([
    html.H1("Sales dashboard"),
    dcc.Input(id="name", value="world"),
    html.P(id="greeting"),
])


@app.callback(Output("greeting", "children"), Input("name", "value"))
def greet(name):
    return f"Hello, {name}!"
```

In **New app**, pick *Python web app* and the **Dash** template:

- Start command: `gunicorn app:server --bind 0.0.0.0:$PORT`
- Health check path: `/`

```toml
app_type = "python"
start_command = "gunicorn app:server --bind 0.0.0.0:$PORT"
health_path = "/"
```

Good to know:

- `server = app.server` is what `app:server` in the command refers to:
  module `app` (`app.py`), variable `server`.
- `gunicorn` must be in your dependencies; it isn't in Dash's.
- Under path routing, gunicorn removes the prefix from the request path
  (from `SCRIPT_NAME`), and `requests_pathname_prefix` makes Dash put it
  back in the page's URLs. Use `dash.get_relative_path("/page")` for links
  between pages.
- Don't use `app.run()` (Dash's development server) in the start command.
- gunicorn ends a request that takes more than 30 seconds; for slow
  callbacks, add `--timeout 120` to the command.

#### Panel

[Panel](https://panel.holoviz.org) builds dashboards and data apps from
notebooks and Python scripts, on Bokeh.

Repository:

```text
app.py
requirements.txt
```

`requirements.txt`:

```text
panel==1.11.2
```

`app.py`, served with `panel serve` (the **Panel** template):

```python
import panel as pn

slider = pn.widgets.IntSlider(name="Value", start=0, end=10)
pn.Column("# Panel demo", slider, pn.bind(lambda v: f"Squared: {v * v}", slider)).servable()
```

- Start command: `panel serve app.py --address 0.0.0.0 --port $PORT --allow-websocket-origin=*`
- Health check path: `/`

```toml
app_type = "python"
start_command = "panel serve app.py --address 0.0.0.0 --port $PORT --allow-websocket-origin=*"
health_path = "/"
```

**Under path routing**, `panel serve` needs the prefix on its command line
(`--prefix`), which the start command can't read from the environment.
Start the server from your code instead, which works with both routings:

```python
import os

import panel as pn


def page():
    slider = pn.widgets.IntSlider(name="Value", start=0, end=10)
    return pn.Column("# Panel demo", slider, pn.bind(lambda v: f"Squared: {v * v}", slider))


pn.serve(
    page,
    address="0.0.0.0",
    port=int(os.environ["PORT"]),
    prefix=os.environ.get("ORBITAL_BASE_PATH", ""),
    allow_websocket_origin=["*"],
    show=False,
)
```

with the start command `python app.py` (template *Other*) and the health
check path `/`.

Good to know:

- `.servable()` marks what `panel serve` shows; `pn.serve(page, ...)` calls
  `page()` for each visitor instead.
- `--allow-websocket-origin=*` (or `allow_websocket_origin=["*"]`) is
  needed: Bokeh refuses websocket connections from a host it doesn't know,
  and the app is reached through the platform's host name. Sign-in and
  sharing still apply.
- With `panel serve app.py`, the app's page is `/app` (after the file's
  name), and `/` redirects there.

#### Shiny for Python

[Shiny for Python](https://shiny.posit.co/py/) builds reactive apps, as in
R's Shiny. The example uses Shiny Core (`App(app_ui, server)`).

Repository:

```text
app.py
requirements.txt
```

`requirements.txt`:

```text
shiny==1.9.0
```

`app.py`:

```python
import os

from shiny import App, render, ui

app_ui = ui.page_fluid(
    ui.h2("Shiny demo"),
    ui.input_slider("n", "N", 0, 100, 20),
    ui.output_text_verbatim("txt"),
)


def server(input, output, session):
    @render.text
    def txt():
        return f"n*2 is {input.n() * 2}"


app = App(app_ui, server)

# under path routing, serve the app under its prefix
if os.environ.get("ORBITAL_BASE_PATH"):
    from starlette.applications import Starlette
    from starlette.routing import Mount

    app = Starlette(routes=[Mount(os.environ["ORBITAL_BASE_PATH"], app=app)])
```

In **New app**, pick *Python web app* and the **Shiny for Python** template:

- Start command: `shiny run app.py --host 0.0.0.0 --port $PORT`
- Health check path: `/`

```toml
app_type = "python"
start_command = "shiny run app.py --host 0.0.0.0 --port $PORT"
health_path = "/"
```

Good to know:

- `shiny run app.py` runs the variable `app` in `app.py`.
- Shiny keeps each visitor's session in the app's process and talks to the
  browser over a websocket; the platform keeps websocket connections open
  for up to an hour of inactivity.
- The last block is only needed under path routing; it's harmless
  otherwise.

#### NiceGUI

[NiceGUI](https://nicegui.io) builds web UIs in Python, with Vue and
Quasar components. There's no template: pick *Other (custom command)*.
Mount it on a FastAPI app and serve that with uvicorn, which works with and
without path routing.

Repository:

```text
main.py
requirements.txt
```

`requirements.txt`:

```text
nicegui==4.1.0
```

`main.py`:

```python
import os

from fastapi import FastAPI
from nicegui import ui

app = FastAPI()


@ui.page("/")
def index():
    ui.label("NiceGUI demo")
    slider = ui.slider(min=0, max=10, value=3)
    ui.label().bind_text_from(slider, "value", lambda v: f"Value: {v}")


# mount_path: the prefix under path routing, "/" otherwise
ui.run_with(app, mount_path=os.environ.get("ORBITAL_BASE_PATH") or "/")
```

- Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`
- Health check path: `/`

```toml
app_type = "python"
start_command = "uvicorn main:app --host 0.0.0.0 --port $PORT"
health_path = "/"
```

Good to know:

- `ui.run(...)` with `root_path` does **not** work under path routing (its
  pages and assets aren't found under the prefix); use `ui.run_with` as
  above.
- NiceGUI's `app.storage.user` and `app.storage.general` are saved in a
  `.nicegui` folder next to your code, which is read-only. Give the app
  [persistent storage](#persistent-storage) and point NiceGUI at it with
  `env NICEGUI_STORAGE_PATH=/data/nicegui uvicorn main:app …`, or keep that
  data elsewhere. `app.storage.user` also needs a `storage_secret` in
  `ui.run_with(...)`: keep it in your [secrets](#3-secrets).
- Like Shiny, NiceGUI keeps each visitor's state in the process, over a
  websocket.

#### FastAPI

[FastAPI](https://fastapi.tiangolo.com) builds APIs (a model behind an
HTTP endpoint, a backend for your dashboards), served by uvicorn.

Repository:

```text
main.py
requirements.txt
```

`requirements.txt`:

```text
fastapi==0.165.1
uvicorn==0.55.0
```

`main.py`:

```python
import os

from fastapi import FastAPI

# root_path: the prefix under path routing ("" otherwise)
app = FastAPI(root_path=os.environ.get("ORBITAL_BASE_PATH", ""))


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


@app.get("/hello/{name}")
def hello(name: str) -> dict:
    return {"message": f"Hello, {name}!"}
```

In **New app**, pick *Python web app* and the **FastAPI** template:

- Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`
- Health check path: `/docs` from the template; with a `/healthz` route as
  above, use `/healthz`, which is cheaper.

```toml
app_type = "python"
start_command = "uvicorn main:app --host 0.0.0.0 --port $PORT"
health_path = "/healthz"
```

Good to know:

- `uvicorn` must be in your dependencies; it isn't in FastAPI's.
- The interactive docs are at `/docs` (`/app/<slug>/docs` under path
  routing). Their page loads Swagger UI from `cdn.jsdelivr.net` in the
  viewer's browser.
- **Calling a private app from code**: a private app is behind the
  platform's browser sign-in ([Sharing](#4-sharing-your-app)), so scripts and other services can't call it with a plain HTTP request.
  For an API that other programs call, make the app public and check a
  token of your own (kept in your [secrets](#3-secrets)), or ask your admin.
- For several worker processes, add `--workers 2` to the command, within
  the app's CPU and memory limits.

#### Flask

[Flask](https://flask.palletsprojects.com) builds web pages and small APIs,
served here by gunicorn.

Repository:

```text
app.py
requirements.txt
```

`requirements.txt`:

```text
flask==3.1.3
gunicorn==27.0.1
```

`app.py`:

```python
from flask import Flask, url_for

app = Flask(__name__)


@app.get("/")
def index():
    return f'<h1>Flask demo</h1><a href="{url_for("hello", name="world")}">say hello</a>'


@app.get("/hello/<name>")
def hello(name):
    return f"<p>Hello, {name}!</p>"


@app.get("/healthz")
def healthz():
    return "ok"
```

In **New app**, pick *Python web app* and the **Flask** template:

- Start command: `gunicorn app:app --bind 0.0.0.0:$PORT`
- Health check path: `/` from the template, or `/healthz` with the route
  above.

```toml
app_type = "python"
start_command = "gunicorn app:app --bind 0.0.0.0:$PORT"
health_path = "/healthz"
```

Good to know:

- `app:app` is module `app` (`app.py`), variable `app`.
- `gunicorn` must be in your dependencies; it isn't in Flask's.
- Path routing needs nothing in the code: gunicorn reads the prefix from
  `SCRIPT_NAME`, and `url_for` builds links with it. Build links with
  `url_for`, not hard-coded `/...` paths.
- Don't use `flask run` or `app.run()` (the development server) in the
  start command.
- gunicorn ends a request that takes more than 30 seconds; add
  `--timeout 120` for slow pages, and `--workers 2` for more than one
  request at a time.

#### Other frameworks

Pick *Other (custom command)* and give any command that serves HTTP on
`$PORT` on all interfaces, from the repository root: a Starlette or Litestar
app with `uvicorn module:app --host 0.0.0.0 --port $PORT`, a Django project
with `gunicorn mysite.wsgi --bind 0.0.0.0:$PORT`, a script that
reads the `PORT` environment variable... Check that its health check path
answers 200, and, under path routing, that it serves its pages at
`ORBITAL_BASE_PATH`.

### Persistent storage

Where your platform offers it (the field shows in **New app** only then), a
Streamlit app or Python web app can have a volume of its own: a SQLite database, uploaded
files, a cache worth keeping. Ask for a size when you create the app, or add
one later in **Settings → Runtime & storage**, up to the platform's maximum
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

- **On push**: in Settings → *Automatic deploys*, copy the webhook URL into your
  git host (GitHub/GitLab/Gitea → Webhooks, trigger on push). Every push to
  the tracked branch redeploys automatically; pushes to other branches and
  tags are ignored, and so is a push of the commit the app already runs, and
  any push while the app is [pinned](#rolling-back). A
  push that arrives during a build is deployed by the next build, which
  starts as soon as the current one ends.
- **Webhook secret** (recommended): in the same section, *Generate secret*
  shows a secret once (it applies at once, without the save bar). Paste it into the webhook's *Secret* field (GitHub,
  Gitea) or *Secret token* (GitLab). From then on, deliveries that aren't
  signed with it are refused, so the webhook URL alone no longer lets
  anyone trigger a redeploy. *Rotate secret* replaces it (update the git
  host too); *Remove secret* accepts unsigned deliveries again.
- **By polling**: if your git host can't reach this cluster to deliver a
  webhook, choose *Webhook + polling* in Settings → *Automatic deploys* — the platform
  periodically checks the tracked branch for new commits (default interval
  set by your admin) and redeploys when it has moved. You can shorten the
  interval, down to a platform-wide minimum shown in Settings. The section
  also shows the last webhook delivery (when, what it did, its commit) and,
  while polling, the last check and its error if it failed.
- **Manually**: the **Redeploy** button rebuilds from the branch head.
  The CLI and the API can build a given commit instead
  (`orbital deploy APP --commit SHA`, a full 40-character commit id): the
  app is then pinned to it, as after a rollback.
- **Reboot** restarts the app without rebuilding (clears memory and
  `st.cache_*`).
- **Settings** has one save: change fields in any section, and a bar at
  the bottom lists them and saves them together (*Discard* drops them;
  leaving the tab or the page asks first). Changing the repository, branch,
  main file, Python version, build command, output directory or start
  command rebuilds the app (*Save and rebuild*); a new health check path or
  storage size only restarts it. Changing *Repository access* doesn't:
  redeploy to build with the new credential.

### Moving to another repository

When the repository is renamed, transferred, mirrored or moved to another
host, change **Repository** in Settings → *Source* (or `orbital apps update
APP --repo URL`, or `repo_url` in `orbital.toml`): the app keeps its URL,
webhook, build history, activity and persistent volume. Saving

- rebuilds the app from the branch head of the new repository (change the
  branch in the same save if it differs), and unpins a
  [pinned](#rolling-back) app;
- checks *Repository access* against the new URL: the credential must be
  for the new host (a token over `https://`, a deploy key over SSH) and read
  the branch. Choose another credential, or none for a public repository,
  before saving: it's saved with the repository;
- makes the earlier builds no longer redeployable: they come from the old
  repository (the *Builds* tab marks them *other repository*).

![Settings → Source with a new repository URL: what saving it does, and the unsaved-changes bar with Save and rebuild](images/user-app-move-repository.png)

The webhook URL doesn't change: add it to the new repository, and remove it
from the old one (or [rotate the webhook secret](#2-updating-your-app)):
until then, a push to the old repository's branch still redeploys the app,
from the new repository.

![The Settings tab: its sections listed on the left (source, automatic deploys, runtime and storage, tags, danger zone)](images/user-app-settings.png)

### Cloning an app, and changing its type

An app's **type** is fixed when it's created: a change would change
everything at once (its settings, secrets, storage, probes and image).
To change it, or to try a change without touching the running app (a
staging copy, another branch or repository), **clone** the app: in the
app's menu, *Clone* opens the *New app* dialog filled in from the app,
with an empty name and the type selectable.

The clone gets the app's repository, branch, type settings, access,
tags, hibernation and poll settings, its secrets (unless you untick
*Copy secrets*), its storage size (a new, empty volume: data isn't
copied) and its repository access (an app's own credential is copied as
the clone's own). It starts with no builds, its own webhook URL and no
webhook secret, and builds like any new app. To change an app's type,
clone it with the new type, check the clone, then delete the original.
A static site has no secrets and no storage: a static clone leaves them
out.

From the CLI: `orbital apps clone APP NEW_SLUG [--type TYPE] [--branch
B] [...] [--wait]`, where each option replaces the app's value
(`--no-secrets`, `--no-storage` and `--no-git-credential` leave those
out). Cloning needs the right to manage the app.

### Rolling back

When a release goes wrong, go back to an earlier build without rebuilding
it: in the **Builds** tab, *Roll back to this* on a succeeded build, then
confirm. The app runs that build's image again within seconds, the very
image it ran before. This works from any state but *building*: a failed
build, a crash-looping app, or a sleeping one, which wakes up.

![Rolling back to an earlier build from the Builds tab: the confirmation](images/user-app-rollback.png)

The app's latest five succeeded builds can be redeployed (your admin may
keep more or fewer), except those of a repository the app has
[moved from](#moving-to-another-repository). If the registry no longer has a build's image, the
rollback ends in *deploy failed* and says so; redeploy to build afresh.

After a rollback the app is **pinned** to that build's commit, so that the
next push doesn't undo the rollback:

- pushes to the branch and the git poll don't redeploy it (the webhook
  answers `ignored (the app is pinned ...)`);
- a settings change that rebuilds the app (main file, Python version,
  start command...) builds the pinned commit, not the branch head;
- **Redeploy** (or `orbital deploy`) unpins it and builds the head of the
  branch again, as does changing the branch or the repository.

The page says when the app is pinned, and the Overview's *Live* card says
when it serves an older build than the latest (*Serving an older build than
the latest (…)*), with the pin.

![A pinned app: the notice, and the Live card serving an older build than the latest](images/user-app-pinned.png)

From the CLI: `orbital rollback APP` redeploys the succeeded build before
the current one, `orbital rollback APP BUILD` a given one (`orbital builds
list APP` shows which can be redeployed), and `--wait` blocks until it runs.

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

The **Apps** page lists the apps you can see, as cards or as a table. Those
that need you come first, under **Needs attention**: a failed build or
rollout, with its error, *View build log*, *Redeploy* and what still serves;
a build in progress, with the stage it's at (fetch, detect, build, deploy).
Filter by state (*Failed*, *In progress*, *Running*, *Sleeping*, each with
its count), owner group or tag, or search by name, repository or tag.

![The Apps page: a failed build and a build in progress under Needs attention, the running apps below](images/console-apps.png)

On an app's page:

- **Overview**: the *Live* card (what's deployed and since when, restarts,
  CPU and memory against the limits, hibernation), the *Recent deploys*
  (roll back from there too) and the *Source* (repository, branch, how it
  deploys: webhook and its last delivery, or polling).
- **Builds** tab: the build history (commit, what triggered it, result,
  duration); click a row for that build's log, grouped by stage — *Fetch*
  (the clone), *Detect* (dependencies), *Build* (the image), *Deploy*. A
  failed build's log opens by itself at the stage that failed, its error
  lines highlighted; *Copy* and *Download* take the whole log. A failed
  build leaves the previous one serving: *Retry* builds it again.
- **Logs** tab: live runtime logs (Follow toggle, download).
- **Metrics** tab: CPU and memory over the last ~30 minutes, with the current
  value and its share of the app's limit. Memory climbing toward 100% means
  the app risks an out-of-memory restart — cache less or ask your admin for a
  higher tier. (Requires the cluster's metrics-server; if it's absent the tab
  says so.) For an app with persistent storage, a **Storage** stat shows how
  much of its volume is used, where the platform reports it.

![The Builds tab with a build's log open, grouped by stage](images/user-app-builds.png)

![A failed build: its log open at the Build stage, the dependency error highlighted, the previous build still serving](images/user-app-build-failed.png)

![The Metrics tab: CPU and memory over the last 30 minutes, against the app's limits](images/console-metrics.png)

![The Logs tab: the app's runtime log](images/user-app-logs.png)

### Keyboard shortcuts

In the console, the **Jump to an app or page** box in the top bar (or
**⌘K** on a Mac, **Ctrl+K** elsewhere) finds an app by part of its name, a
tag or an owner group, or a page (Apps, Credentials, My tokens, Admin).
**Enter** opens the app's page; **⌘Enter** / **Ctrl+Enter** opens the app
itself in a new tab. Your recent picks are listed first.

![The command palette: apps matching "ml", by name or tag, with their state](images/console-command-palette.png)

| Keys | Action |
|---|---|
| ⌘K / Ctrl+K | jump to an app or page |
| `/` | search the apps list |
| `g` then `a` | go to Apps |
| `g` then `c` | go to Credentials |
| `?` | list the shortcuts |

The single-key shortcuts don't fire while you type in a field.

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
