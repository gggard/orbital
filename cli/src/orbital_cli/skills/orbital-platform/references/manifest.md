# `orbital.toml`

An `orbital.toml` committed next to the app's code describes the app.
`orbital apply` creates it when its slug doesn't exist, or updates only the
settings that differ and redeploys. It never holds secrets.

## Make a repository deployable

1. **Pick the app type** from what the repository holds:

   | The repository has | `app_type` |
   |---|---|
   | a Streamlit script (`import streamlit`) | `streamlit` |
   | another Python web server: Gradio, Dash, Panel, Shiny, NiceGUI, FastAPI, Flask, Django... | `python` |
   | HTML files, or a JavaScript site built with npm (`package.json`) | `static` |

2. **Check the facts of this platform**: `orbital platform` lists the
   Python versions offered, whether apps can have storage and the limits.
   Use only those values.
3. **Write the manifest** (below), with only the keys of its type.
4. **Plan, show, apply**: `orbital apply -f orbital.toml --dry-run`, show the
   person the plan, then `orbital apply -f orbital.toml --wait`.

## Keys

Every type:

```toml
slug = "sales-dashboard"     # lowercase letters, digits, dashes; the app's URL
repo_url = "https://github.com/acme/sales-dashboard"   # or git@host:org/repo
branch = "main"
app_type = "streamlit"       # "streamlit", "python" or "static"

public = false               # true: anyone with the URL; false: sign-in required
allowed_groups = ["sales"]   # who may open a private app
owner_groups = ["sales-admins"]   # who may manage it
tags = ["team:sales"]
git_credential = "sales-gh"  # a private repository's credential, by name ("" for none)

[hibernate]
enabled = true
after_seconds = 3600         # within the platform's limit (orbital platform)

[poll]
enabled = false              # rebuild on new commits without a webhook
interval_seconds = 600
```

By type (the others are refused):

| Key | Types | Meaning |
|---|---|---|
| `main_file` | streamlit | the Streamlit script, relative to the repository root |
| `python_version` | streamlit, python | one of the platform's versions |
| `storage_size` | streamlit, python | a persistent volume at `$ORBITAL_DATA_DIR` (`/data`), e.g. `"1Gi"`, where the platform offers storage; it can grow, never shrink |
| `start_command` | python | required: the command that serves the app (below) |
| `health_path` | python | a path that answers 200 once the app is ready (default `/`) |
| `build_command` | static | an npm build, e.g. `"npm run build"` (needs `package.json` at the root) |
| `output_dir` | static | the directory served (default `.`, the repository root) |

`slug` and `app_type` can't change once the app exists: `apply` refuses.
To change the type, `orbital apps clone APP NEW --type python`, then delete
the original once the clone works (ask first).

## Streamlit

```toml
slug = "sales-dashboard"
repo_url = "https://github.com/acme/sales-dashboard"
branch = "main"
app_type = "streamlit"
main_file = "app.py"
python_version = "3.12"
```

The platform runs `streamlit run <main_file>`. Streamlit is preinstalled;
list it in the dependencies only to pin a version.

## Python web app

```toml
slug = "pricing-api"
repo_url = "https://github.com/acme/pricing-api"
branch = "main"
app_type = "python"
start_command = "uvicorn main:app --host 0.0.0.0 --port $PORT"
health_path = "/healthz"
```

`start_command` runs from the repository root **without a shell**: no
pipes, `&&`, redirections or variables, except `$PORT`, which the platform
replaces with the port to listen on. The app must listen on `0.0.0.0`
(all interfaces), not `127.0.0.1`. Set variables with `env NAME=value
command`. Common commands:

| Framework | `start_command` | `health_path` |
|---|---|---|
| Gradio | `env GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=$PORT python app.py` | `/` |
| Dash | `gunicorn app:server --bind 0.0.0.0:$PORT` | `/` |
| Panel | `panel serve app.py --address 0.0.0.0 --port $PORT --allow-websocket-origin=*` | `/` |
| Shiny for Python | `shiny run app.py --host 0.0.0.0 --port $PORT` | `/` |
| FastAPI, NiceGUI | `uvicorn main:app --host 0.0.0.0 --port $PORT` | `/healthz` or `/docs` |
| Flask | `gunicorn app:app --bind 0.0.0.0:$PORT` | `/` |

`health_path` must answer 200 within about 50 seconds of the start, then
keep answering: three failed checks in a row restart the app. The server
(`gunicorn`, `uvicorn`...) must be in the dependencies.

If `orbital platform` shows an `app_url_template` with a path (e.g.
`https://apps.example.com/app/{slug}/`), the platform routes by path: the
app is served under that prefix, given in `ORBITAL_BASE_PATH` and
`SCRIPT_NAME`, and must build its links with it.

## Static site

```toml
slug = "docs-site"
repo_url = "https://github.com/acme/docs-site"
branch = "main"
app_type = "static"
build_command = "npm run build"
output_dir = "dist"
```

Without `build_command`, `output_dir` is served as it is. With it, the build
runs `npm ci` (or `npm install`) then the command, with Node.js 24 unless
the admin chose another image (`builds.nodeImage`). A static site has no
secrets, no storage and no Python.

## What the build looks for

For streamlit and python apps, **exactly one** dependency file, next to the
main file first, then at the repository root (python apps: the root only):

1. `uv.lock` with `pyproject.toml` (exact versions, recommended)
2. `requirements.txt`
3. `pyproject.toml`

`Pipfile` and conda's `environment.yml` aren't supported: the build fails.
With no dependency file the build goes on with the base image's packages
only, and the app usually fails at import.

Debian packages (`graphviz`, `poppler-utils`, `libgl1`...) go in a
`packages.txt`, one name per line, searched like the dependency file. The
platform's admin decides which are allowed; a package that isn't makes the
build fail and its log lists the allowed ones.

At run time: the working directory is the repository root, only `/tmp`,
`$HOME` and the volume (if any) are writable, and secrets are in
`st.secrets` (streamlit) or the TOML file named by `ORBITAL_SECRETS_FILE`
(python). `.dockerignore` is honoured, except for static sites.

## How `apply` plans

`orbital apply -f orbital.toml --dry-run -o json` prints the plan without
changing anything:

```json
{"action": "update", "slug": "sales-dashboard",
 "changes": {"public": {"from": true, "to": false}},
 "redeploy": true, "reason": "..."}
```

`action` is `create`, `update` or `none`. Then `orbital apply -f
orbital.toml --wait` does it. `--no-redeploy` changes settings without
redeploying (a change that needs a rebuild, such as `branch` or
`python_version`, still rebuilds).

A **pinned** app (after a rollback) is not redeployed by `apply`: a
settings change still rebuilds, of the pinned commit. A new `branch` or
`repo_url` unpins it. Removing `storage_size` from the manifest leaves the
volume as it is.
