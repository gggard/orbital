# UI Specification: Orbital Management Console

**Status:** v1 · **Stack:** Next.js (App Router, TypeScript) + MUI (Material UI) + SWR
**Replaces:** the minimal single-file dashboard served by FastAPI at `/`.

---

## 1. Goals & principles

- A **management console** for the platform: everything the REST API offers,
  discoverable and safe to use — deploy, observe, configure, share, delete.
- **Live by default**: app states, logs, and build progress refresh
  automatically (SWR polling; no manual reload).
- **Calm Material design**: MUI components, light/dark mode, a single accent
  color (Streamlit red `#e74c3c` family), generous whitespace, no visual noise.
- **Non-blocking**: long operations (build/deploy) are reflected as state
  chips + progress indicators; the UI never freezes on them.
- Destructive actions always require explicit confirmation.

## 2. Information architecture

```
/                     Apps overview (home)
/apps/<id>            App detail
  ├─ tab: Overview    state, URL, repo info, current build, quick actions
  ├─ tab: Metrics     CPU/memory usage charts vs. limits
  ├─ tab: Logs        live runtime logs
  ├─ tab: Builds      build history + per-build logs
  ├─ tab: Secrets     TOML editor
  ├─ tab: Sharing     public/private + allowed groups
  └─ tab: Settings    repository/branch/main file/python, webhook, danger zone
/credentials          Git credentials for private repositories
/tokens               Personal API tokens (user menu)
/admin                Reconciler logs (admins only)
```

Top-level layout: slim, sticky AppBar + content container (max-width `lg`).
No side nav — two levels only. The AppBar, left to right:

- the logo and product name (links home);
- the **main nav** (`<nav aria-label="main">`): *Apps* (`/`, also current on
  `/apps/<id>`), *Credentials* (every signed-in role) and *Admin* (admins
  only). The current page's item is marked with `aria-current="page"` and a
  neutral selected background; no item is current on `/tokens`. Hidden
  until the user is signed in;
- free space, whose right end is reserved for the ⌘K jump box;
- the theme toggle, then the user menu (avatar: email, role and groups,
  *My tokens*, *Sign out*) when authentication is enabled.

## 3. Screens

### 3.1 Apps overview (`/`)

- **Header row**: "Apps" title + card/table view toggle + primary button
  **New app**.
- **Stat row** (admins only, above the filter bar): app count, running
  count, total CPU consumption, total memory consumption — plain sums of
  the latest per-app metrics-server samples, *not* against a platform
  total: apps have per-app resource limits, not a shared/mutualized pool,
  so an "of N allocated" figure would misrepresent capacity. Fed by
  `GET /api/v1/admin/overview`, polled every 5s.
- **Filter bar**: search-by-name text field + State and Owner multi-select
  `Autocomplete`s, options derived from the currently loaded apps (not a
  fixed list) so they never show a state/owner nothing matches. Filters
  apply identically to both views; "Clear filters" appears once any filter
  is active. Built for fleets in the hundreds — an admin can have far more
  apps than fit a single screen.
- **App grid** (default view): one MUI `Card` per app:
  - Slug (title) + lock icon when private, app id (caption, monospace).
  - **StateChip** (color-coded: running=green, building/deploying=amber with
    spinner, failed=red, sleeping/deleting=grey).
  - Repo (shortened), branch · main file.
  - Owner groups + CPU/memory (admins: live usage across every app; other
    roles: "—", no bulk metrics endpoint outside the admin role).
  - Error preview line when failed (truncated, tooltip with full text).
  - Actions: **Open** (external link, disabled unless running), **Redeploy**,
    overflow menu (Reboot, Delete).
  - Card click → app detail.
- **Table view**: alternative to the grid — slug (link), state, owner
  groups, CPU, memory, last updated. Same admin/other-role data split as
  the card grid, same filters.
- Empty state: centered illustration-ish box + "Deploy your first app" CTA
  when there are no apps at all; "No apps match these filters" + Clear when
  filters exclude everything.
- Data: `GET /api/v1/apps`, SWR `refreshInterval: 4s`; admins additionally
  poll `GET /api/v1/admin/overview` every 5s.

### 3.2 New app dialog

MUI `Dialog` from the overview (full screen on phones), repository first
(issue #406; `components/CreateAppDialog.tsx`, its parts in
`components/create-app/`):
- **Git repository URL** first, with the focus. As it's typed it's
  inspected (`POST /api/v1/repos/inspect`, issue #400): after a paste, on
  blur, or once typing pauses 600 ms; a newer request cancels the one in
  flight, and a URL the API would refuse (`schemas.REPO_URL_RE`, mirrored in
  `create-app/repo.ts`) is never sent. The line under the field
  (`role="status"`) shows a spinner, then *Reachable · public|private ·
  branch `main` · found `app.py` and `requirements.txt`* (a static site:
  the files found), the warnings, or why the repository couldn't be read,
  in plain words by `error_code`. A 429 or an outage says "couldn't check
  right now". The check informs, it never blocks Deploy.
- **App type** as three radio cards (Streamlit, Python web app, Static
  site); the detected one is marked *detected* and preselected unless the
  user chose a type. The fields below follow the type (`schemas.TYPE_FIELDS`):
  Streamlit: name, **main file** (the first `main_file_candidates`, default
  `streamlit_app.py`), **Python** (`Select`, v1: "3.12"). Python web app
  (SPEC §4.3b): name, **Framework** `Select` whose templates (Gradio, Dash,
  Panel, Shiny for Python, FastAPI, Flask, or a custom command;
  `lib/pythonApps.ts`) fill in the **start command** (monospace) and
  **health check path**, with a hint of what the app's code must do;
  editing the command to something else shows "Other". Static site: name,
  build command, output directory.
- **Name** (the slug) pre-filled from the repository name with the slug
  rules (lowercase, other characters as dashes, ≤63), editable; once edited,
  never overwritten. Under it, *Will be served at
  `forecast.apps.example.com`*: the API has no apps-domain field, so the
  preview follows the URL of a listed app (host or path routing), else says
  `<name>.<apps domain>`.
- **Who can open it**: two radio cards, *Anyone with the link* or *Only
  some groups*, which shows `GroupPicker` (empty: any signed-in user).
  Where `me.can_publish` is false the first is disabled and says why.
- Secondary settings as summary rows (`Accordion`s) that show their value:
  **Secrets** (*secrets.toml, none yet*; TOML, monospace; not for static
  sites), **Branch, tags & storage** (*main · no tags · no volume*; the
  branch follows the repository's default branch until edited; storage
  where `me.storage_enabled`, its error shown in the row, which then stays
  open), **Repository access** (*not needed: public repository*;
  `RepositoryAccess`: none, one of the listed credentials that fit the
  repository URL, or *New credential…*, created first and deleted again if
  the app can't be created). The access row opens itself when the
  repository asks for a credential, with a hint; choosing a credential
  re-runs the check with it.
- Footer: *Same as `orbital apply` with this `orbital.toml`*: the link
  shows the equivalent manifest (the keys of `cli/.../manifest.py`, only
  those whose value isn't the default; never secrets), with a Copy button.
  The primary button names the result, **Deploy `<name>`**; while it's
  disabled, the first reason shows beside it ("Enter the repository URL",
  "Finish the new credential under Repository access"…).
- Client-side validation as the API checks: repository URL, name pattern,
  a python app's start command (non-empty, one line, not an option, ≤500
  characters) and health path, the storage size. Enter in a one-line field
  submits a valid form (not in a picker, where it adds the chip).
- Submit → `POST /api/v1/apps` → close + navigate to the new app's detail.
  API errors shown inline (409 slug taken, 422 validation).
- **Clone** (issue #385): the same dialog from an app's settings, name
  empty, the source's type, files, branch and credential kept (the check
  runs with the source's credential but changes nothing); *Copy the secrets
  of `<source>`* switch; button *Clone as `<name>`*.

### 3.3 App detail (`/apps/<id>`)

Header: slug + StateChip + private badge · URL as copyable link · action
buttons: **Open**, **Redeploy**, **Reboot**, overflow (Delete).
Below: MUI `Tabs`.

- **Overview**: definition list (repo, branch, main file, python, created,
  updated) · current build card (id, commit sha, phase, started/finished,
  link to logs) · error alert when `*_failed` with the stored message.
- **Metrics**: two single-series area charts (CPU, memory — never dual-axis)
  with current value and % of the platform limit, crosshair tooltips, and a
  table view toggle; polls `GET .../metrics` every 10 s (last ~30 min of
  15 s samples). Info alert when metrics-server is unavailable. Visible to
  all roles, viewers included.
- **Logs**: monospace scrollable pane (`tail=500`), auto-refresh 3 s toggle
  ("Follow"), manual refresh, download button. Auto-scroll to bottom when
  following.
- **Builds**: table (id, with a "current" chip on the app's current build,
  commit, phase chip, started, duration); row click opens build logs in a
  collapsible panel below. `GET .../builds`, `GET .../builds/<bid>/logs`.
  Builds with `redeployable` (but the current one) have *Redeploy this
  build* (not for viewers; disabled while building or deleting): a
  confirmation, then `POST .../rollback`. A pinned app (`pinned_commit`)
  shows an info alert under the header, and the overview's *Current build*
  card says when the app runs an older build than the latest. A build of
  another repository than the app's (`repo_url`) has an *other repository*
  chip (its URL in a tooltip), and no redeploy button.
- **Secrets**: monospace `TextField multiline` with the current TOML
  (`GET .../secrets`), Save → `PUT .../secrets` (202 → snackbar "saved —
  app restarting"), client-side hint that saving restarts the app.
- **Sharing**: public/private `Switch` + groups `Autocomplete` (chips) +
  Save. Explains semantics: "empty groups = any signed-in user".
  `PATCH /api/v1/apps/<id>` — applies live, no rebuild (mention in helper
  text).
- **Settings**: form for repository / branch / main file / python version,
  Save → `PATCH` (warns: triggers rebuild). A new repository URL (checked
  client-side for its shape) shows an info alert (rebuilt from the new
  repository, unpinned, earlier builds no longer redeployable, the webhook
  stays: remove it from the old repository); the *Repository access* picker
  then lists the new URL's credentials, and its choice is saved with the
  source (`repo_url` and, if it changed, `git_credential_id` in one
  `PATCH`), not by its own Save · **Webhook** section: full webhook URL
  with copy button + hint for GitHub/GitLab/Gitea · **Danger zone**:
  outlined red card with Delete (confirm dialog typing the slug).

### 3.4 Git credentials (`/credentials`)

Every signed-in role (the AppBar's *Credentials* link). Header: "Git
credentials" + one-line explanation + **New credential** (creators and
admins). Table of `GET /api/v1/git-credentials`: name (with kind, and the
username of a token), host (monospace), who can use it ("Apps of
<groups>", "One app" / "One app (not attached yet)", "Every app
(platform-wide)"), used by (app chips linking to the apps the user can
see), created by, last used (relative, full date in a tooltip), and a
delete button — shown only where the API would allow it (`mayDeleteCredential`,
the console's copy of the permission rule), disabled with a tooltip while
apps use it, confirmed by a dialog that reminds to revoke a leaked secret
at the git host. Empty state explains the two ways to create one.

**New git credential** dialog: kind toggle (HTTPS token / SSH deploy key),
name and host (checked client-side: no scheme, port or path), the secret
fields shared with Repository access (`CredentialSecretFields`), and *Who
can use it*: one app (default), the apps of groups (a group picker,
defaulting to the user's groups), or every app (admins only); the broader
two show a warning. Secrets are write-only: nothing fills them from the API.
The app Overview's *Repository access* row links here.

### 3.5 Reconciler logs (`/admin`)

Admins only (403-style `Alert` for everyone else; the AppBar shield icon is
hidden for non-admins). `LogPane` fed by `GET /api/v1/admin/logs?tail=500`,
polled every 4 s — a simpler sibling of the per-app Logs tab (no
follow-toggle or download, always-on tail). Fleet-wide app status and
resource totals live on the home page's table view (§3.1), not here.

## 4. Components

| Component | Purpose |
|---|---|
| `StateChip` | app/build state → color, label, spinner for transient states |
| `AppCard` | overview grid item (owner + CPU/memory line included) |
| `AppsTable` | overview table-view rows (slug, state, owner, CPU, memory, updated) |
| `AppsFilterBar` | search + State/Owner `Autocomplete` filters, shared by both overview views |
| `CreateAppDialog` | new app form |
| `LogPane` | scrollable monospace log viewer w/ follow + download |
| `ConfirmDialog` | generic destructive-action confirmation |
| `CopyField` | read-only value + copy-to-clipboard button |
| `FleetLogsTab` | `/admin` body (reconciler log tail) |
| `useApps / useApp / useBuilds / useLogs / useAdminOverview / useAdminLogs` | SWR hooks in `lib/api.ts` |

## 5. Design system

- MUI default theme, customized: primary `#e74c3c`, shape.borderRadius 10,
  `CssBaseline`; typography: default Roboto stack, `JetBrains Mono, ui-monospace`
  for code/ids/logs.
- **Color scheme**: light + dark via MUI CSS variables
  (`colorSchemes: { light, dark }`), toggle in AppBar, persisted.
- State colors: running `success`, building/deploying `warning`,
  failed `error`, sleeping/deleting `default`, created `info`.
- Feedback: global `Snackbar` (bottom-left) for action results; inline
  `Alert` for form/API errors.
- **Colour rule** (`theme.ts`): red (`primary`) marks the one primary action
  of a screen (a contained button), errors and destructive actions
  (`color="error"`), never navigation or plain information. Links (MUI
  `Link`, the app URL in `CopyField`, any `href` drawn as text) use the
  neutral `link` palette colour (`linkColor` for `sx`), AA on both schemes
  (`#2b5c8a` light, `#93b8df` dark). Text and outlined buttons of the
  default colour are drawn in the text colour; nav items in
  `text.secondary`, the current one in `text.primary` on `action.selected`.
  A zero count is drawn in `text.secondary`, never in its status colour.
- **Times**: every point in time goes through `<Time value={iso} />`
  (`components/Time.tsx`): relative text from `fmtAgo` ("just now",
  "12 min ago", "3 h ago", "yesterday", "4 days ago", then "Dec 2", with the
  year when it differs; days follow the browser's calendar) in a
  `<time dateTime>` element, with the absolute UTC time
  (`2026-12-03 20:59:03 UTC`, `fmtUtc`) in a tooltip; it refreshes once a
  minute. `variant="absolute"` swaps the two, and `fallback` (default "—")
  covers a missing value. No `toLocaleString()` for times.

## 6. Data layer & integration

- All calls go to relative `/api/v1/...`; Next.js `rewrites()` proxies to the
  control plane (`CONTROL_PLANE_URL`, default `http://localhost:8000`) — no
  CORS, works in dev and behind the VS Code tunnel.
- SWR global config: `refreshInterval` 4 s on collection/detail, no retry on
  4xx; mutations use optimistic revalidate.
- Errors normalized to `{detail}` (FastAPI convention).

## 7. Out of scope (v1)

Auth for the console itself (the API is currently unauthenticated), analytics
charts, favorites, log websocket streaming (polling suffices), i18n.

## 8. Verification

- `npm run build` passes (type-safe).
- Manual flows against the live control plane on minikube: create app →
  watch build → open app; edit secrets; toggle sharing; delete app.
- Dev server behind VS Code tunnel: forward port 3000.
