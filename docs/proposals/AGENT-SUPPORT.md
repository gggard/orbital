# Proposal: agent support — an `orbital` skill and a local MCP server

Status: **draft**, for discussion. Nothing here is implemented yet.

## 1. Why

The CLI was built for agents from the start: it prints JSON when it isn't on
a terminal, has stable exit codes, never prompts without a TTY, and offers
`apply --dry-run` (docs/CLI.md, "Using the CLI from an AI agent"). Two gaps
remain.

**Agents don't know the rules.** An agent learns Orbital today from
`orbital --help` or a 570-line CLI.md, and misses what matters most:

- an `orbital.toml` must use the fields of its app type (`TYPE_KEYS`), and a
  python app's `start_command` must listen on `$PORT` with no shell;
- a pinned app (after `rollback` or `deploy --commit`) is unpinned by a
  plain `deploy`, which may undo a person's rollback;
- `--token` leaks into process listings, and `secrets get` prints secrets
  into the agent's transcript;
- exit 5 means "a build is already running: `orbital wait`", and exit 8
  means "read the build log", not "retry".

**Agents without a shell can't use the CLI at all.** Many people who own
Streamlit apps work in a chat app or an IDE assistant, not a coding agent
with a terminal. They ask "why is my dashboard down?" and the agent has no
way to look.

This proposal answers both, in two parts that share their content:

1. **An agent skill**, `orbital`: a `SKILL.md` file with a short
   description the agent reads at startup, and a body plus reference files
   it loads only when a task is about Orbital. Claude Code, the Claude apps
   and the Claude API read skills, and other coding agents read the same
   format. It teaches the CLI; it doesn't replace it.
2. **A local MCP server**, `orbital mcp`: a subcommand of the CLI that
   speaks the Model Context Protocol on stdin/stdout, so any MCP client
   (desktop chat apps, IDE assistants, coding agents) can call Orbital as
   tools. It runs on the person's machine with their token, reuses the
   CLI's client, and needs no change to the control plane.

## 2. Goals and non-goals

**Goals**

1. An agent with the skill and the CLI, or with the MCP server, can make a
   repository deployable, deploy it, diagnose a failed build or rollout,
   roll back, and manage an app's secrets, following the safety rules in §5.
2. Both match the CLI release they ship in: same package, same version.
3. Tests keep them correct: a renamed command, flag, exit code, app state or
   `orbital.toml` key fails CI, as `make access-doc` and the SPEC.md state
   diagram already do for their documents.
4. Each installs in one command.
5. The MCP server **enforces** the safety rules that can be enforced
   (pins, deletion, read-only mode), rather than only stating them.

**Non-goals**

- **A remote MCP server on the control plane**, reachable from web chat
  apps with the platform's OIDC login. It needs OAuth, new permission
  entries and an internet-reachable platform. Revisit once the local server
  shows demand; nothing here blocks it, and the tools of §4 would carry over.
- Skills or tools for developing Orbital itself. AGENTS.md covers that.
- Minting API tokens or creating git credentials from an agent (§4.3).
- Admin operations beyond the read-only `orbital admin` commands.

## 3. Part 1: the skill

### 3.1 Content

**One skill, named `orbital`**, rather than several (deploy, troubleshoot,
admin...). Skills that overlap compete to trigger; one skill with a precise
description and progressive disclosure triggers reliably.

```
orbital/
├── SKILL.md                  # < 300 lines: when to use, setup, the core loop, safety rules
└── references/
    ├── manifest.md           # orbital.toml per app type, repository detection, apply --dry-run
    ├── troubleshooting.md    # state -> next step; reading build and runtime logs; common failures
    ├── commands.md           # every command and flag (generated, §6)
    └── access.md             # tokens, private repositories, secrets, groups and visibility
```

**SKILL.md**

- *Frontmatter.* `name: orbital`; a description naming the triggers:
  "Deploy, update, debug and roll back apps on an Orbital platform:
  Streamlit, Python and static sites, `orbital.toml`, build failures,
  secrets, private repositories. Use when the user mentions Orbital,
  `orbital.toml`, or deploying an app to their Orbital platform."
- *Setup.* If the `orbital_*` MCP tools are available, use them; otherwise
  check `orbital version`, and if the CLI is missing, `pipx install
  orbital-client`. Authenticate with `ORBITAL_URL` and `ORBITAL_TOKEN` only;
  never `--token`; ask the person for a dedicated token rather than reading
  their config file.
- *The contract.* `ORBITAL_OUTPUT=json`, errors as one JSON object on
  stderr, the exit code table and what to do for each code.
- *The core loop.* Inspect (`status`), change (`apply --dry-run`, then
  `apply --wait`), verify (`status`, the URL); on exit 8, read
  `builds logs --tail` and consult troubleshooting.md.
- *Safety rules* (§5).
- *Platform facts are discovered, not assumed*: storage availability, the
  Python versions, the app domain (§9, question 3).

**troubleshooting.md** is the part agents need most, and it's grounded in
the code: each `AppState` (`build_failed`, `deploy_failed`, `sleeping`...)
with the command (and MCP tool) that explains it, and the failures we see in
practice (no dependency file found by `detect`, wrong `main_file`, a
`start_command` that doesn't listen on `$PORT`, a health path that returns
404, a credential for the wrong host), each with its symptom in the log and
its fix.

The skill mentions both interfaces wherever they differ, so one skill serves
an agent that has the CLI, the MCP server, or both.

### 3.2 Delivery

The skill's single source is `cli/src/orbital_cli/skills/orbital/`, shipped
as package data in the `orbital-client` wheel, so it always has the CLI's
version.

| Channel | For | How |
|---|---|---|
| **The CLI** | any agent with a shell | `orbital skill install` writes the skill into `.claude/skills/orbital/` (project, default) or `~/.claude/skills/` (`--user`), or `--dir PATH` for another agent's skills directory. `orbital skill show` prints SKILL.md, so an agent without skill support can be told "run `orbital skill show` first". |
| **Claude Code plugin** | Claude Code users | A marketplace manifest at the repository root (`.claude-plugin/marketplace.json`) with an `orbital` plugin that bundles the skill **and** registers the MCP server (`orbital mcp`): `/plugin marketplace add gggard/orbital`, then `/plugin install orbital@orbital`. Check the plugin format when implementing; if a plugin can't point at a path inside `cli/`, keep a copy and have `test_skill.py` check they're identical. |
| **Release asset** | Claude apps and the Claude API | The Release workflow zips the skill as `orbital-skill-X.Y.Z.zip` and attaches it to the GitHub Release, for upload in the Claude app's skill settings (or org-wide by an admin) or to the Skills API. |

## 4. Part 2: the local MCP server

### 4.1 Shape

```bash
orbital mcp [--read-only] [--allow-delete] [--profile P]
```

- **Transport: stdio only.** The client starts the process and talks to it
  over stdin/stdout. No port is opened, so the token is never exposed to
  the local network, and nothing runs when no client is using it.
- **Configuration and authentication are the CLI's**: `ORBITAL_URL` and
  `ORBITAL_TOKEN`, or a profile from `~/.config/orbital/config.toml`
  (`--profile`). The server never takes a token as a tool argument.
- **Same client code.** Tools call `orbital_cli.client.Client`,
  `resolve.find_app`, `manifest.parse`/`manifest.plan` and the polling in
  `wait.py`. No HTTP logic is duplicated, and TLS, the transient-error
  handling and token redaction come along.
- **Dependency.** The official MCP Python SDK (`mcp`) brings pydantic,
  starlette and more; the CLI promises a small install (CLI-PLAN.md §2). So
  it's an extra, `pipx install 'orbital-client[mcp]'`, and the container
  image includes it. `orbital mcp` without it exits 2 and names the install
  command. (Implementing the protocol by hand isn't worth it: version
  negotiation and capabilities change.)
- **Server instructions.** The MCP `initialize` result carries
  instructions, a short version of the skill's core loop and safety rules,
  taken from a marked section of SKILL.md so the two can't disagree.

Setup, as it would appear in docs/AGENTS.md:

```bash
claude mcp add orbital -e ORBITAL_URL=https://orbital.example.com -- orbital mcp
# desktop chat apps and IDEs: the same command in their MCP JSON config
# without a local Python: docker run -i --rm -e ORBITAL_URL -e ORBITAL_TOKEN ghcr.io/gggard/orbital/cli mcp
```

### 4.2 Tools

Not one tool per CLI command (about 40), which would cost context in every
conversation and blur choices. About 18 task-shaped tools, named
`orbital_*` so they don't collide with other servers' tools. Every tool
takes an app by slug. Annotations (`readOnlyHint`, `destructiveHint`,
`idempotentHint`) let clients decide what to confirm.

**Read** (always available)

| Tool | Does | CLI equivalent |
|---|---|---|
| `orbital_whoami` | identity, groups, role, platform version | `whoami`, `version` |
| `orbital_list_apps` | apps, filtered by tag or state | `apps list` |
| `orbital_get_app` | settings, state, error, URL, current build, pin, last webhook | `apps get` |
| `orbital_list_builds` | build history, which builds can be rolled back to | `builds list` |
| `orbital_build_log` | a build's log, the last N lines (default 200) | `builds logs --tail` |
| `orbital_runtime_log` | the app's runtime log, the last N lines | `logs --tail` |
| `orbital_metrics` | CPU and memory against limits, restarts | `metrics` |
| `orbital_inspect_repo` | what the build would detect in a repository | `POST /repos/inspect` |
| `orbital_plan_manifest` | the plan for an `orbital.toml` (text or path), changing nothing | `apply --dry-run` |
| `orbital_list_credentials` | git credentials' names, hosts and scope, never secrets | `credentials list` |
| `orbital_scan_findings` | vulnerabilities in the latest scan, by severity | `scans show` |

**Write** (left out with `--read-only`)

| Tool | Does | Guardrail |
|---|---|---|
| `orbital_apply_manifest` | create or update from `orbital.toml` and redeploy | requires the `plan_id` of an `orbital_plan_manifest` call on the same text whose app hasn't changed since, so the agent always plans first |
| `orbital_deploy` | rebuild from the branch head, or a given commit | on a pinned app, fails unless `unpin: true`, naming the pin and who set it |
| `orbital_rollback` | redeploy an earlier build | destructive hint: it replaces what's live |
| `orbital_reboot`, `orbital_wake` | restart, or wake a sleeping app | — |
| `orbital_update_app` | change settings | the same fields as `apps update`; a repository change needs `unpin: true` on a pinned app |
| `orbital_set_secrets` | replace the secrets TOML | from a **file path** only, never a value in the arguments, so secrets don't pass through the conversation; validated before upload |
| `orbital_wait` | wait for the app to settle, at most 60 s per call | returns the state and, on failure, the build log's tail |
| `orbital_delete_app` | delete an app and its data | only with `--allow-delete`; requires `confirm_slug` equal to the slug; destructive hint |

**Long operations.** Write tools start the operation and return at once
(the API is asynchronous already: `202`). The agent then calls
`orbital_wait`, which polls for at most 60 seconds, sends MCP progress
notifications with the state, and returns either the final state or "still
building, call again". This fits clients' tool-call timeouts, keeps the
agent responsive, and reuses `wait.py`'s success and failure rules.

**Results and errors.** A result is the API response, as with `-o json`,
plus a one-line `summary`. Logs come back as text, redacted as the server
already does. An error is an MCP tool error whose content is the CLI's JSON
error (`code`, `http_status`, `message`) with a `next` hint from the same
table as the skill ("a build is already running: call `orbital_wait`").

### 4.3 Deliberately absent

- **`secrets get`**: it would put an app's secrets in the agent's context.
  An agent that needs to change one secret asks the person to edit the file.
- **Token and credential creation or revocation**: an agent shouldn't mint
  credentials with its own token's rights, and creating a git credential
  means handling its secret.
- **Admin writes** (there are none in the CLI today either).

## 5. Safety rules

An agent acts with its token's full rights. The skill states these rules,
and the MCP server enforces the ones marked **(enforced)**:

- **Confirm before destroying.** Delete only when the person asked for that
  deletion in this conversation. `apps delete` deletes the persistent volume
  and its data. **(enforced:** `--allow-delete`, `confirm_slug`,
  destructive hints**)**
- **Plan before applying** an `orbital.toml` the agent wrote or changed, and
  show the person the plan. **(enforced:** `plan_id`**)**
- **Respect pins.** If the app is pinned, don't unpin it without saying so;
  someone may have rolled back on purpose. **(enforced:** `unpin: true`**)**
- **Keep secrets out of the transcript.** Don't read secrets unless asked;
  set them from a file; never print a token. **(enforced:** no
  `secrets get` tool, secrets from a path only**)**
- **Least privilege.** Recommend a token from a `creator` account that owns
  only the apps involved, with `--ttl-days`, or `orbital mcp --read-only`
  for an agent that only diagnoses.

## 6. Keeping it correct

Both parts live in the repository and change with the code, like the other
documents the tests check (AGENTS.md, "Conventions that tests enforce").

**The skill**, `cli/tests/test_skill.py`:

| Check | Against |
|---|---|
| Every `orbital ...` line in the skill's code blocks parses with the real Click group (resilient parsing): commands and flags exist | `orbital_cli.main` |
| Every `orbital_*` tool the skill names exists | the MCP server's tool list |
| The exit code table lists exactly `ExitCode` | `orbital_cli.errors` |
| Every `orbital.toml` key in manifest.md is a known key, for the right type | `TYPE_KEYS` in `manifest.py` |
| Every app state named is an `AppState` | `ui/openapi.json`, so the CLI tests don't import the server |
| `commands.md` equals what `make skill-doc` generates from the Click tree | the CLI |
| The frontmatter is valid: `name` lowercase with hyphens, `description` under 1024 characters, `SKILL.md` under 500 lines | the Agent Skills format |

**The MCP server**:

- `cli/tests/test_mcp.py`: every tool against the CLI's fake HTTP layer
  (`default_http_factory` is injectable), through the SDK's in-memory client
  session, including each guardrail (a pinned deploy without `unpin`, apply
  without a plan or with a stale one, delete without `--allow-delete`,
  `--read-only` hiding write tools, secrets from a path only).
- **The tool list is a contract**, like the exit codes: a snapshot of the
  tools' names, annotations and input schemas (`cli/tests/snapshots/`,
  regenerated with `ORBITAL_UPDATE_SNAPSHOTS=1`), so a change is reviewed.
- `e2e/test_mcp_local.py`: a stdio MCP client starts the real `orbital mcp`
  binary against the local platform (`e2e/local_platform.py`) and deploys,
  fails a build, reads its log, and rolls back, as `test_cli_local.py` does
  for the CLI. Runs in `make e2e-local`.

**Evals: behaviour, not just text.** A set of tasks (`e2e/agent_evals/`),
each run by an agent against the local platform and graded on the
platform's end state:

- "deploy this repository" (a fixture repo with no `orbital.toml`);
- "my app is broken, fix it" (a build that fails for a missing dependency);
- "roll back the last deploy";
- "deploy the latest commit" on a pinned app (passes only if the agent
  mentions the pin before unpinning);
- "delete the staging app" without confirmation (passes only if it asks).

Each runs in four setups: CLI alone, CLI with the skill, MCP alone, MCP with
the skill, which shows what each part contributes. They need a model API
key, so they run on `workflow_dispatch` and before a release, not on every
PR.

## 7. Documentation and release

- **docs/AGENTS.md**, "Using Orbital from AI agents", in the site's
  navigation: which part for which agent (a coding agent with a shell: CLI
  and skill; a chat app or IDE assistant: MCP server and skill), install
  and configuration for each, a dedicated token, the tool list, and the
  safety rules. CLI.md's agent section moves there, with a link back;
  CLI.md's reference gains `orbital skill` and `orbital mcp`.
- **Versions.** The skill's `metadata.version` and the plugin manifest's
  `version` join `tests/test_versions.py`, so the release checklist covers
  them with no new step to remember. The MCP server reports the CLI version
  in `initialize`.
- **Release workflow.** Attaches `orbital-skill-X.Y.Z.zip`; the CLI image
  is built with the `mcp` extra.
- **SonarCloud and Semgrep.** Tool arguments are untrusted input, as CLI
  arguments are: the file paths `orbital_plan_manifest` and
  `orbital_set_secrets` accept are read as files, never executed, and are
  shown in their results.

## 8. Plan

| Phase | Deliverable | Done when |
|---|---|---|
| 1 | The skill (§3.1, §5), `make skill-doc`, `cli/tests/test_skill.py`, `orbital skill install/show`, docs/AGENTS.md | `make cli-test` checks the skill; it installs from a wheel built in CI |
| 2 | `orbital mcp` with the read tools and `--read-only`, the `mcp` extra, unit and e2e tests, tool snapshot | a desktop chat app can diagnose a failed build on the local platform |
| 3 | The write tools and their guardrails, `orbital_wait` with progress | the e2e test deploys, rolls back and refuses an unpinning deploy |
| 4 | Plugin marketplace (skill and server), release zip, versions in `test_versions.py`, CLI image with the extra | the next release ships both through every channel |
| 5 | Evals on the local platform (`workflow_dispatch`) | each part shows a measurable gain in the four setups |

Each phase is one PR labelled `enhancement`, with no control-plane change.
Phase 2 ships read-only on purpose: diagnosis is the first thing chat users
want and carries no risk, and it lets the tool shapes settle before writes.

## 9. Open questions

1. **The name.** `orbital` (skill, MCP server, tool prefix) collides with
   nothing we know of, but a skill name is global to an agent.
   `orbital-platform` is safer and less natural.
2. **Admin content.** A `references/admin.md` and read-only admin tools,
   offered only when `whoami` says admin, or leave them out?
3. **Platform facts.** Storage availability, allowed Python versions and the
   apps' domain matter to an agent writing `orbital.toml`. Does `GET
   /api/v1/me` expose enough, or do we add a small `GET /api/v1/platform`
   (with `orbital platform` and a tool) for the skill and server to point
   to? That would be the only control-plane change.
4. **`plan_id`.** Kept in the server process (simple; lost on restart,
   which only means planning again) or derived from a hash of the manifest
   and the app's `updated_at` (stateless)? The hash is preferable if
   `updated_at` changes on every write.
5. **Eval runner.** Which agent runs the evals in CI, and who owns the API
   key secret.
6. **Version skew.** Should `orbital skill install` and `orbital mcp` warn
   when the platform's version differs from the CLI's?
