# Proposal: agent skills for using Orbital

Status: **draft**, for discussion. Nothing here is implemented yet.

## 1. Why

The CLI was built for agents from the start: it prints JSON when it isn't on
a terminal, has stable exit codes, never prompts without a TTY, and offers
`apply --dry-run` (docs/CLI.md, "Using the CLI from an AI agent"). An agent
still has to *find* all of that, though. Today it learns Orbital by reading
`orbital --help` or a 570-line CLI.md, and it misses the rules that matter
most:

- an `orbital.toml` must use the fields of its app type (`TYPE_KEYS`), and a
  python app's `start_command` must listen on `$PORT` with no shell;
- a pinned app (after `rollback` or `deploy --commit`) is unpinned by a
  plain `deploy`, which may undo a person's rollback;
- `--token` leaks into process listings, and `secrets get` prints secrets
  into the agent's transcript;
- exit 5 means "a build is already running: `orbital wait`", and exit 8
  means "read the build log", not "retry".

An **agent skill** packages this: a `SKILL.md` file with a short
description that the agent reads at startup, and a body plus reference files
it loads only when a task is about Orbital. Claude Code, the Claude apps and
the Claude API read skills, and other coding agents read the same `SKILL.md`
format. A skill costs the agent almost nothing until it's needed, and it
teaches the CLI rather than replacing it.

## 2. Goals and non-goals

**Goals**

1. An agent that has the skill and the CLI can, without help: make a
   repository deployable (`orbital.toml`), deploy it, diagnose a failed
   build or rollout, roll back, and manage secrets and git credentials,
   following the safety rules in §4.
2. The skill matches the CLI it's used with: same release, same version.
3. Tests keep it correct: a renamed command, flag, exit code, app state or
   `orbital.toml` key fails CI, as `make access-doc` and the SPEC.md state
   diagram already do for their documents.
4. It installs in one command wherever the agent runs.

**Non-goals (for now)**

- Skills for developing Orbital itself. AGENTS.md covers that.
- An MCP server. It would serve agents without a shell (see §7), but the
  CLI already is the tool interface for agents that have one.
- Admin operations beyond the read-only `orbital admin` commands.

## 3. What the skill contains

**One skill, named `orbital`**, rather than several (deploy, troubleshoot,
admin...). Skills that overlap compete to trigger; one skill with a precise
description and progressive disclosure triggers reliably and keeps a single
entry point.

```
orbital/
├── SKILL.md                  # < 300 lines: when to use, setup, the core loop, safety rules
└── references/
    ├── manifest.md           # orbital.toml per app type, repository detection, apply --dry-run
    ├── troubleshooting.md    # state -> next command; reading build and runtime logs; common failures
    ├── commands.md           # every command and flag (generated, see §5)
    └── access.md             # tokens, private repositories, secrets, groups and visibility
```

**SKILL.md**

- *Frontmatter.* `name: orbital`; a description naming the triggers:
  "Deploy, update, debug and roll back apps on an Orbital platform with the
  `orbital` CLI: Streamlit, Python and static sites, `orbital.toml`, build
  failures, secrets, private repositories. Use when the user mentions
  Orbital, `orbital.toml`, or deploying an app to their Orbital platform."
- *Setup.* Check `orbital version`; if it's missing, `pipx install
  orbital-client` (or the container image). Authenticate with
  `ORBITAL_URL` and `ORBITAL_TOKEN` only; never `--token`; ask the person for
  a dedicated token rather than reading their config file.
- *The contract.* `ORBITAL_OUTPUT=json`, errors as one JSON object on
  stderr, the exit code table and what to do for each code.
- *The core loop.* Inspect (`status`), change (`apply --dry-run`, then
  `apply --wait`), verify (`status`, the URL), on exit 8 read
  `builds logs --tail` and consult troubleshooting.md.
- *Safety rules* (§4).
- *Platform-specific facts are discovered, not assumed*: whether storage is
  offered, the Python versions, the app domain. `orbital whoami` and the API
  say; the skill says where to look (see §8, open question 3).

**troubleshooting.md** is the part agents need most, and it's grounded in
the code: each `AppState` (`build_failed`, `deploy_failed`, `sleeping`...)
with the command that explains it, and the failures we see in practice (no
dependency file found by `detect`, wrong `main_file`, a `start_command` that
doesn't listen on `$PORT`, a health path that returns 404, a credential for
the wrong host), each with its symptom in the log and its fix.

## 4. Safety rules the skill states

An agent acts with its token's full rights, so the skill makes these
explicit:

- **Confirm before destroying.** Pass `--yes` to `apps delete`,
  `credentials delete` or `tokens revoke` only when the person asked for
  that deletion in this conversation. `apps delete` deletes the persistent
  volume and its data.
- **Dry-run before applying** an `orbital.toml` the agent wrote or changed,
  and show the person the diff.
- **Respect pins.** If `status` shows `pinned to`, don't run a plain
  `deploy` (it unpins) without saying so; someone may have rolled back on
  purpose.
- **Keep secrets out of the transcript.** Don't run `secrets get` unless
  asked; write secrets to a file and `secrets set -f`, never inline them in a
  command; never print `ORBITAL_TOKEN` or a git token.
- **Least privilege.** Recommend a token from a `creator` account that owns
  only the apps involved, with `--ttl-days`.

## 5. Keeping it correct

The skill lives in the repository and changes with the code, like the other
documents the tests check (AGENTS.md, "Conventions that tests enforce"). A
new test module, `cli/tests/test_skill.py`:

| Check | Against |
|---|---|
| Every `orbital ...` line in the skill's code blocks parses with the real Click group (`main.make_context`, resilient parsing): commands and flags exist | `orbital_cli.main` |
| The exit code table lists exactly `ExitCode` | `orbital_cli.errors` |
| Every `orbital.toml` key in manifest.md is a known key, for the right type | `TYPE_KEYS` in `manifest.py` |
| Every app state named is an `AppState` | `src/orbital/models.py` (via `ui/openapi.json`, so the CLI tests don't import the server) |
| `commands.md` equals what `make skill-doc` generates from the Click tree | the CLI |
| The frontmatter is valid: `name` lowercase with hyphens, `description` under 1024 characters, `SKILL.md` under 500 lines | the Agent Skills format |

`make skill-doc` regenerates `commands.md` from the Click command tree, as
`make access-doc` does for the permission tables, so the command reference
can't drift.

**Behaviour, not just text: evals.** A set of tasks (`e2e/skill_evals/`),
each run by an agent with the skill against the local platform
(`e2e/local_platform.py`, simulated cluster and git hosts) and graded on
the platform's end state:

- "deploy this repository" (a fixture repo with no `orbital.toml`);
- "my app is broken, fix it" (a build that fails for a missing dependency);
- "roll back the last deploy";
- "deploy the latest commit" on a pinned app (passes only if the agent
  mentions the pin before unpinning);
- "delete the staging app" without confirmation (passes only if it asks).

They need a model API key, so they run on `workflow_dispatch` and before a
release, not on every PR. Each is also run without the skill, to show the
skill helps.

## 6. Delivery

The skill's single source is `cli/src/orbital_cli/skills/orbital/`, shipped
as package data in the `orbital-client` wheel. Every channel below reads
that directory, so the skill always has the CLI's version.

| Channel | For | How |
|---|---|---|
| **The CLI** | any agent with a shell | `orbital skill install` writes the skill into `.claude/skills/orbital/` (project, default) or `~/.claude/skills/` (`--user`), or `--dir PATH` for another agent's skills directory. `orbital skill show` prints SKILL.md, so an agent without skill support can be told "run `orbital skill show` first". `orbital skill path` prints where the packaged copy is. |
| **Claude Code plugin** | Claude Code users | A marketplace manifest at the repository root (`.claude-plugin/marketplace.json`) and a plugin that points at the skill directory: `/plugin marketplace add gggard/orbital`, then `/plugin install orbital@orbital`. Check the plugin format when implementing; if a plugin can't point at a path inside `cli/`, keep a copy and have `test_skill.py` check they're identical. |
| **Release asset** | Claude apps and the Claude API | The Release workflow zips the skill as `orbital-skill-X.Y.Z.zip` and attaches it to the GitHub Release. A person uploads it in the Claude app's skill settings; an organization admin can provision it for everyone; an API user uploads it to the Skills API. |
| **Documentation** | people setting agents up | A new `docs/AGENTS.md` ("Using Orbital from AI agents") in the site's navigation: install the CLI and the skill, create a dedicated token, which channel for which agent. CLI.md's agent section moves there, with a link back. |
| **The console** (later) | people setting agents up | On **My tokens**, a "Use with an agent" panel after a token is created: the `ORBITAL_URL` of this platform and the three commands to paste. |

**Release integration.** The skill's version (`metadata.version` in the
frontmatter, and the plugin manifest's `version`) joins
`tests/test_versions.py`, so the release checklist in docs/DEVELOPMENT.md
covers it with no new step to remember. The release notes mention skill
changes under the CLI.

## 7. Agents without a shell

The Claude apps run skills in a sandbox whose network usually can't reach a
self-hosted control plane, and many platforms are on private networks. There
the skill can still help a person *write* an `orbital.toml` or read a build
log they paste, but it can't deploy. A remote MCP server on the control
plane (OAuth through the platform's OIDC login) would close that gap. It's a
separate proposal; the skill's safety rules and troubleshooting content
would carry over to it unchanged.

## 8. Open questions

1. **The name.** `orbital` collides with nothing we know of, but a skill
   name is global to an agent. `orbital-platform` is safer and less natural.
2. **Admin content.** A separate `references/admin.md` for the read-only
   admin commands, loaded only when `whoami` says admin, or leave it out?
3. **Platform facts.** Storage availability, allowed Python versions and the
   apps' domain matter to an agent writing `orbital.toml`. Does `GET
   /api/v1/me` expose enough, or do we add a small `GET /api/v1/platform`
   (and `orbital platform`) the skill can point to?
4. **Eval runner.** Which agent runs the evals in CI (Claude Code headless,
   or the API with a minimal tool loop), and who owns the API key secret.
5. **Version skew.** A skill installed from a new CLI, used against an older
   platform: should `orbital skill install` warn when `orbital version`
   reports a different platform version?

## 9. Plan

| Phase | Deliverable | Done when |
|---|---|---|
| 1 | Skill content (§3, §4), `make skill-doc`, `cli/tests/test_skill.py`, `orbital skill install/show/path`, docs/AGENTS.md | `make cli-test` checks the skill; the skill installs from a wheel built in CI |
| 2 | Plugin marketplace manifest, release zip asset, version in `test_versions.py`, DEVELOPMENT.md release notes | the next release ships the skill through all three channels |
| 3 | Evals on the local platform (`workflow_dispatch`), console panel | evals pass with the skill and show a difference without it |
| later | MCP server proposal (§7) | — |

Phase 1 is one PR labelled `enhancement`, with no server change; phase 2
lands in or just before the next release PR.
