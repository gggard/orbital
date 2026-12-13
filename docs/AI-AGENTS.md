# Using Orbital from AI agents

An AI agent can deploy, update, debug and roll back your Orbital apps for
you: a coding agent working in your app's repository (Claude Code and
others), or one in your CI. It does so with the
[`orbital` CLI](CLI.md), and learns how from the **`orbital-platform`
skill**, which ships with the CLI.

The skill teaches the agent what `orbital --help` doesn't: how to write an
`orbital.toml` for each kind of app, what each exit code calls for, how to
read a failed build, and the safety rules below. It only takes room in the
agent's context when a task is about Orbital.

An agent that has no shell (a desktop chat app, an IDE assistant) uses
Orbital through the **MCP server** built into the CLI instead,
`orbital mcp`: the same platform as tools, with the safety rules enforced.
See [The MCP server](#the-mcp-server).

| Your agent | Use |
|---|---|
| a coding agent with a terminal (Claude Code...) | the CLI and the skill; the MCP server too if you like |
| a chat app or IDE assistant that connects to MCP servers | the MCP server (and the skill, if it reads skills) |
| a CI job running fixed commands | the CLI alone ([In CI](#in-ci)) |

## Set up an agent

1. **Install the CLI** where the agent runs:

   ```bash
   pipx install orbital-client          # or: uv tool install orbital-client
   ```

   Install the version of your platform: the skill describes the CLI it
   ships with (see [Versions](#versions)).

2. **Give the agent its own token.** In the console, **My tokens**, or with
   the CLI:

   ```bash
   orbital tokens create my-agent --ttl-days 7
   ```

   Set it in the agent's environment, never in a file it can commit:

   ```bash
   export ORBITAL_URL=https://orbital.example.com
   export ORBITAL_TOKEN=orbpat_...
   ```

   A token has every right of the account that created it. For an agent
   that deploys, prefer an account with the `creator` role that owns only
   the apps involved; for one that only diagnoses, a `viewer` account. A
   short expiry limits the damage if it leaks.

3. **Install the skill.**

   ```bash
   orbital skill install          # this project: ./.claude/skills/orbital-platform/
   orbital skill install --user   # every project: ~/.claude/skills/orbital-platform/
   orbital skill install --dir ~/.agent/skills   # an agent that reads skills from elsewhere
   ```

   Claude Code finds the skill in `.claude/skills/` or `~/.claude/skills/`;
   other agents that read the same `SKILL.md` format take `--dir`. Run the
   command again after upgrading the CLI: it replaces the earlier copy of
   the skill, never anything else.

   An agent that doesn't read skills can still use it: tell it to run
   `orbital skill show` first, then the reference files it points to
   (`orbital skill show references/troubleshooting.md`).

Then ask the agent, in plain words: *deploy this repository to Orbital*,
*why is the sales dashboard down?*, *roll back the last deploy*.

## What the skill contains

| File | What the agent learns |
|---|---|
| `SKILL.md` | setup, the CLI's contract (JSON output, exit codes), the look-change-verify loop, the safety rules |
| `references/manifest.md` | `orbital.toml` for Streamlit apps, Python web apps and static sites; what the build looks for in a repository |
| `references/troubleshooting.md` | each app state and failure: how it shows in the logs, how to fix it |
| `references/access.md` | tokens, private repositories, secrets, visibility |
| `references/commands.md` | every command and option, generated from the CLI |

`orbital skill path` prints where the packaged copy is.

## Safety rules the skill gives

The agent acts with the token's rights, so the skill tells it to:

- delete an app, a credential or a token only when you asked for that
  deletion (deleting an app also deletes its persistent volume);
- run `orbital apply --dry-run` and show you the plan before applying an
  `orbital.toml` it wrote or changed;
- tell you before unpinning an app that someone rolled back on purpose (a
  plain `orbital deploy` unpins it);
- keep secrets out of the conversation: no `orbital secrets get` unless you
  ask, secrets set from a file you edit, never a value on a command line;
- not make an app public, or change who can manage it, unless you ask.

The CLI backs some of these up: it never prompts without a terminal, and a
destructive command without `--yes` fails with exit code 2 instead of
proceeding.

## Versions

The skill and the CLI are one package with one version, and they describe
the platform of the same release. `orbital version` compares the CLI with
the platform: the same major and minor version is a match (a different
patch is fine). On a mismatch it prints a warning on stderr with the command
that installs the matching CLI, and so does `orbital skill install`:

```text
warning: this CLI is 0.7.0 but the platform is 0.6.2; commands, the skill and
its examples follow 0.7.0. For the matching CLI: pipx install 'orbital-client==0.6.*'
```

Neither refuses to work: you may be about to upgrade the platform. The skill
tells the agent to check first and to tell you about a mismatch.

## What the platform offers

`orbital platform` (`GET /api/v1/platform`) gives the facts that differ from
one platform to the next, which an agent needs before it writes an
`orbital.toml`: the Python versions, how app URLs look, whether apps can
have persistent storage and how much, CPU and memory, hibernation and
git-poll limits. The skill has the agent read them rather than assume.

```bash
$ orbital platform -o table
version          0.7.0
app types        streamlit, static, python
python           3.12, 3.13
default python   3.12
app URLs         https://{slug}.apps.example.com
storage          up to 10Gi
cpu              250m (limit 1)
memory           512Mi (limit 2Gi)
hibernate after  43200s by default (max 604800s)
git poll every   600s by default (min 60s)
```

## The MCP server

`orbital mcp` serves Orbital to an agent as [MCP](https://modelcontextprotocol.io)
tools. The agent's MCP client starts it on your machine and talks to it over
stdin and stdout: it opens no port, uses the CLI's URL and token (the
environment, or a profile from `orbital login`), and stops when the client
does. It needs the `mcp` extra, a larger install than the CLI alone:

```bash
pipx install 'orbital-client[mcp]'
```

Then add it to your agent. Claude Code:

```bash
claude mcp add orbital-platform -e ORBITAL_URL=https://orbital.example.com -- orbital mcp
```

A client configured with JSON (desktop chat apps, IDEs) takes the same
command:

```json
{
  "mcpServers": {
    "orbital-platform": {
      "command": "orbital",
      "args": ["mcp"],
      "env": {"ORBITAL_URL": "https://orbital.example.com"}
    }
  }
}
```

Give it the token as for the CLI: `ORBITAL_TOKEN` in the client's `env`,
or a profile saved with `orbital login` beforehand (then no token is in the
client's configuration). The client shows the server as `orbital-platform`.

**Options**

| Option | |
|---|---|
| `--read-only` | Only the tools that look: for an agent that diagnoses and changes nothing |
| `--allow-delete` | Also serve `orbital_delete_app`, which is left out by default |
| `--profile NAME` | Another profile from your config file (a global option) |

**The tools**

| Tool | Does |
|---|---|
| `orbital_whoami`, `orbital_platform` | your role and the version check; what the platform offers |
| `orbital_list_apps`, `orbital_get_app`, `orbital_list_builds`, `orbital_metrics` | look at apps |
| `orbital_build_log`, `orbital_runtime_log`, `orbital_scan_findings` | diagnose |
| `orbital_inspect_repo`, `orbital_list_credentials` | before creating an app |
| `orbital_plan_manifest`, `orbital_apply_manifest` | create or update from an `orbital.toml` |
| `orbital_deploy`, `orbital_rollback`, `orbital_reboot`, `orbital_wake`, `orbital_update_app` | change an app |
| `orbital_set_secrets` | replace an app's secrets from a file |
| `orbital_wait` | wait, a minute at most per call, until an app has settled |
| `orbital_delete_app` | only with `--allow-delete` |

**Rules the server enforces.** The skill asks an agent to follow the
safety rules above; the server refuses what breaks the ones code can check:

- `orbital_apply_manifest` needs the `plan_id` that `orbital_plan_manifest`
  returned for the same manifest and the app as it is now. If either changed
  in between, nothing is applied and the new plan comes back to be shown.
- A deploy of the branch head, or a change of branch or repository, on a
  pinned app is refused unless the agent passes `unpin=true`, which the
  skill tells it to ask you about.
- Deleting needs `--allow-delete` and the app's slug repeated.
- Secrets are set from a file's path, never from a value in the tool's
  arguments, and no tool reads secrets, or creates or revokes tokens and git
  credentials.
- Tools that change something are marked as such, and rollback, secrets and
  deletion as destructive, so your client can ask you before each call.

When the server's version differs from the platform's, it prints the
warning on stderr and tells the agent in its instructions.

## In CI

A CI job doesn't need the skill: it runs fixed commands. See
[Using the CLI in CI](CLI.md#using-the-cli-in-ci) and
[CI token hygiene](CLI.md#ci-token-hygiene). An agent running in CI (for
example one that fixes a failed deploy) installs the skill like any other:
`orbital skill install` in the job, before the agent starts.
