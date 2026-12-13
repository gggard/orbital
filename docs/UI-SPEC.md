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
  ├─ tab: Overview    Live card, recent deploys (rollback), Source sidebar
  ├─ tab: Metrics     CPU/memory usage charts vs. limits
  ├─ tab: Analytics   visits and viewers
  ├─ tab: Logs        live runtime logs
  ├─ tab: Builds      build table + stage-grouped build log
  ├─ tab: Security    image vulnerability scans
  ├─ tab: Secrets     TOML editor
  ├─ tab: Sharing     public/private + allowed groups
  └─ tab: Settings    source, automatic deploys, runtime & storage, tags, danger zone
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
- free space, then the **jump box** at its right end: a button reading
  "Jump to an app or page… ⌘K" (Ctrl K off Apple platforms), an icon button
  on phones. Hidden until the user is signed in;
- the theme toggle, then the user menu (avatar: email, role and groups,
  *My tokens*, *Sign out*) when authentication is enabled.

**Jump palette** (`CommandPalette.tsx`, issue #402). The jump box, ⌘K or
Ctrl+K opens (and ⌘K closes) a dialog near the top of the screen: an input
(`role="combobox"`, `aria-controls` its listbox, `aria-activedescendant` the
highlighted option) over a listbox of results. It fuzzy-matches
(`lib/fuzzy.ts`: the letters in order; exact, then prefix, then word-start
matches rank first) the app slugs from the cached apps list, their tags,
owner groups and type (contiguous matches only for these), and the pages:
*Apps*, *Credentials*, *My tokens*, and *Admin* for admins. An app row shows
a state dot, the slug (matched letters underlined), its type, tags and
owners, and the state in words; at most 50 rows, and a polite live region
announces the count ("12 results"). With an empty query the last five picks
come first under *Recent* (`localStorage`, `orbital.palette.recent`; bad data
is ignored), then the pages, then the apps by slug. Up/Down move (wrapping),
Enter opens the app's page, ⌘/Ctrl+Enter (or ⌘/Ctrl-click) opens the app's
URL in a new tab, Esc or a click outside closes and focus returns where it
was. The pages stay usable while the apps load or fail.

**Keyboard shortcuts** (`lib/shortcuts.ts`), only for a signed-in user:

| Keys | Action |
|---|---|
| ⌘K / Ctrl+K | open or close the jump palette (never over another dialog) |
| `/` | focus the apps search (going to `/` first from another page) |
| `g` then `a` | go to Apps |
| `g` then `c` | go to Credentials |
| `?` | the *Keyboard shortcuts* dialog |

The single-key shortcuts never fire while focus is in an input, textarea,
select or contenteditable element, with Ctrl, ⌘ or Alt held, or while a
dialog, menu or popover is open. `/` first dispatches a cancelable
`orbital:focus-apps-search` event on `window` (a page that handles it calls
`preventDefault()`); otherwise it focuses the element marked
`data-shortcut="apps-search"`.

## 3. Screens

### 3.1 Apps overview (`/`)

Attention first: what's broken or busy sits on top, the rest in compact
cards. Built for fleets in the hundreds.

- **Header**: "Apps" (h1) with a subtitle, `7 apps · fleet using 700m CPU
  and 1.17 GiB memory`: the fleet's figures for admins only (plain sums of
  the latest per-app metrics-server samples from `GET
  /api/v1/admin/overview`, *not* against a platform total: apps have
  per-app limits, not a shared pool); other roles see the count alone. On
  the right, the card/table view toggle and **New app** (creators).
- **Filter row**, always visible:
  - search (slug, repository or tag);
  - the **segmented state filter** `All 7 · Failed 1 · In progress 1 ·
    Running 5 · Sleeping 0`: one click shows a category, All shows every
    app. The counts follow the other filters, so a count is what a click
    shows. A zero is greyed (never in its status colour) and stays
    clickable. Categories come from one table over the API's `AppState`
    enum (`CATEGORY_OF`, `lib/appsOverview.ts`), so a new state fails
    `tsc` until it has one: Failed = `build_failed`, `deploy_failed`; In
    progress = `created` (queued), `building`, `deploying`, `deleting`;
  - **Owner** and **Tags** dropdown buttons (`Owner: any ▾`), multi-select
    menus over the loaded apps' values, with *Any* to clear;
  - **Sort**: *Needs attention first* (default), *Name*, *Recently
    deployed*, and for admins *CPU usage* and *Memory usage*.
- **The URL keeps** the search (`q`), state (`state`), owners (`owner`,
  repeated), tags (`tag`, repeated), sort (`sort`) and view (`view`),
  defaults left out, so a reload, a shared link and back/forward restore
  them. Each change is a history entry, except typing in the search, which
  replaces the current one.
- **Needs attention** section (cards view; failed and in-progress apps,
  failed first), two cards per row on a laptop:
  - *Failed*: type icon, slug, state chip, `repo @ branch`, the error in a
    code box (3 lines, full text in its tooltip), **View build log** (the
    app's page, `?tab=builds`), **Redeploy** (not for viewers; a pinned app
    rebuilds its pinned commit, so a retry doesn't unpin it) and, for a
    failed build, **"still serving `<sha>`"** (`current_commit`) with the
    open icon. A failed rollout (`deploy_failed`) links **View logs**
    (`?tab=logs`) instead and claims nothing serves.
  - *In progress*: the **stage bar** fetch → detect → build → deploy, from
    what is known only: queued = nothing started; building = the stage
    the build log's container markers (`--- fetch ---`, `--- detect ---`,
    `--- buildkit ---`) say runs, "unknown" (hatched) until they do;
    deploying = image built, deploy running. No durations (the API has no
    stage times). **Follow build log**, and "still serving `<sha>`" during
    a rebuild. Each building card reads its build log (polled every 4 s);
    past 6 building apps on screen they stop and show "unknown".
- **Then the rest**, compact cards in sections *Running · N* and
  *Sleeping · N* (with another sort: one *Running and sleeping* section in
  that order). Three per row on a laptop, two on a tablet, one on a phone
  (`auto-fill` columns of at least 300 px). A card: state dot (labelled
  for screen readers), slug (the card's link to the app's page), type and
  *private*/*pinned* marks, open icon (running or sleeping apps);
  `branch · short sha · deployed <Time>` (`current_commit`, `deployed_at`;
  missing parts hidden, "not deployed yet" when neither); CPU and memory
  sparklines with the latest figure (admins only: no bulk metrics outside
  the admin role); restarts when any; tags and owner groups. No action
  buttons: Reboot, Redeploy and Delete are on the app's page.
- **Table view**: the same filters and sort, one row per app: slug (link),
  state (error in its tooltip), owner groups, tags, vulnerabilities, CPU,
  memory, restarts, deployed (`branch · sha · <Time>`). Fits 1280 px wide
  without a sideways scroll.
- **Viewers** get the same layout without Redeploy and New app.
- **Empty states**: centred logo + "Deploy your first app" (creators) or
  "No apps are shared with your groups yet." when there are none; "No apps
  match these filters." + *Clear filters* when filters exclude everything.
- Admins see the recent-activity rail beside the apps on wide screens
  (`xl`), below them otherwise.
- Data: `GET /api/v1/apps`, SWR `refreshInterval: 4s`; admins additionally
  poll `GET /api/v1/admin/overview` every 5s. No request per card, except
  the build logs of (at most 6) building apps.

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

Header: breadcrumb *Apps / slug* · slug (`h1`) + StateChip · a quiet facts
line: the URL (a link, in the link colour, while the app answers: running,
asleep, or an earlier deploy still serving while a build runs or failed),
type · Python version (none for static sites), *public* or *private ·
groups*, *owned by* groups. Actions: **Open app** (contained, only while the
URL answers), **Wake now** (asleep), **Redeploy** (outlined; its tooltip says
it unpins a pinned app) and a *More actions* menu: *Reboot*, *Rescan*,
*Deploy a commit…* (a full 40-character commit id; `POST .../deploy` with
`commit`, which pins the app) and *Clone*. Viewers see *Open app* only.
Error alert when `*_failed` with the stored message; info alert while pinned.
Below: MUI `Tabs`, in the URL as `?tab=<name in lower case>`
(`/apps/<id>?tab=builds`; none for Overview; an unknown tab, or one the
user can't see, shows the overview). The Security tab carries an
*N high* badge when the latest finished scan has high or critical findings.

- **Overview** (status first): a *Live* card: deployed `<Time>` and the
  short `current_commit`, restarts (count, last `<Time>` and reason), CPU and
  memory against their limits with sparklines (the Metrics tab's
  `GET .../metrics`), and hibernation in words with the last visit. It says
  when the app was never deployed (first build running, or failed with a
  link to the Builds tab), when a newer build failed or runs while an older
  one serves (*still serving <sha>*, *View build log →*), and shows the pin
  of a pinned app (pushes and the git poll don't redeploy it). *Recent
  deploys*: the last 4 builds (phase dot, short sha, commit message's first
  line, trigger, `<Time>`) with *serving* on `deployed_build_id`, *build
  failed*, *building…*, or *Roll back* for a redeployable build (not for
  viewers; the Builds tab's confirmation and `POST .../rollback`); *All
  builds →* opens the Builds tab. A *Source* sidebar: repository (and git
  credential), branch, main file / start command and health check / output
  directory and build command, *Deploys on* (push webhook with the last
  delivery's outcome in words and `<Time>`, git poll with its interval and
  last error, or manual redeploys only), tags, created `<Time>` and id, and
  *Edit in Settings →* (not for viewers).
- **Metrics**: two single-series area charts (CPU, memory — never dual-axis)
  with current value and % of the platform limit, crosshair tooltips, and a
  table view toggle; polls `GET .../metrics` every 10 s (last ~30 min of
  15 s samples). Info alert when metrics-server is unavailable. Visible to
  all roles, viewers included.
- **Logs**: monospace scrollable pane (`tail=500`), auto-refresh 3 s toggle
  ("Follow"), manual refresh, download button. Auto-scroll to bottom when
  following.
- **Builds** (issue #404): table, newest first, horizontally scrollable on
  phones: *Commit* (short sha + `commit_message`; the sha is a button that
  opens the log, `aria-expanded`), *Triggered by* (`trigger` in words:
  created, push webhook, git poll, settings change, repository change;
  `requested_by` for a manual deploy), *Result* (phase chip; *Serving* for
  the app's `deployed_build_id`), *When* (`<Time>`), *Duration*, *Actions*
  (not for viewers; disabled while building or deleting): *Roll back to
  this* on `redeployable` builds but the serving one (a confirmation, then
  `POST .../rollback`), *Retry* on the latest build when it failed
  (`POST .../deploy`, with the pinned commit if the app is pinned). A row
  click opens the build's log below (selected row: a left accent bar on a
  neutral tint); a failed or running latest build opens by itself.
  `GET .../builds`, `GET .../builds/<bid>/logs`.
  The log (`BuildLog`, parser in `lib/buildlog.ts`) is grouped by the
  stage markers the API writes (`--- fetch ---`, `--- detect ---`,
  `--- buildkit ---`, optionally `[unavailable: …]`) into collapsible
  sections with a status (done, failed, running, skipped, waiting), a
  one-line summary (fetch: repository @ sha; detect: dependency file;
  build: the last step, its exit code, or the image pushed) and a duration
  only when the lines carry timestamps. The failed stage (else the running
  one, else the last) opens by default; error lines are highlighted by a
  heuristic (`ERROR`, `error:`, `×`, `╰─▶`, tracebacks, npm errors, exit
  codes). A last *Deploy* row says what became of the image ("skipped · the
  previous build keeps serving" when a newer build failed). Text before the
  first marker (the stored failure message) and logs without markers keep a
  plain section: no line is dropped. A running build's log follows its end
  unless the reader scrolled up. Sections over 1,000 lines show their end,
  with *Show N earlier lines*. *Copy* and *Download*. The log surface is
  dark in both colour schemes (`logColors` in `theme.ts`, AA contrast).
  A pinned app (`pinned_commit`) shows an info alert under the header, and
  the overview's *Live* card says when the app runs an older build than the
  latest. A build of another repository than the app's
  (`repo_url`) has an *other repository* chip (its URL in a tooltip), and
  no rollback button.
- **Secrets**: monospace `TextField multiline` with the current TOML
  (`GET .../secrets`), Save → `PUT .../secrets` (202 → snackbar "saved —
  app restarting"), client-side hint that saving restarts the app.
- **Sharing**: public/private `Switch` + groups `Autocomplete` (chips) +
  Save. Explains semantics: "empty groups = any signed-in user".
  `PATCH /api/v1/apps/<id>` — applies live, no rebuild (mention in helper
  text).
- **Settings** (issue #405): two-column sections (title and what it's
  about at the left, fields at the right; stacked on phones) under a sticky
  section nav (*Source · Automatic deploys · Runtime & storage · Tags ·
  Danger zone*, a row above the sections on phones) that highlights the
  section in view (IntersectionObserver) and scrolls to one on click (an
  anchor: `#settings-<section>`; sub-blocks have anchors too:
  `#settings-repository-access`, `-polling`, `-webhook`, `-webhook-secret`,
  `-hibernation`, `-persistent-storage`). One component per section in
  `components/detail/settings/`; the form state is in `SettingsTab`.
  - **Source**: repository (a new URL, checked client-side for its shape,
    shows an info alert: rebuilt from the new repository, unpinned, earlier
    builds no longer redeployable, the webhook stays: remove it from the old
    repository), branch, the type's fields (`TYPE_FIELDS`: main file and
    Python; build command and output directory; start command and health
    check path), a pinned app's note, and the *Repository access* picker,
    which lists the new URL's credentials once the repository changes.
  - **Automatic deploys**: *Deploy on* as two radio cards, *Push webhook*
    or *Webhook + polling* (`poll_enabled`; the poll interval, within the
    platform's minimum, and the last check and its error while polling);
    the webhook URL with Copy; the last delivery (`last_webhook`: when, the
    outcome in words, the short commit); the signing secret, generated,
    rotated or removed at once (its own endpoint, shown once).
  - **Runtime & storage**: hibernation (switch and idle timeout, platform
    default and maximum) and persistent storage (grow-only, platform
    maximum; streamlit and python apps, where the platform offers it).
  - **Tags**, and the **Danger zone**: one row, Delete opens the confirm
    dialog that wants the slug typed.
  - **One "unsaved changes" bar** floats at the bottom while a field
    differs from the app: the count, the changed fields by section
    ("Source › Main file"), what saving does ("saving rebuilds the app" for
    repository, branch, main file, Python, build command, output directory
    or start command, with **Save and rebuild**; "saving restarts the app"
    for the health path or storage; else "applies at once" and **Save**),
    and **Discard**. Saving sends one `PATCH` with the changed fields only
    (a new credential is created first, and deleted again if the PATCH
    fails). Client-side checks block Save and say which field to fix; an
    API refusal shows by the field it names (else in the bar) and the bar
    stays. Leaving with unsaved changes asks first: `beforeunload`, in-app
    links and the page's tabs ("Discard unsaved changes?"; `leaveGuard.ts`
    intercepts those clicks, and code that leaves otherwise calls
    `guardedLeave`).
  - **Viewers** (`me.role === "viewer"`, or the `readOnly` prop): the
    values read-only, no bar, no actions, no webhook URL, no danger zone.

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
| `AppCard` | overview compact card (state dot, `branch · sha · deployed`, sparklines, tags, owners) |
| `AttentionCard` | *Needs attention* card: failed (error, View build log, Redeploy, still serving) or in progress (`StageBar`) |
| `StageBar` / `StateDot` | build stages fetch → detect → build → deploy; a labelled state dot |
| `FleetHealthStrip` | the segmented state filter (counts per category) |
| `AppsTable` | overview table-view rows (slug, state, owner, tags, vulnerabilities, CPU, memory, restarts, deployed) |
| `AppsFilterBar` | always-visible search, Owner and Tags menus, Sort, shared by both overview views |
| `CommandPalette` | the ⌘K jump palette (apps and pages) |
| `Time` | relative time with the absolute UTC time in a tooltip |
| `CreateAppDialog` (+ `create-app/`) | repository-first new app form: `RepoCheck`, `ChoiceCards`, `SettingsRow`, `TomlPreview` |
| `RecentDeploys` | the Overview's last builds with inline rollback |
| `BuildLog` | the build log grouped by stage (dark surface, error highlighting, Copy, Download) |
| `detail/settings/*` | Settings sections, section nav, unsaved-changes bar and leave guard |
| `LogPane` | scrollable monospace log viewer w/ follow + download |
| `ConfirmDialog` | generic destructive-action confirmation |
| `CopyField` | read-only value + copy-to-clipboard button |
| `FleetLogsTab` | `/admin` body (reconciler log tail) |
| `useApps / useApp / useBuilds / useLogs / useAdminOverview / useAdminLogs` | SWR hooks in `lib/api.ts` |

## 5. Design system

- MUI default theme, customized (`theme.ts`): primary `#d93b2b` (light) /
  `#ff6b5e` (dark), shape.borderRadius 10, `CssBaseline`; typography: Geist
  (`next/font`, Roboto fallback), Geist Mono (`mono` in `theme.ts`) for
  code, ids, shas and logs.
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
