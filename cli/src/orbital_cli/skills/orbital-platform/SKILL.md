---
name: orbital-platform
description: >-
  Deploy, update, debug and roll back apps on an Orbital platform with the
  `orbital` CLI: Streamlit apps, Python web apps (Gradio, Dash, FastAPI...)
  and static sites, `orbital.toml`, failed builds and rollouts, secrets,
  private repositories. Use when the user mentions Orbital, `orbital.toml`,
  the `orbital` command, or deploying an app to their Orbital platform.
license: GPL-3.0-or-later
metadata:
  version: 0.6.0
---

# Orbital

Orbital builds apps from a git repository and runs them on Kubernetes. You
drive it with the `orbital` CLI, a thin client over its REST API. Never
talk to Kubernetes, the registry or the build pods directly.

## Before anything

If tools named `orbital_*` are available (the `orbital-platform` MCP
server), use them: see "With the MCP server" below. Otherwise, use the CLI:

1. **The CLI.** Run `orbital version`. If it's missing, install it with
   `pipx install orbital-client` (or `uv tool install orbital-client`).
2. **Versions.** `orbital version` warns when the CLI and the platform are
   different releases. This skill follows the CLI: on a mismatch, tell the
   person before relying on a command or field, and suggest the matching
   CLI that the warning names.
3. **Credentials.** The CLI reads `ORBITAL_URL` and `ORBITAL_TOKEN` from the
   environment, or a profile saved by `orbital login`. If neither is set, ask
   the person to set them; suggest a dedicated token
   (references/access.md). Never pass `--token` on a command line, never
   print a token, and don't read the config file to find one.
4. **Who and where.** `orbital whoami` (your role: `viewer` can only look,
   `creator` can create and manage apps of its groups) and `orbital
   platform` (Python versions, how app URLs look, whether storage is
   offered, limits). Use these facts, not the examples in this skill.

## The contract

- Set `ORBITAL_OUTPUT=json` (or pass `-o json`). Every command then prints
  the API's response as one JSON document on stdout; logs and secrets stay
  raw text.
- An error is one JSON object on stderr:
  `{"error": {"code": 5, "http_status": 409, "message": "..."}}`.
- The exit code says what happened. Branch on it, not on messages:

| Exit | Meaning | What to do |
|---|---|---|
| 0 | success | — |
| 1 | unexpected: network, server error, bug | retry once; then report the message |
| 2 | usage: bad flag, invalid `orbital.toml`, missing `--yes` | fix the command; never add `--yes` on your own (see Safety) |
| 3 | authentication or permission (401/403) | the token is missing, expired, or the role can't do this: tell the person |
| 4 | not found (404): unknown app, build, credential | `orbital apps list`; an app you can't see also answers 404 |
| 5 | conflict (409), e.g. a build is already running | `orbital wait APP`, then decide again |
| 6 | validation (422): a field the API refused | read the message; check `orbital platform` for allowed values |
| 7 | `--wait` timed out | the operation goes on server-side: `orbital status APP`, `orbital wait APP` |
| 8 | the awaited build, rollout or scan gate failed | diagnose (references/troubleshooting.md); don't just retry |

- The CLI never prompts when stdin isn't a terminal. A command that would
  ask for confirmation fails with exit 2 instead.

## The core loop

Look, change, verify. For an app described by an `orbital.toml` in the
repository (references/manifest.md):

```bash
export ORBITAL_OUTPUT=json
orbital status sales-dashboard                 # state, error, URL, pin
orbital apply -f orbital.toml --dry-run        # what would change: show the person
orbital apply -f orbital.toml --wait           # create or update, then deploy
orbital status sales-dashboard                 # running? open its url
```

Without a manifest, the same with `orbital apps create`, `orbital apps
update` and `orbital deploy`, each with `--wait`. `--wait` exits 0 once the
app runs the new build, 8 if the build or the rollout failed (the app's
error and the build log's tail are on stderr), 7 on timeout.

An app's `state` is one of `created`, `building`, `deploying`, `running`,
`sleeping` (hibernated: `orbital wake APP`), `build_failed`,
`deploy_failed` or `deleting`. For the failed ones, read
references/troubleshooting.md.

## Safety

You act with the full rights of the token. So:

- **Never delete without being asked.** Pass `--yes` to `orbital apps
  delete`, `orbital credentials delete` or `orbital tokens revoke` only when
  the person asked for that deletion in this conversation. Deleting an app
  also deletes its persistent volume and the data on it.
- **Show the plan first.** Before applying an `orbital.toml` you wrote or
  changed, run `orbital apply --dry-run` and show the person what changes.
- **Respect pins.** If `orbital status` shows `pinned to` (the
  `pinned_commit` field), someone rolled back or deployed a given commit on
  purpose. A plain `orbital deploy` unpins the app, and so does changing its
  branch or repository. Say so and ask before doing either.
- **Keep secrets out of the conversation.** Don't run `orbital secrets
  get` unless the person asks to see the secrets. To change them, have the
  person edit a file, then `orbital secrets set APP -f FILE`; never put a
  secret's value on a command line or in a file you commit. `orbital.toml`
  never holds secrets.
- **Don't widen access on your own.** Making an app public (`--public`),
  adding groups or sharing a credential changes who can see an app or a
  repository: only when asked.

## Common tasks

| Task | Commands |
|---|---|
| Deploy a repository for the first time | references/manifest.md, then the core loop |
| Redeploy the latest commit | `orbital deploy APP --wait` (unpins: check first) |
| Deploy a given commit | `orbital deploy APP --commit SHA --wait` (40 characters; pins the app) |
| Roll back | `orbital builds list APP`, then `orbital rollback APP [BUILD] --wait` (pins the app) |
| Why is it broken? | references/troubleshooting.md |
| Restart without rebuilding | `orbital reboot APP --wait` |
| Change a setting | `orbital apps update APP --python-version 3.13 --wait` (or edit `orbital.toml` and apply) |
| Set secrets | `orbital secrets set APP -f secrets.toml --wait` |
| A private repository | references/access.md |
| Logs | `orbital builds logs APP` (latest build), `orbital logs APP --tail 200` (runtime) |
| Every command and flag | references/commands.md |

## With the MCP server

The tools are the same platform behind the same rules, and some rules are
enforced: they refuse rather than act.

| Task | Tools |
|---|---|
| Before anything | `orbital_whoami` (role, version check), `orbital_platform` |
| Look | `orbital_list_apps`, `orbital_get_app`, `orbital_list_builds`, `orbital_metrics` |
| Deploy from `orbital.toml` | `orbital_plan_manifest`, show the plan, `orbital_apply_manifest` with its `plan_id` |
| Other changes | `orbital_deploy`, `orbital_rollback`, `orbital_reboot`, `orbital_wake`, `orbital_update_app` |
| Wait | `orbital_wait`, again while `done` is false (at most a minute per call) |
| Diagnose | `orbital_build_log`, `orbital_runtime_log`, `orbital_scan_findings`, `orbital_inspect_repo` |
| Secrets | `orbital_set_secrets` with the path of a file the person wrote |
| Private repositories | `orbital_list_credentials` (the person creates credentials) |
| Delete | `orbital_delete_app`, only served with `--allow-delete`, the slug repeated |

- A write tool returns at once; then call `orbital_wait`.
- `orbital_apply_manifest` refuses a `plan_id` from before a change and
  returns the new plan: show it again.
- A deploy, update or apply that would unpin a pinned app refuses until you
  pass `unpin=true`: ask the person first.
- A tool error is the CLI's JSON error, with `code` as in the exit-code
  table and a `next` step.

## References

- `references/manifest.md`: `orbital.toml` for each app type, what the
  build detects in a repository, and how `apply` plans.
- `references/troubleshooting.md`: each failure, how it shows, how to fix it.
- `references/access.md`: tokens, private repositories, secrets, groups.
- `references/commands.md`: every command and option (generated from the CLI).

An agent that doesn't load skills can read these with `orbital skill show
references/troubleshooting.md`.
