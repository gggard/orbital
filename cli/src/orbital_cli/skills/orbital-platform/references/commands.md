# Command reference

Generated from the CLI by `make skill-doc`: don't edit by hand. Every
command also prints its own help with `-h`.

Global options, accepted anywhere on the command line: `--url URL`,
`--profile NAME`, `-o, --output table|json|name`, `--no-input`, `-q,
--quiet`, `-v, --verbose` (and `--token`, `--token-stdin`: prefer
`ORBITAL_TOKEN`).

## orbital analytics

`orbital analytics APP [OPTIONS]`

Views and unique viewers.

## orbital apply

`orbital apply [OPTIONS]`

Create the app described by the manifest, or update the settings that differ and redeploy. Secrets are never read from the manifest.

| Option | |
|---|---|
| `-f, --file <path>` | Manifest to apply [default: orbital.toml] |
| `--redeploy / --no-redeploy` | Redeploy after applying, even if no setting needs a rebuild [default: redeploy] |
| `--dry-run` | Print the plan and change nothing |
| `--wait` | Block until the resulting deploy succeeds (exit 0) or fails (exit 8) |
| `--follow` | Stream build logs to stderr while waiting (implies --wait) |
| `--timeout DURATION` | Give up waiting after this long (90s, 10m, 1h); exit code 7 [default: 15m] |

## orbital apps clone

`orbital apps clone APP SLUG [OPTIONS]`

Create an app from another one's settings, and start its first build.

| Option | |
|---|---|
| `--repo <str>` | Git repository URL |
| `--type <streamlit\|static\|python>` | App type: a clone is how an app changes type |
| `--branch <str>` | Git branch to track [create default: main] |
| `--main-file <str>` | Streamlit entry point |
| `--python-version <str>` | Python version (streamlit, python) |
| `--build-command <str>` | npm build command (static) |
| `--output-dir <str>` | Directory served (static) |
| `--start-command COMMAND` | Command that starts the app, run from the repository root without a shell; it must listen on $PORT, all interfaces, e.g. 'uvicorn main:app --host 0.0.0.0 --port $PORT' (python; required) |
| `--health-path PATH` | Path the probes request [default: /] (python) |
| `--public / --private` | Public, or behind login |
| `--allowed-group GROUP` | Viewer group (repeatable) |
| `--owner-group GROUP` | Owner group (repeatable) |
| `--tag TAG` | Tag (repeatable) |
| `--hibernate / --no-hibernate` | Scale to zero when idle |
| `--hibernate-after-seconds <int range>` | [x>=1] |
| `--poll / --no-poll` | Poll the branch for new commits |
| `--poll-interval-seconds <int range>` | [x>=1] |
| `--storage-size SIZE` | Persistent volume at $ORBITAL_DATA_DIR (/data), e.g. 1Gi (streamlit, python; if the platform offers it). It can grow, never shrink; deleting the app deletes it |
| `--no-storage` | No persistent volume (the source's is never copied) |
| `--git-credential NAME` | Credential for a private repository (see `orbital credentials`); its access to the branch is tested first |
| `--no-git-credential` | No credential (a public repository) |
| `--secrets-file <path>` | Secrets TOML instead of the source's ('-' for stdin) |
| `--no-secrets` | Don't copy the source's secrets |
| `--wait` | Block until the first deploy succeeds (exit 0) or fails (exit 8) |
| `--follow` | Stream build logs while waiting |
| `--timeout DURATION` | Give up waiting after this long (90s, 10m, 1h); exit code 7 [default: 15m] |

## orbital apps create

`orbital apps create SLUG [OPTIONS]`

Create an app and start its first build.

| Option | |
|---|---|
| `--repo <str>` | Git repository URL [required] |
| `--type <streamlit\|static\|python>` | App type [default: streamlit] |
| `--branch <str>` | Git branch to track [create default: main] |
| `--main-file <str>` | Streamlit entry point |
| `--python-version <str>` | Python version (streamlit, python) |
| `--build-command <str>` | npm build command (static) |
| `--output-dir <str>` | Directory served (static) |
| `--start-command COMMAND` | Command that starts the app, run from the repository root without a shell; it must listen on $PORT, all interfaces, e.g. 'uvicorn main:app --host 0.0.0.0 --port $PORT' (python; required) |
| `--health-path PATH` | Path the probes request [default: /] (python) |
| `--public / --private` | Public, or behind login |
| `--allowed-group GROUP` | Viewer group (repeatable) |
| `--owner-group GROUP` | Owner group (repeatable) |
| `--tag TAG` | Tag (repeatable) |
| `--hibernate / --no-hibernate` | Scale to zero when idle |
| `--hibernate-after-seconds <int range>` | [x>=1] |
| `--poll / --no-poll` | Poll the branch for new commits |
| `--poll-interval-seconds <int range>` | [x>=1] |
| `--storage-size SIZE` | Persistent volume at $ORBITAL_DATA_DIR (/data), e.g. 1Gi (streamlit, python; if the platform offers it). It can grow, never shrink; deleting the app deletes it |
| `--git-credential NAME` | Credential for a private repository (see `orbital credentials`); its access to the branch is tested first |
| `--secrets-file <path>` | Secrets TOML to set at creation ('-' for stdin) |
| `--wait` | Block until the first deploy succeeds (exit 0) or fails (exit 8) |
| `--follow` | Stream build logs while waiting |
| `--timeout DURATION` | Give up waiting after this long (90s, 10m, 1h); exit code 7 [default: 15m] |

## orbital apps delete

`orbital apps delete APP [OPTIONS]`

Delete an app and all its resources, including its persistent volume and the data on it.

| Option | |
|---|---|
| `-y, --yes` | Skip the confirmation (required when non-interactive) |
| `--wait` | Block until the app and its resources are gone; it succeeds (exit 0) or fails (exit 8) |
| `--timeout DURATION` | Give up waiting after this long (90s, 10m, 1h); exit code 7 [default: 5m] |

## orbital apps get

`orbital apps get APP [OPTIONS]`

Show one app.

## orbital apps list

`orbital apps list [OPTIONS]`

List the apps you can see.

| Option | |
|---|---|
| `--tag <list[str]>` | Only apps with this tag (repeatable) |
| `--state <list[str]>` | Only apps in this state (repeatable) |

## orbital apps open

`orbital apps open APP [OPTIONS]`

Open the app in a browser (prints the URL when non-interactive).

## orbital apps update

`orbital apps update APP [OPTIONS]`

Change an app's settings. Changing the repository, branch, main file, Python version, build command, output dir or start command triggers a rebuild (a new repository's credential is checked again); a new health path restarts the app; adding or growing storage restarts the app (with a few seconds of downtime); changing the git credential does neither (redeploy to build with it).

| Option | |
|---|---|
| `--repo <str>` | Another git repository URL: the app is rebuilt from it, and its earlier builds can no longer be redeployed |
| `--branch <str>` | Git branch to track [create default: main] |
| `--main-file <str>` | Streamlit entry point |
| `--python-version <str>` | Python version (streamlit, python) |
| `--build-command <str>` | npm build command (static) |
| `--output-dir <str>` | Directory served (static) |
| `--start-command COMMAND` | Command that starts the app, run from the repository root without a shell; it must listen on $PORT, all interfaces, e.g. 'uvicorn main:app --host 0.0.0.0 --port $PORT' (python; required) |
| `--health-path PATH` | Path the probes request [default: /] (python) |
| `--public / --private` | Public, or behind login |
| `--allowed-group GROUP` | Viewer group (repeatable) |
| `--owner-group GROUP` | Owner group (repeatable) |
| `--tag TAG` | Tag (repeatable) |
| `--hibernate / --no-hibernate` | Scale to zero when idle |
| `--hibernate-after-seconds <int range>` | [x>=1] |
| `--poll / --no-poll` | Poll the branch for new commits |
| `--poll-interval-seconds <int range>` | [x>=1] |
| `--storage-size SIZE` | Persistent volume at $ORBITAL_DATA_DIR (/data), e.g. 1Gi (streamlit, python; if the platform offers it). It can grow, never shrink; deleting the app deletes it |
| `--git-credential NAME` | Credential for a private repository (see `orbital credentials`); its access to the branch is tested first |
| `--no-git-credential` | Detach the credential (a public repository) |
| `--wait` | Block until the rebuild or restart, if one is needed, succeeds (exit 0) or fails (exit 8) |
| `--follow` | Stream build logs while waiting |
| `--timeout DURATION` | Give up waiting after this long (90s, 10m, 1h); exit code 7 [default: 15m] |

## orbital builds list

`orbital builds list APP [OPTIONS]`

Build history, newest first.

## orbital builds logs

`orbital builds logs APP [BUILD] [OPTIONS]`

Print a build's log (always raw text).

| Option | |
|---|---|
| `-f, --follow` | Keep printing new lines until the build finishes |
| `--timeout DURATION` | Give up waiting after this long (90s, 10m, 1h); exit code 7 [default: 30m] |

## orbital credentials create

`orbital credentials create NAME [OPTIONS]`

Create a credential: an HTTPS token ($ORBITAL_GIT_TOKEN, --token-file or a prompt) or an SSH deploy key ($ORBITAL_GIT_PRIVATE_KEY or --private-key-file, with $ORBITAL_GIT_KNOWN_HOSTS or --known-hosts-file). A file given explicitly wins over the environment.

| Option | |
|---|---|
| `--host <str>` | Git host it's for, e.g. github.com; it's only ever sent there [required] |
| `--token-file <path>` | HTTPS token: a file holding it, or '-' for stdin [default: $ORBITAL_GIT_TOKEN, else a prompt] |
| `--username <str>` | User name sent with the token [default: x-access-token; GitLab: oauth2] |
| `--private-key-file <path>` | SSH deploy key: the unencrypted private key file ('-' for stdin) [default: $ORBITAL_GIT_PRIVATE_KEY] |
| `--known-hosts-file <path>` | SSH deploy key: the host's known_hosts lines (ssh-keyscan HOST > FILE) [default: $ORBITAL_GIT_KNOWN_HOSTS] |
| `--group GROUP` | Share with the apps of this group (repeatable) [default: for one app, attached by you] |
| `--platform` | Usable by every app (admins only) |

## orbital credentials delete

`orbital credentials delete CREDENTIAL [OPTIONS]`

Delete a credential. Refused (exit 5) while an app uses it.

| Option | |
|---|---|
| `-y, --yes` | Skip the confirmation (required when non-interactive) |

## orbital credentials list

`orbital credentials list [OPTIONS]`

List the credentials you can see (their secrets are never shown).

## orbital deploy

`orbital deploy APP [OPTIONS]`

Rebuild from the head of the tracked branch and redeploy.

| Option | |
|---|---|
| `--commit SHA` | Build this commit (its full 40-character id) instead of the branch head, and pin the app to it |
| `--wait` | Block until the build and rollout succeeds (exit 0) or fails (exit 8) |
| `--follow` | Stream build logs to stderr while waiting (implies --wait) |
| `--timeout DURATION` | Give up waiting after this long (90s, 10m, 1h); exit code 7 [default: 15m] |

## orbital health

`orbital health [OPTIONS]`

Check the control plane's /healthz (exit 0 when healthy).

## orbital login

`orbital login [OPTIONS]`

Validate an API token and store it in the config file.

| Option | |
|---|---|
| `--token-stdin` | Read the token from stdin instead of prompting |

## orbital logout

`orbital logout [OPTIONS]`

Remove the stored token from the config file (does not revoke it: use `orbital tokens revoke` for that).

## orbital logs

`orbital logs APP [OPTIONS]`

Print the app's runtime logs (always raw text).

| Option | |
|---|---|
| `-f, --follow` | Stream new lines as they arrive |
| `--tail <int range>` | Number of recent lines [default: 500; x>=1] |

## orbital mcp

`orbital mcp [OPTIONS]`

Serve Orbital to an AI agent as MCP tools, on stdin/stdout.

| Option | |
|---|---|
| `--read-only` | Serve the read tools only: look and diagnose, change nothing |
| `--allow-delete` | Also serve orbital_delete_app (off by default) |

## orbital metrics

`orbital metrics APP [OPTIONS]`

Current CPU and memory against the app's limits, and restarts.

## orbital platform

`orbital platform [OPTIONS]`

What the platform offers apps: Python versions, app URLs, storage, resources, hibernation and git-poll limits. Read it before writing an orbital.toml.

## orbital reboot

`orbital reboot APP [OPTIONS]`

Restart the app without rebuilding (clears in-memory state and caches).

| Option | |
|---|---|
| `--wait` | Block until the app is running again; it succeeds (exit 0) or fails (exit 8) |
| `--timeout DURATION` | Give up waiting after this long (90s, 10m, 1h); exit code 7 [default: 5m] |

## orbital rollback

`orbital rollback APP [BUILD] [OPTIONS]`

Redeploy an earlier build, without rebuilding, and pin the app to it.

| Option | |
|---|---|
| `--wait` | Block until the build's image is running; it succeeds (exit 0) or fails (exit 8) |
| `--timeout DURATION` | Give up waiting after this long (90s, 10m, 1h); exit code 7 [default: 5m] |

## orbital scans list

`orbital scans list APP [OPTIONS]`

Scan history, newest first.

## orbital scans run

`orbital scans run APP [OPTIONS]`

Request a vulnerability scan of the app's current image.

| Option | |
|---|---|
| `--wait` | Block until the scan finishes |
| `--fail-on <critical\|high\|medium\|low>` | Exit 8 if the scan finds anything at or above this severity (implies --wait) |
| `--timeout DURATION` | Give up waiting after this long (90s, 10m, 1h); exit code 7 [default: 15m] |

## orbital scans show

`orbital scans show APP [SCAN] [OPTIONS]`

List the vulnerabilities found by a scan.

| Option | |
|---|---|
| `--severity <critical\|high\|medium\|low>` | Only findings at or above this severity |

## orbital secrets get

`orbital secrets get APP [OPTIONS]`

Print the secrets TOML to stdout (owners and admins only).

## orbital secrets set

`orbital secrets set APP [OPTIONS]`

Replace the secrets. The app restarts without a rebuild.

| Option | |
|---|---|
| `-f, --file <path>` | Secrets TOML file, or '-' for stdin [required] |
| `--wait` | Block until the app is running with the new secrets; it succeeds (exit 0) or fails (exit 8) |
| `--timeout DURATION` | Give up waiting after this long (90s, 10m, 1h); exit code 7 [default: 5m] |

## orbital skill install

`orbital skill install [OPTIONS]`

Install the orbital-platform skill where agents find it.

| Option | |
|---|---|
| `--user` | Install for every project: ~/.claude/skills/ (default: ./.claude/skills/) |
| `--dir DIR` | Install into DIR/orbital-platform, for an agent that reads skills from elsewhere |

## orbital skill path

`orbital skill path [OPTIONS]`

Print where the packaged skill is, e.g. to link it into an agent's configuration.

## orbital skill show

`orbital skill show [FILE] [OPTIONS]`

Print the skill (SKILL.md), or one of its reference files.

## orbital status

`orbital status APP [OPTIONS]`

Show an app's state, error, URL and current build (alias of `apps get`).

## orbital tokens create

`orbital tokens create NAME [OPTIONS]`

Create a token. Its secret is printed once and can't be retrieved again.

| Option | |
|---|---|
| `--ttl-days <int range>` | Lifetime in days [default: the platform maximum] [x>=1] |

## orbital tokens list

`orbital tokens list [OPTIONS]`

List your tokens (secret values are never shown).

## orbital tokens revoke

`orbital tokens revoke TOKEN_ID [OPTIONS]`

Revoke a token, effective immediately.

| Option | |
|---|---|
| `-y, --yes` | Skip the confirmation (required when non-interactive) |

## orbital version

`orbital version [OPTIONS]`

Print the CLI version and, if reachable, the platform version, and whether they match (same major and minor version).

## orbital wait

`orbital wait APP [OPTIONS]`

Block until the app settles in the given state (exit 8 if it fails).

| Option | |
|---|---|
| `--for <running\|deleted>` | State to wait for [default: running] |
| `--timeout DURATION` | Give up waiting after this long (90s, 10m, 1h); exit code 7 [default: 15m] |

## orbital wake

`orbital wake APP [OPTIONS]`

Wake a hibernating app.

| Option | |
|---|---|
| `--wait` | Block until the app is running; it succeeds (exit 0) or fails (exit 8) |
| `--timeout DURATION` | Give up waiting after this long (90s, 10m, 1h); exit code 7 [default: 5m] |

## orbital whoami

`orbital whoami [OPTIONS]`

Show the current identity, groups and role.
