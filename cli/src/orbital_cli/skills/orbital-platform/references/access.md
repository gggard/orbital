# Access: tokens, private repositories, secrets, groups

## The agent's token

The CLI authenticates with a personal API token (`orbpat_...`), from
`ORBITAL_TOKEN` or a profile saved by `orbital login`. A token has every
right of the person who created it. Suggest to the person:

- a **dedicated token** for the agent, with an expiry:
  `orbital tokens create agent --ttl-days 7` (they run it; the secret is
  printed once);
- created from an account with the `creator` role that owns only the apps
  involved, or a `viewer` account for an agent that only diagnoses;
- passed through the environment (`ORBITAL_TOKEN`), never on a command line.

Never print the token, write it to a file in the repository, or ask the
person to paste it into the conversation if the environment can be set
another way. `orbital tokens list` shows tokens without their secrets.

## Private repositories

A private repository needs a git credential: an HTTPS token (read-only) or
an SSH deploy key. The person creates it; its secret comes from an
environment variable or a file, never an argument, and can't be read back.

```bash
# the person, with the token in their environment
ORBITAL_GIT_TOKEN=... orbital credentials create sales-gh --host github.com
orbital apps update sales --git-credential sales-gh
```

- `orbital credentials list` shows the credentials you can use: name,
  host, scope, the apps using them. Use one whose host is the repository's.
- Attaching a credential tests it (`git ls-remote`): a wrong one fails at
  once with exit 6.
- HTTPS tokens only work with `https://` repository URLs, SSH keys with
  `git@host:org/repo`.
- In `orbital.toml`: `git_credential = "sales-gh"` (the name only).
- Changing the credential doesn't rebuild: `orbital deploy APP` builds with
  it.

## Secrets

An app's secrets are one TOML document: `st.secrets` in a Streamlit app,
the file named by `ORBITAL_SECRETS_FILE` in a python app. Static sites have
none.

- Set them from a file: `orbital secrets set APP -f secrets.toml --wait`
  (`-f -` reads stdin). The TOML is validated first; the app restarts with
  them, without a rebuild. This replaces all the secrets.
- `orbital secrets get APP` prints them: run it only when the person asks to
  see them. To change one secret, ask the person to edit their copy and set
  the file.
- Never commit a secrets file, put a value in `orbital.toml`, or pass a
  value on a command line. Make sure the file is in `.gitignore`.

## Who can see and manage an app

- `public = true` (`--public`): anyone with the URL. `public = false`: only
  signed-in members of `allowed_groups` (and the owners). The platform may
  restrict who can make apps public (exit 3 if you can't).
- `owner_groups`: who can manage the app. A creator in those groups can
  change, deploy and delete it; a viewer in them can only look.
- `orbital whoami` shows your groups and role. An app you can't see answers
  404 (exit 4), not 403.

Changing visibility or ownership changes who can reach the app or its
data: only when the person asks.
