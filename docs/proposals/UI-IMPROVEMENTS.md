# Proposal: console UI improvements

**Status:** proposal · **Scope:** `ui/` (console), plus three small API additions
called out below · **Mockups:**
five screens in [`ui-mockups/`](ui-mockups/) (rendered from a design canvas;
illustrative data)

Based on a review of the current console as captured in `docs/images/`
(`make docs-screenshots`) and the code in `ui/src/`. The console is calm and
complete; what it lacks is **prioritisation**. Almost every screen gives every
fact the same visual weight, so the questions people come with ("is anything
broken?", "what is live right now?", "why did that build fail?") take
scanning to answer.

Proposals are ordered by value for effort. Each says what's wrong today, what
to change, and what it needs from the API.

---

## 1. Apps overview: attention first (mockup 1)

![mockup: Main](ui-mockups/Main.png)

**Today** (`console-apps.png`)

- Six equal tiles (Running, In progress, Failed, Sleeping, Total cpu, Total
  memory) take a full row. A failed app weighs the same as `Sleeping 0`, and
  zeros are drawn in their alarm colour.
- Search is hidden behind the *Filters* icon, although SPEC says fleets run to
  the hundreds.
- A failed app sits in the grid in creation order, with its error as one
  truncated caption line.
- Cards spend a line on "updated just now" (`updated_at`, which changes on
  any edit) but don't say what's deployed, or when.
- Two columns of tall cards: about 4 apps per screen.

**Proposed**

- Replace the tiles with a **segmented state filter** (`All 7 · Failed 1 · In
  progress 1 · Running 5 · Sleeping 0`): the same counts, and one click
  filters. Zero counts are greyed, not coloured. Move fleet CPU and memory into
  the page subtitle.
- **Always-visible search** field. Owner and Tags become dropdown buttons in
  the same row, so the collapsible `AppsFilterBar` goes away.
- **"Needs attention" section** on top (failed, or in progress), sorted by
  default with a *Sort* control. A failed card shows the error in a code box,
  *View build log* and *Redeploy*, and **"still serving `<sha>`"**, because a
  failed build doesn't take the app down and users panic otherwise. An
  in-progress card shows the build stages (fetch → detect → build → deploy)
  with elapsed times.
- **Compact cards, three per row**: state dot, slug, type, open icon; `branch ·
  short sha · deployed 2 h ago`; CPU and memory sparklines; tags and owner on
  one line. That's about 9 apps per screen.
- **⌘K jump box** in the app bar (apps by slug, plus pages: Credentials,
  Tokens, Admin). With hundreds of apps, navigating by name beats scrolling.
- Make **Apps / Credentials / Admin** real nav items with an active state.
  Today the brand is the only way home and nothing marks where you are.

**API:** none for the layout. "Deployed 2 h ago" and the sha come from the
current build (`current_build_id`). To avoid one builds request per card, add
`current_commit` and `deployed_at` to `AppOut`/`AdminAppOut`. Stage
progress needs the build's current stage (see §3).

## 2. App detail: status-first Overview (mockup 2)

![mockup: AppDetail](ui-mockups/AppDetail.png)

**Today** (`app-detail.png`)

- Four header actions in the same red text style. *Reboot* and *Rescan* are
  as prominent as *Open*.
- The app URL appears twice (header link and *Open*), and it's red, like the
  buttons.
- The Overview is a definition dump (13 rows, 5 of them absolute timestamps
  such as `12/3/2026, 8:59:03 PM`), plus a "Current build" card with a build
  id nobody needs.
- Nine tabs. *Sharing* and *Secrets* are settings in all but name.

**Proposed**

- **Action hierarchy**: *Open app* (contained, primary), *Redeploy*
  (outlined), and an overflow menu with *Reboot*, *Rescan* and *Deploy a
  commit…*. The URL goes into a quiet facts line under the title (type ·
  Python · visibility · owner).
- **"Live" card**: deployed when and which sha, uptime and restarts, CPU and
  memory against their limits with sparklines, and the hibernation status in
  words ("sleeps after 12 h idle · last visit 4 min ago").
- **"Recent deploys"**: the last 4 builds, each with sha, message, trigger,
  relative time and *Roll back* inline, linking to Builds. This makes rollback
  (#383) discoverable from the landing tab.
- **Source sidebar**: repository, branch, main file, how deploys happen
  ("push webhook · last delivery ok"), tags, *Edit in Settings →*.
- **Relative times everywhere**, with the absolute time in a tooltip. This
  needs one shared `<Time>` component in place of the 16
  `new Date(…).toLocaleString()` calls.
- **Badge tabs with what needs attention** (`Security · 2 high`). Optionally
  merge *Sharing* into an *Access* tab and *Secrets* into Settings, to go from
  9 tabs to 7–8.

**API:** commit message and author for builds (`Build.commit_message`,
`Build.commit_author`, captured at fetch). Build trigger (`Build.trigger`:
`webhook | poll | manual | rollback | create`). Last webhook delivery status
on the app. Without them, the list shows sha and time only. That's still
useful, but much less scannable.

## 3. Builds: stages and rollback in the row (mockup 3)

![mockup: Builds](ui-mockups/Builds.png)

**Today** (`user-app-builds.png`)

- The selected row is tinted pink, which reads as an error.
- The log is one flat block. A failure means scrolling a BuildKit dump for the
  red line, and nothing says which stage failed.
- *Roll back* only appears after selecting a build.

**Proposed**

- Table columns: **Commit (sha + message) · Triggered by · Result · When
  (relative) · Duration · Actions**. A row carries *Roll back to this* when
  `redeployable`, or *Retry* if it failed. Mark the selected row with a left
  accent bar on a neutral tint.
- **Log grouped by stage** (Fetch, Detect, Build, Deploy), each with a
  collapsible header, status icon, one-line summary and duration. The failed
  stage opens by default with the **error lines highlighted**, and a skipped
  Deploy says "the previous build keeps serving". Add *Copy* next to
  *Download*.
- A dark log surface separates output from chrome. The current light log card
  looks like the rest of the form.

**API / build scripts:** the log already carries `--- fetch ---`, `---
detect ---` and `--- buildkit ---` markers, so the UI can split on them today.
Durations need a timestamp per marker, or stage start and end times on the
build. Error highlighting can start with a client-side heuristic (`ERROR`,
`×`, `error:` lines in the failing stage).

## 4. Settings: section nav and one save bar (mockup 4)

![mockup: Settings](ui-mockups/Settings.png)

**Today** (`user-app-settings.png`)

- Seven stacked cards in a column about 600px wide, with the right half of
  the page empty. On a laptop the page is about 3,500px tall.
- **Seven separate Save buttons.** Editing two sections means two saves, and
  leaving with unsaved edits loses them silently.
- *Deploy webhook* and *Poll for updates* are two cards about one question
  ("how do commits reach the app?").

**Proposed**

- **Two-column sections** (title and explanation left, fields right), with
  **sticky section nav**: Source · Automatic deploys · Runtime & storage ·
  Secrets · Access · Tags · Danger zone.
- **One floating "unsaved changes" bar** that lists what changed and says what
  saving will do ("Source › Main file — saving rebuilds the app"), with
  *Discard* and *Save*. Add a `beforeunload` guard and a guard on tab switch.
  Fields that trigger a rebuild get a *Save and rebuild* label.
- **Automatic deploys** as one section: a *Push webhook* or *Webhook +
  polling* choice, the URL with Copy, and the **last delivery** ("2 h ago ·
  accepted (f2777fb)"). Today a misconfigured webhook is invisible until
  someone wonders why nothing deployed.
- **Danger zone** as a single row. Delete keeps its type-the-slug
  confirmation (`ConfirmDialog` `requireText`).

**API:** last webhook delivery (time, outcome, commit) on the app. The single
save can stay client-side (one PATCH with the changed fields, which the API
already accepts).

## 5. New app: repository first (mockup 5)

![mockup: NewApp](ui-mockups/NewApp.png)

**Today** (`user-new-app-dialog.png`)

- *Slug* comes first, then the repository. People think "deploy this repo",
  not "invent a name".
- *App type* is a small dropdown beside *Branch*, although it decides which
  fields matter (main file, or start command, or build command and output
  directory).
- Storage, tags, repository access and secrets are all shown up front.

**Proposed**

- **Repository URL first**, with inline validation: reachable, public or
  needs a credential, default branch, files found (`app.py`,
  `requirements.txt`, `package.json`).
- **App type as three cards** (Streamlit · Python web app · Static site), with
  the detected one marked. The fields below follow the chosen type
  (`schemas.TYPE_FIELDS`).
- **Name pre-filled from the repository name**, and a live preview of the URL
  (`forecast.apps.example.com`). Today the help text shows the literal
  `<slug>.<apps-domain>`.
- **Visibility as two choices** ("Anyone with the link" or "Only some
  groups", which opens the group picker) instead of a switch.
- **Secondary settings collapsed into summary rows**: Secrets, Branch / tags /
  storage, Repository access. Each shows its current value ("not needed:
  public repository").
- The primary button names the result (*Deploy forecast*). A footer link
  shows the equivalent `orbital.toml` for people moving to the CLI.

**API:** a `POST /api/v1/repos/inspect` (or similar) that does a shallow `git
ls-remote` and a tree listing, with the same `gitcred.check_repo` and
`tls.git_env` rules as builds, returning the default branch and detected
type. Without it, keep the type cards and slug-from-URL, both client-side,
and drop the validation line.

---

## Smaller fixes (no mockup needed)

- **Colour semantics:** reserve red for the brand button and errors. Links,
  the app URL and secondary actions currently share the error red. Use a
  neutral link colour, or the primary only on hover.
- **Zero values:** don't draw `0` in warning or error colours (stat tiles
  today).
- **Empty right column** on the Overview, Settings and Secrets tabs: either a
  two-column layout as above, or narrow the container for form pages.
- **Tab widths** are uneven (Logs and Builds sit in wide boxes). Use
  `variant="scrollable"` with natural widths.
- **Copy buttons** beside every id and sha (`CopyField` exists, but isn't used
  for shas).
- **Keyboard:** `g a` for apps, `/` to focus search, `r` to redeploy on an app
  page (shown in a `?` help sheet).
- **Dark-mode check** for the new surfaces: the log already reads as dark, so
  give it a separate token rather than reusing `background.paper`.

## Suggested order

1. Shared `<Time>` component, colour semantics, header action hierarchy,
   always-visible search. Small, no API work.
2. Apps overview (§1) with segmented state filter and the attention section.
3. Builds log grouped by stage (§3), from the existing markers.
4. Settings save bar and section nav (§4).
5. API additions (commit message and trigger, last webhook delivery, repo
   inspect), then the parts of §2, §4 and §5 that use them.

Each step changes documented screens: update `docs/UI-SPEC.md`, the
screenshots (`make docs-screenshots`) and the Playwright tests in `ui/e2e/` in
the same PR. API fields go through `make api-types`, and new `Build` columns
need a migration in `src/orbital/db.py`.
