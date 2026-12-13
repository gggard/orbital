# Orbital — REST API Guide

Audience: developers who want to deploy and monitor apps programmatically
instead of (or alongside) the console. For CI pipelines and agents, the
[`orbital` CLI](CLI.md) wraps this API with waiting, JSON output and exit
codes. For the console-based flow see
[USER.md](USER.md); for local development see [DEVELOPMENT.md](DEVELOPMENT.md).

All endpoints are served by the control plane (default `http://localhost:8000`
in local dev; your platform's control-plane host in production) under
`/api/v1`. The full OpenAPI schema and an interactive explorer are always
available at `/docs`.

## Authentication

If your platform runs with auth disabled (`ORBITAL_UI_AUTH_ENABLED=false`,
the default for local dev — see [DEVELOPMENT.md](DEVELOPMENT.md)), every
request is treated as an admin with no credentials required. This is what
the examples below assume.

If your platform has auth enabled, the console itself uses a server-signed
session cookie (OIDC login via `GET /api/auth/login`), but scripts and
automation should use a **personal API token** instead:

1. Sign in to the console and open **My tokens** (account menu, top right),
   or call the endpoint directly once you have a session:

   ```bash
   curl -sX POST localhost:8000/api/v1/me/tokens \
     -H 'Content-Type: application/json' \
     -H 'Cookie: session=<your browser session cookie>' \
     -d '{"name": "ci", "ttl_days": 30}'
   ```

   The response's `token` field (`orbpat_...`) is shown **once** — copy it
   immediately, it can't be retrieved again. `ttl_days` is optional and
   defaults to (and is capped at) the platform's configured maximum
   (`ORBITAL_API_TOKEN_MAX_TTL_DAYS`, 90 days by default); requesting more
   is rejected with `422`.
2. Use it on every subsequent request as a bearer token — no session/cookie
   needed:

   ```bash
   curl -H "Authorization: Bearer $ORBITAL_TOKEN" localhost:8000/api/v1/apps
   ```

A token carries a snapshot of the groups you were in when you created it,
so its **role** (viewer/creator/admin) always reflects the platform's
*current* group→role mapping — but if you're later added to or removed from
an actual OIDC group, that only takes effect on your next token (or your
next browser sign-in). List (`GET /api/v1/me/tokens`) and revoke
(`DELETE /api/v1/me/tokens/{id}`) your own tokens from the console's **My
tokens** page or the API directly; revocation is immediate.

## Deploying an app

Create an app by pointing at a git repository. This schedules a build; the
app moves through `building → deploying → running` (poll `GET /apps/{id}` or
tail logs to watch it, see [Monitoring](#monitoring-an-app) below).

**Request body** (`AppCreate`): `slug` (DNS-safe, e.g. `my-app`), `repo_url`,
`branch` (default `main`), `app_type` (`streamlit`, `python` or `static`,
default `streamlit`; it can't change later, but a
[clone](#cloning-an-app-and-changing-its-type) can have another), `public` (default `true`), `allowed_groups`, `secrets_toml`,
`hibernate_enabled`, `hibernate_after_seconds`, `git_credential_id` (a
private repository, see [below](#deploying-from-a-private-repository)).

More fields depend on `app_type` and are rejected (422) for the other types:

- **`streamlit`**: `main_file` (default `streamlit_app.py`), `python_version`,
  `storage_size`.
- **`python`** (a Python web app: Gradio, Dash, Panel, Shiny, FastAPI,
  Flask…): `start_command` (required), `health_path` (default `/`),
  `python_version`, `storage_size`. See
  [Deploying a Python web app](#deploying-a-python-web-app).
- **`static`**: `build_command` (optional; unset serves the repo as-is,
  otherwise runs an npm build - requires a `package.json`), `output_dir`
  (default `.`; the directory served, or the build output directory when
  `build_command` is set). `secrets_toml` is not supported for static apps
  (rejected with 422) - there's no runtime process to consume it.

### Shell

```bash
BASE=http://localhost:8000/api/v1

curl -sX POST "$BASE/apps" \
  -H 'Content-Type: application/json' \
  -d '{
        "slug": "my-app",
        "repo_url": "https://github.com/streamlit/streamlit-example",
        "branch": "master",
        "main_file": "streamlit_app.py"
      }'
```

### Python

```python
import requests

BASE = "http://localhost:8000/api/v1"

resp = requests.post(
    f"{BASE}/apps",
    json={
        "slug": "my-app",
        "repo_url": "https://github.com/streamlit/streamlit-example",
        "branch": "master",
        "main_file": "streamlit_app.py",
    },
)
resp.raise_for_status()
app = resp.json()
print(app["id"], app["state"], app["url"])
```

### JavaScript

```js
const BASE = "http://localhost:8000/api/v1";

const resp = await fetch(`${BASE}/apps`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    slug: "my-app",
    repo_url: "https://github.com/streamlit/streamlit-example",
    branch: "master",
    main_file: "streamlit_app.py",
  }),
});
if (!resp.ok) throw new Error(`create failed: ${resp.status}`);
const app = await resp.json();
console.log(app.id, app.state, app.url);
```

### Deploying a static site

Same endpoint, `app_type: "static"` instead. With no `build_command`, the
repo's files are served as-is; with one, it runs in an npm build stage
(Node.js 24 by default; requires `package.json`) before the `output_dir` is served. The repo's
`.dockerignore` doesn't apply to static builds, so an `output_dir` it
excludes (a common case for `docs/`) is still served.

```bash
curl -sX POST "$BASE/apps" \
  -H 'Content-Type: application/json' \
  -d '{
        "slug": "my-static-site",
        "repo_url": "https://github.com/org/my-static-site",
        "app_type": "static",
        "build_command": "npm run build",
        "output_dir": "dist"
      }'
```

### Deploying a Python web app

Same endpoint, `app_type: "python"`, with the command that starts the app.
It's built like a Streamlit app (the dependency file and `packages.txt` from
the repository root) and runs `start_command` from the repository root,
**without a shell**: the server splits it into words like a shell would
(`shlex`) and replaces `$PORT` / `${PORT}` with the port the app must listen
on, on all interfaces. A command it can't split (an unclosed quote), with
control characters, longer than 500 characters or starting with an option is
refused (422). The probes request `health_path`. Secrets reach the app as
TOML in the file `ORBITAL_SECRETS_FILE` names; under path routing, the
prefix is in `ORBITAL_BASE_PATH` and `SCRIPT_NAME`.

```bash
curl -sX POST "$BASE/apps" \
  -H 'Content-Type: application/json' \
  -d '{
        "slug": "pricing-api",
        "repo_url": "https://github.com/org/pricing-api",
        "app_type": "python",
        "start_command": "uvicorn main:app --host 0.0.0.0 --port $PORT",
        "health_path": "/docs"
      }'
```

`PATCH /apps/{id}` with a new `start_command` rebuilds the app
(`pending_action: "deploy"`); a new `health_path` restarts it with the
current image (`restart_pending` until it has).

### Deploying from a private repository

Create a git credential, then give its id as `git_credential_id`. The
secret (`token`, or `private_key` with `known_hosts`) is write-only: no
response contains it. Attaching it tests access to the branch first
(`git ls-remote`): a wrong one answers 422 and nothing is created.

```bash
# an HTTPS token (kind "ssh_key" takes private_key and known_hosts instead);
# scope: "app" (default: this one app), "group" (+ owner_groups), "platform" (admins)
CRED=$(jq -n --arg t "$GITHUB_TOKEN" \
  '{name: "sales-gh", kind: "https_token", host: "github.com", token: $t}' |
  curl -sX POST "$BASE/git-credentials" -H 'Content-Type: application/json' -d @- | jq -r .id)

curl -sX POST "$BASE/apps" -H 'Content-Type: application/json' \
  -d "{\"slug\": \"sales\", \"repo_url\": \"https://github.com/acme/sales\", \"git_credential_id\": \"$CRED\"}"
```

`PATCH /apps/{id}` with another `git_credential_id` switches it (tested the
same way); an explicit `"git_credential_id": null` detaches it. Neither
rebuilds: the next deploy uses it. A new `repo_url` (below) tests the
credential again. `DELETE /git-credentials/{id}` answers
409 while an app uses it. A credential is only sent to its own `host`, and
tokens only over `https://` URLs.

### What the platform offers

`GET /platform` (any signed-in user) gives the facts that differ from one
platform to the next and that an app's settings depend on: the Python
versions the admin configured, how app URLs are formed, whether apps can
have persistent storage, every app's CPU and memory, and the hibernation
and git-poll limits. Read it before choosing `python_version`,
`storage_size`, `hibernate_after_seconds` or `poll_interval_seconds`.

```bash
curl -s "$BASE/platform"
# {"version": "0.7.0", "app_types": ["streamlit", "static", "python"],
#  "python_versions": ["3.12", "3.13"], "default_python_version": "3.12",
#  "app_url_template": "https://{slug}.apps.example.com",
#  "storage": {"enabled": true, "max_size": "10Gi"},
#  "app_resources": {"cpu_request": "250m", "cpu_limit": "1",
#                    "memory_request": "512Mi", "memory_limit": "2Gi"},
#  "hibernation": {"default_seconds": 43200, "max_seconds": 604800},
#  "git_poll": {"default_interval_seconds": 600, "min_interval_seconds": 60}}
```

`app_url_template` is an app's URL with `{slug}` for its slug.

### Inspecting a repository first

`POST /repos/inspect` reads a repository without creating anything and
says what an app made from it would look like: whether the control plane
can reach it, whether it needs a credential, its default branch, the app
type it looks like, its likely main files and the dependency file a build
would install from. The console's New app dialog calls it when a URL is
pasted. Whoever may create apps may call it (viewers get 403).

```bash
curl -sX POST "$BASE/repos/inspect" -H 'Content-Type: application/json' \
  -d '{"repo_url": "https://github.com/acme/forecast"}'
```

```json
{
  "reachable": true,
  "needs_credential": false,
  "default_branch": "main",
  "branch": "main",
  "detected_type": "streamlit",
  "main_file_candidates": ["app.py"],
  "dependency_file": "requirements.txt",
  "files_found": ["requirements.txt"],
  "warnings": [],
  "error": null,
  "error_code": null
}
```

The request takes `repo_url` (validated as for an app), and optionally
`branch` (the default branch otherwise) and `git_credential_id`.

- **No checkout.** The control plane runs `git ls-remote --symref` for the
  default branch, then fetches the branch head's file list (depth 1, no file
  contents), then the start of a few files: the Python files at the root
  and one directory down (for `import streamlit`), `requirements.txt` and
  `pyproject.toml`. Nothing is kept.
- **The build's rules.** `dependency_file`, `files_found` and `warnings`
  follow the build's `detect` step: the main file's directory first, then
  the root; `uv.lock` (with `pyproject.toml`) before `requirements.txt`
  before `pyproject.toml`; a Pipfile or conda file alone fails the build
  (a warning here); `packages.txt` is ignored where the platform allows no
  Linux packages.
- **The type** (`detected_type`): `streamlit` if a Python file imports
  streamlit (`main_file_candidates`: those files, the likeliest first,
  e.g. `streamlit_app.py`, `app.py`, never `pages/`); `static` for an
  `index.html` or a `package.json` at the root without a Python dependency
  file; `python` for Python files or a dependency file at the root
  (`main_file_candidates`: the root's Python files, for a start command);
  `null` when nothing fits.
- **Credentials.** A `git_credential_id` must be one you could give a new
  app (or your app's own), for the repository's host and transport
  (`422` otherwise, before any git command runs). An HTTPS repository is
  read without it first: the token is only sent if the host asks for one,
  so `needs_credential: false` means the repository is public. SSH
  repositories always need a deploy key, and are not tried without one.
  The credential reaches git through files, as for a build, and never
  appears in a response.
- **Errors.** A repository git can't read is still a `200`, with
  `reachable: false` (or `true` for a missing branch or an empty
  repository), a message in `error` and its kind in `error_code`: `auth`
  (private, or doesn't exist to the host: `needs_credential: true`),
  `not_found`, `host` (can't be reached), `tls` (certificate not trusted:
  see the admin's trusted CA certificates), `host_key`, `timeout`, `branch`,
  `empty` or `other`. `422` is an invalid URL, branch or credential; `403`
  a role that can't create apps or a credential you can't use; `429` the
  per-user rate limit (default 20 a minute, with `Retry-After`) or too many
  inspections at once.

### Changing the repository

`PATCH /apps/{id}` with another `repo_url` (validated as on create) moves
the app to that repository, keeping its id, URL, webhook, builds and volume.
It unpins the app (`pinned_commit: null`) and rebuilds it
(`pending_action: deploy`; during a build, the next build starts when it
ends), and is recorded in the activity log (`repository: <url>`).

The app's credential is tested against the new URL, with the new `branch`
if the same request changes it: its host and transport must fit
(`check_repo`) and it must read the branch. If it doesn't, the request
answers `422` and changes nothing, unless it also replaces the credential
(`git_credential_id`) or detaches it (`"git_credential_id": null`):

```bash
curl -sX PATCH "$BASE/apps/$APP_ID" -H 'Content-Type: application/json' \
  -d '{"repo_url": "https://gitlab.com/acme/sales", "git_credential_id": null}'
```

Each build records the repository it fetched (`repo_url` in
`GET /apps/{id}/builds`); only builds of the app's current repository are
`redeployable`. The webhook path and secret don't change: a push to the old
repository's tracked branch still redeploys the app (from the new
repository) until its webhook is removed or the secret rotated.

### Persistent storage

Where the platform offers it (`GET /me` says `storage_enabled`, with its
`storage_max_size`), a Streamlit or Python web app can have a volume of its own, mounted
at `/data` (`ORBITAL_DATA_DIR`): `storage_size` in `POST /apps` or
`PATCH /apps/{id}`, a whole size in `Mi`, `Gi` or `Ti` (e.g. `"1Gi"`) up to
that maximum. It can grow, never shrink (422), and adding or growing it
restarts the app (`restart_pending` until it has); `null` leaves it as it
is. Deleting the app deletes the volume and its data. 422 when the platform
doesn't offer storage, and for static apps.

```bash
curl -sX PATCH "$BASE/apps/$APP_ID" -H 'Content-Type: application/json' \
  -d '{"storage_size": "2Gi"}' | jq '.storage_size, .restart_pending'
```

If the cluster's StorageClass can't grow the volume, the app restarts on
its current one, `storage_size` goes back to that size, and the activity
feed says why.

### Redeploying, rebooting, waking

- `POST /apps/{id}/deploy` — rebuild and redeploy from the tracked branch's
  current head (same as the console's **Redeploy** button). 409 if a build is
  already in progress. With a body `{"commit": "<sha>"}` (a full
  40-character commit id), it builds that commit instead, and pins the app
  to it ([below](#rolling-back-and-pinned-apps)); without one, it unpins
  the app. A commit that isn't among the branch's last 50 is fetched by id,
  which GitHub, GitLab, Gitea and Forgejo allow; the build fails if the
  repository doesn't have it.
- `POST /apps/{id}/rollback` with `{"build_id": "..."}` — redeploy an
  earlier build ([below](#rolling-back-and-pinned-apps)).
- `POST /apps/{id}/reboot` — restart the running container without rebuilding
  (clears memory/`st.cache_*`). 409 unless the app is `running` or
  `deploy_failed`.
- `POST /apps/{id}/wake` — wake a hibernating app. 409 unless the app is
  `sleeping`.

```bash
curl -sX POST "$BASE/apps/$APP_ID/deploy"
curl -sX POST "$BASE/apps/$APP_ID/reboot"
curl -sX POST "$BASE/apps/$APP_ID/wake"
```

```python
requests.post(f"{BASE}/apps/{app_id}/deploy").raise_for_status()
```

```js
await fetch(`${BASE}/apps/${appId}/deploy`, { method: "POST" });
```

### Rolling back and pinned apps

`POST /apps/{id}/rollback` with `{"build_id": "..."}` redeploys one of the
app's earlier builds without rebuilding: its image, by digest. It answers
`202`; right away `current_build_id` names that build and
`pending_action` reads `rollback`, until the reconciler deploys it
(`deploying`, then `running`). It works from any state but `building`:

| Answer | When |
|---|---|
| `202` | the build is one of the app's latest succeeded builds: those with `redeployable: true` in `GET /apps/{id}/builds` (5 by default, `ORBITAL_ROLLBACK_BUILDS`) |
| `404` | the build isn't one of the app's |
| `409` | a build is in progress, the app is being deleted, or the build isn't redeployable (failed, older than the latest few, or [of another repository](#changing-the-repository)) |

If the registry no longer has the image, the rollout ends in
`deploy_failed` with an `ImagePullBackOff`/`ErrImagePull` error that says
the image may have been removed.

A rollback, and a deploy with a `commit`, **pin** the app: `pinned_commit`
holds the commit. While it's set, push webhooks answer `ignored (the app
is pinned to <sha>; deploy it to unpin it)`, the git poll skips the app, and
a settings change that rebuilds it builds the pinned commit. A deploy
without a `commit`, a new `branch` or a new `repo_url` unpins it.

```bash
# the builds that can be redeployed
curl -s "$BASE/apps/$APP_ID/builds" | jq '.[] | select(.redeployable) | {id, commit_sha}'
curl -sX POST "$BASE/apps/$APP_ID/rollback" -H 'Content-Type: application/json' \
  -d "{\"build_id\": \"$BUILD_ID\"}"
# build a given commit (pins the app), then the branch head again (unpins it)
curl -sX POST "$BASE/apps/$APP_ID/deploy" -H 'Content-Type: application/json' \
  -d '{"commit": "4f1c0de5e3b8a7d6c9f0e1d2c3b4a5f6e7d8c9b0"}'
curl -sX POST "$BASE/apps/$APP_ID/deploy"
```

### Cloning an app (and changing its type)

`POST /apps/{id}/clone` creates an app from another one's settings. The
body is `{"slug": "..."}` plus any `AppCreate` field to set instead of
the source's value; it answers `201` with the new app, which builds like
any new app.

- **Copied**: `repo_url`, `branch`, `app_type` and the type's fields,
  `python_version`, `public`, `allowed_groups`, `owner_groups`, `tags`,
  the hibernation and poll settings, the secrets, `storage_size` (a new,
  empty volume) and the git credential. A group or platform-wide
  credential is reused if you may attach it and it fits the clone's
  repository; an app's own credential (scope `app`) is copied as the
  clone's own (named after the clone). Its access is tested, as on create.
- **Not copied**: builds and images, scans, views and activity,
  `pinned_commit`, the webhook token (the clone gets its own) and secret,
  the volume's data.
- An explicit `null` means the `AppCreate` default rather than the
  source's value: `"secrets_toml": null` copies no secrets,
  `"storage_size": null` no volume, `"git_credential_id": null` no
  credential (a public repository).
- The result is checked like `POST /apps`. A clone with another
  `app_type` drops the source's build settings the new type doesn't take
  (e.g. `main_file` for `static`); a `python` clone needs a
  `start_command`. Secrets and storage hold data, so they are never
  dropped silently: a `static` clone of an app that has them answers 422
  until the body sets them to `null`.

| Answer | When |
|---|---|
| `201` | the clone is created |
| `403` | your role, a public clone where publishing is restricted, or `owner_groups` without one of your groups |
| `404` | an app you can't see |
| `409` | the slug is in use |
| `422` | the clone isn't a valid app, or the source's git credential doesn't fit it or isn't one you may use (set `git_credential_id`) |

Cloning needs the right to *manage* the source (its secrets are copied),
with the creator role. Both apps' activity records it (`cloned from` /
`cloned to`).

```bash
# a staging copy of an app, on another branch
curl -sX POST "$BASE/apps/$APP_ID/clone" -H 'Content-Type: application/json' \
  -d '{"slug": "sales-staging", "branch": "staging"}'
# change a Streamlit app into a Python web app: clone it, then delete the original
curl -sX POST "$BASE/apps/$APP_ID/clone" -H 'Content-Type: application/json' \
  -d '{"slug": "sales-v2", "app_type": "python", "start_command": "python app.py"}'
```

### Push webhook

Automatic redeploy-on-push is available too: each app has a
`webhook_path` (returned in `AppOut`); point your git host's push webhook at
`POST /webhooks/apps/{app_id}/{token}` and pushes to the tracked branch
redeploy without any polling. Every delivery gets a `202` whose `status`
says what happened:

| Delivery | `status` |
|---|---|
| a push to the tracked branch (GitHub, GitLab, Gitea, Forgejo) | `deploy scheduled` |
| the same, while the app is building | `deploy scheduled after the current build` (the next build starts when this one ends) |
| a push to another branch, a tag, a deleted branch | `ignored (...)` |
| a push of the commit the app already runs (or is building) | `ignored (... is already deployed)` |
| anything but another event, while the app is [pinned](#rolling-back-and-pinned-apps) | `ignored (the app is pinned to ...)` |
| another event (`ping`, pull requests, `Tag Push Hook`...) | `ignored (<event> event)` |
| any other body (a generic sender, `curl -X POST`) | `deploy scheduled` |

Payloads larger than 5 MiB get a `413`.

**Last delivery.** `AppOut.last_webhook` records the app's latest delivery
with its token (`null` until one arrives): `at`, `outcome` and `commit`, the
pushed commit (a full id) when the payload names one (`after`, as git hosts
send it). A delivery with a wrong token (`404`) or over the rate limit
(`429`) isn't recorded.

| `outcome` | The delivery |
|---|---|
| `accepted` | scheduled a deploy (also a generic sender's, with `commit: null`) |
| `ignored_event` | was another event than a push (`ping`...) |
| `ignored_branch` | pushed another branch, or a tag |
| `branch_deleted` | deleted the tracked branch |
| `already_current` | pushed the commit the app already runs or is building |
| `pinned` | arrived while the app is [pinned](#rolling-back-and-pinned-apps) |
| `app_deleting` | arrived while the app is being deleted |
| `bad_signature` | wasn't signed with the webhook secret (answered `401`; no `commit`: the body isn't trusted) |
| `secret_unreadable` | couldn't be checked: the secret doesn't decrypt with the platform's key (answered `503`) |

```bash
curl -s "$BASE/apps/$APP_ID" | jq '.last_webhook'
# {"at": "2026-12-05T09:12:44Z", "outcome": "accepted", "commit": "f2777fb..."}
```

**Webhook secret.** `POST /apps/{id}/webhook-secret` generates a secret
(replacing any previous one) and returns it once, as `{"secret": "..."}`;
`AppOut.webhook_secret_set` then reads `true`. From then on a delivery must
carry one of the git hosts' signatures, or it gets a `401`:

- `X-Hub-Signature-256: sha256=<hex>` (GitHub, Gitea, Forgejo), or
  `X-Gitea-Signature` / `X-Forgejo-Signature` / `X-Gogs-Signature: <hex>`,
  the HMAC-SHA256 of the raw body with the secret as key;
- `X-Gitlab-Token: <secret>` (GitLab).

A generic sender signs the same way as GitHub:

```bash
SIG=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -hex | cut -d' ' -f2)
curl -sX POST "$ORBITAL$WEBHOOK_PATH" -H "X-Hub-Signature-256: sha256=$SIG" -d "$BODY"
```

`DELETE /apps/{id}/webhook-secret` removes it: unsigned deliveries are
accepted again.

## Monitoring an app

### Status and build history

`pending_action` (`none`, `deploy`, `rollback`, `reboot` or `delete`) is an action
that was requested but that the reconciler hasn't picked up yet. Right
after `POST /deploy`, the app still reads `running` on its previous
build until `pending_action` returns to `none` and a new
`current_build_id` appears. Wait for that before judging the outcome.

`restart_pending` is `true` after `PUT /secrets` until the reconciler
restarts the app with the new secrets; until then a `running` app still
runs with the old ones. It stays `false` while the app is sleeping or
building: the secrets apply when the app next starts.

**What's deployed.** `current_build_id` is the app's latest build, whatever
became of it: while a build runs, or after it failed, the app still serves
an earlier one. `deployed_build_id`, `current_commit` (its full commit id)
and `deployed_at` say what serves: the build whose image the app's
Deployment runs, and when the reconciler rolled it out, which is when that
build finished for a deploy, or when the reconciler applied a rollback.
Restarts (a reboot, new secrets, waking up) run the same image and don't
change them. `state` says whether that rollout is done (`running`,
`sleeping`) or failed (`deploy_failed`: the earlier pods may still serve).
All three are `null` until the first deploy; for apps deployed before
these fields existed, an upgrade fills them in from the build whose image
the app runs, with that build's `finished_at`.

**The git poll.** `last_polled_at` is when the poll last checked the
branch, and `last_poll_error` why it couldn't read it (credentials
redacted), or `null` when it could.

**Builds.** Each build in `GET /apps/{id}/builds` also says:

- `trigger`, what queued it: `create` (the app was created or cloned),
  `manual` (`POST /deploy`, with or without a `commit`: the console's
  *Redeploy*, `orbital deploy`, `orbital apply`), `webhook` (a push
  webhook), `poll` (the git poll found a new commit), `settings` (a
  change of `main_file`, `python_version`, `build_command`, `output_dir`
  or `start_command`, which rebuilds the app) or `repo_change` (a new
  `branch` or `repo_url`). A rollback builds nothing, so it's no build's
  trigger; a later rebuild of the rolled-back app says what queued it.
  When several requests come before the build starts, the last one
  counts. `null` for builds made before this field.
- `requested_by`, the user who queued it, for `create`, `manual`,
  `settings` and `repo_change`; `null` for `webhook` and `poll`.
- `commit_message` (the commit's subject line, at most 500 characters)
  and `commit_author` (the author's name, never the email), as the build's
  clone read them. Repository content, so on one line, without control
  characters, and with credentials redacted. `null` until the build
  finishes, when the clone didn't get that far, and for builds made before
  these fields.

```bash
curl -s "$BASE/apps/$APP_ID" | jq '.state, .pending_action, .restart_pending, .error, .current_build_id'
curl -s "$BASE/apps/$APP_ID" | jq '{current_commit, deployed_at, deployed_build_id}'
curl -s "$BASE/apps/$APP_ID/builds" | jq '.[] | {id, phase, commit_sha, commit_message, trigger}'
curl -s "$BASE/apps/$APP_ID/builds/$BUILD_ID/logs"
```

```python
app = requests.get(f"{BASE}/apps/{app_id}").json()
print(app["state"], app["error"])

builds = requests.get(f"{BASE}/apps/{app_id}/builds").json()
build_log = requests.get(
    f"{BASE}/apps/{app_id}/builds/{builds[0]['id']}/logs"
).text
```

```js
const app = await (await fetch(`${BASE}/apps/${appId}`)).json();
console.log(app.state, app.error);

const builds = await (await fetch(`${BASE}/apps/${appId}/builds`)).json();
```

### Runtime logs

`GET /apps/{id}/logs?tail=500` returns the last `tail` lines as plain text.
Add `follow=true` to stream new lines as they arrive (chunked response, like
`kubectl logs -f`).

```bash
curl -s "$BASE/apps/$APP_ID/logs?tail=200"
curl -sN "$BASE/apps/$APP_ID/logs?follow=true"   # -N: don't buffer, stream
```

```python
logs = requests.get(f"{BASE}/apps/{app_id}/logs", params={"tail": 200}).text

with requests.get(
    f"{BASE}/apps/{app_id}/logs", params={"follow": "true"}, stream=True
) as r:
    for line in r.iter_lines():
        if line:
            print(line.decode())
```

```js
const logs = await (
  await fetch(`${BASE}/apps/${appId}/logs?tail=200`)
).text();

// Streaming with follow=true:
const res = await fetch(`${BASE}/apps/${appId}/logs?follow=true`);
const reader = res.body.getReader();
const decoder = new TextDecoder();
while (true) {
  const { value, done } = await reader.read();
  if (done) break;
  process.stdout.write(decoder.decode(value));
}
```

### Metrics and analytics

`GET /apps/{id}/metrics` returns CPU/memory samples (`current` value plus a
`series`) against the app's resource `limits`; `available: false` means the
cluster has no metrics-server data yet. For an app with persistent storage,
`storage` gives its `size` and the volume's `used` and `capacity` bytes
(`null` until the platform's Prometheus reports them). `GET /apps/{id}/analytics` returns
view counts and unique-viewer trends.

```bash
curl -s "$BASE/apps/$APP_ID/metrics" | jq '.current, .limits'
curl -s "$BASE/apps/$APP_ID/analytics" | jq '.total_views, .unique_viewers_7d'
```

```python
metrics = requests.get(f"{BASE}/apps/{app_id}/metrics").json()
if metrics["available"]:
    print(metrics["current"], "/", metrics["limits"])

analytics = requests.get(f"{BASE}/apps/{app_id}/analytics").json()
print(analytics["total_views"], analytics["unique_viewers_7d"])
```

```js
const metrics = await (
  await fetch(`${BASE}/apps/${appId}/metrics`)
).json();
if (metrics.available) console.log(metrics.current, metrics.limits);
```

### Health check

`GET /healthz` (no auth, no `/api/v1` prefix) reports control-plane liveness
and the platform's version — useful for external uptime monitors:

```bash
curl -s http://localhost:8000/healthz
```

## Deleting an app

```bash
curl -sX DELETE "$BASE/apps/$APP_ID"
```

Returns `202 {"status": "deleting"}`; the reconciler tears down the
Deployment/Service/Ingress asynchronously, and the app's persistent volume
with its data, if it has one.

## Reference

See `/docs` (Swagger UI) or `/openapi.json` on your control plane for the
complete, always-current schema, including admin-only endpoints
(`/api/v1/admin/overview`, `/api/v1/admin/logs`) and settings updates
(`PATCH /apps/{id}`, `PUT /apps/{id}/secrets`).
