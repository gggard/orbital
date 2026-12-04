"""Git credentials for private repositories (issue #356).

A credential is an HTTPS token or an SSH deploy key (models.GitCredential,
encrypted at rest with crypto.py). It reaches git two ways, never through
the repository URL or a command line, where it would show up in process
listings, logs and `App.repo_url`:

- the poller and the API's access test (gitutil.resolve_branch_head): files
  in a private temporary directory, read by GIT_ASKPASS_SH (HTTPS) or named
  by GIT_SSH_COMMAND (SSH), deleted when git exits (`git_env`);
- a build: a build-scoped Kubernetes Secret mounted only into the clone step
  (k8s/builder.py), read by k8s/scripts.py's FETCH_SH the same way.

A credential is only ever sent to its own host: an app can use it only if
its repository is on that host (`check_repo`), and GIT_ASKPASS_SH answers no
other host's prompt (a redirect elsewhere gets nothing). SSH host keys are
always checked against the credential's known_hosts.

Error messages and build logs pass through `redact` before they're stored or
shown.
"""

from __future__ import annotations

import base64
import os
import re
import shlex
import tempfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .models import GitCredentialKind

# GitHub's name for a token user ("x-access-token"); GitLab wants "oauth2",
# Bitbucket "x-token-auth" (docs/USER.md)
DEFAULT_USERNAME = "x-access-token"
REDACTED = "[redacted]"
# shorter fragments of a secret aren't redacted on their own: they'd match
# ordinary text (and real tokens are much longer, see MIN_TOKEN_LENGTH)
MIN_TOKEN_LENGTH = 8
MAX_TOKEN_LENGTH = 4096
MAX_PRIVATE_KEY_LENGTH = 16384
MAX_KNOWN_HOSTS_LENGTH = 16384

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
# used with fullmatch: "^...$" with match also accepts a trailing "\n" (issue #377)
_HOSTNAME = re.compile(rf"(?=.{{1,253}}\Z){_LABEL}(?:\.{_LABEL})*")
_USERNAME = re.compile(r"[A-Za-z0-9._@+-]{1,100}")
# printable ASCII without spaces: what tokens are made of (a newline would
# end the askpass answer early, a space is never part of one)
_TOKEN = re.compile(r"[\x21-\x7e]+")
# scheme://user:password@ in any text, e.g. a URL echoed by git
_URL_PASSWORD = re.compile(r"\b([a-z][a-z0-9+.-]*://[^/\s:@]*:)[^/\s@]+@", re.IGNORECASE)
_SCHEME_URL = re.compile(r"^([a-z][a-z0-9+.-]*)://(?:[^@/]*@)?([^/:]+)", re.IGNORECASE)
_SCP_URL = re.compile(r"^[^@/:]+@([^/:]+):", re.IGNORECASE)
_KNOWN_HOSTS_MARKERS = ("@cert-authority", "@revoked")


class CredentialError(ValueError):
    """A credential that can't be used as given (shown to the user)."""


# -- the repositories a credential may reach ------------------------------------------


def repo_location(repo_url: str) -> tuple[str, str] | None:
    """(transport, host) of a repository URL: ("https", "github.com") for
    https://github.com/org/repo, ("ssh", "github.com") for git@github.com:org/repo
    or ssh://git@github.com/org/repo. Host lowercase, without port; None for
    anything else (schemas.REPO_URL_RE only lets these through)."""
    m = _SCHEME_URL.match(repo_url)
    if m:
        return m.group(1).lower(), m.group(2).lower()
    m = _SCP_URL.match(repo_url)
    if m:
        return "ssh", m.group(1).lower()
    return None


def check_repo(kind: GitCredentialKind, host: str, repo_url: str) -> None:
    """Refuse a repository the credential mustn't be sent to: another host,
    or a transport that doesn't fit (a token over plain HTTP would cross the
    network in clear text)."""
    location = repo_location(repo_url)
    if kind is GitCredentialKind.https_token:
        if location is None or location[0] != "https":
            raise CredentialError("an HTTPS token needs an https:// repository URL")
    elif location is None or location[0] != "ssh":
        raise CredentialError(
            "an SSH deploy key needs an SSH repository URL (git@host:path or ssh://host/path)"
        )
    if location[1] != host:
        raise CredentialError(
            f"the credential is for {host}, but the repository is on {location[1]}: "
            "a credential is only sent to its own host"
        )


# -- validation (schemas.GitCredentialCreate) ------------------------------------------


def normalize_host(value: str) -> str:
    host = value.strip().lower()
    if not _HOSTNAME.fullmatch(host):
        raise CredentialError(
            "host must be the git host's name, e.g. github.com (no scheme, port or path)"
        )
    return host


def check_username(value: str) -> str:
    if not _USERNAME.fullmatch(value):
        raise CredentialError(
            "username may only contain letters, digits and . _ @ + - (at most 100)"
        )
    return value


def check_token(value: str) -> str:
    token = value.strip()
    if not MIN_TOKEN_LENGTH <= len(token) <= MAX_TOKEN_LENGTH:
        raise CredentialError(
            f"token must be {MIN_TOKEN_LENGTH} to {MAX_TOKEN_LENGTH} characters long"
        )
    if not _TOKEN.fullmatch(token):
        raise CredentialError("token must not contain spaces, line breaks or non-ASCII characters")
    return token


_NOT_A_PRIVATE_KEY = (
    "private_key must be an SSH private key (OpenSSH or PEM format, "
    "-----BEGIN ... PRIVATE KEY-----)"
)


def normalize_private_key(value: str) -> str:
    """An unencrypted private key, OpenSSH or PEM format, with Unix line
    endings and a final newline (ssh rejects a key without one)."""
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives import serialization

    key = value.replace("\r\n", "\n").strip() + "\n"
    if len(key) > MAX_PRIVATE_KEY_LENGTH:
        raise CredentialError(f"private key is longer than {MAX_PRIVATE_KEY_LENGTH} characters")
    load: Callable[..., object]
    if key.startswith("-----BEGIN OPENSSH PRIVATE KEY-----"):
        load = serialization.load_ssh_private_key
    elif key.startswith("-----BEGIN "):
        load = serialization.load_pem_private_key
    else:
        raise CredentialError(_NOT_A_PRIVATE_KEY)
    try:
        load(key.encode(), password=None)
    except TypeError as e:  # cryptography: encrypted, but no password given
        raise CredentialError(
            "the private key is protected by a passphrase: deploy keys must be unencrypted "
            "(ssh-keygen -p -N '' -f KEY removes it)"
        ) from e
    except UnsupportedAlgorithm as e:
        raise CredentialError(f"unsupported private key: {e}") from e
    except ValueError as e:  # (binascii.Error, bad base64, is one too)
        raise CredentialError(_NOT_A_PRIVATE_KEY) from e
    return key


def normalize_known_hosts(value: str) -> str:
    """known_hosts lines (`ssh-keyscan HOST`): hosts, key type, base64 key.
    Only those lines are kept (no comments or blank lines)."""
    if len(value) > MAX_KNOWN_HOSTS_LENGTH:
        raise CredentialError(f"known_hosts is longer than {MAX_KNOWN_HOSTS_LENGTH} characters")
    keys = []
    for line in value.splitlines():
        fields = line.split()
        if not fields or fields[0].startswith("#"):
            continue
        if fields[0] in _KNOWN_HOSTS_MARKERS:
            fields = fields[1:]
        if len(fields) < 3 or not _is_base64(fields[2]):
            raise CredentialError(
                f"known_hosts line is not 'HOSTS KEYTYPE KEY': {line[:80]!r} "
                "(get the lines with: ssh-keyscan HOST)"
            )
        keys.append(line.strip())
    if not keys:
        raise CredentialError("known_hosts has no host key (get it with: ssh-keyscan HOST)")
    return "\n".join(keys) + "\n"


def _is_base64(value: str) -> bool:
    try:
        return bool(base64.b64decode(value, validate=True))
    except ValueError:  # (binascii.Error is one)
        return False


# -- using a credential --------------------------------------------------------------


@dataclass(frozen=True)
class GitAuth:
    """A credential, decrypted, for git operations. Its repr never shows the
    secret (it may end up in a log line or a traceback)."""

    kind: GitCredentialKind
    host: str
    secret: str = field(repr=False)
    username: str = DEFAULT_USERNAME
    known_hosts: str = field(default="", repr=False)

    @property
    def secrets(self) -> list[str]:
        return [self.secret]


def auth_for(credential, settings) -> GitAuth:
    """The decrypted credential (a models.GitCredential)."""
    from cryptography.fernet import InvalidToken

    from . import crypto

    try:
        secret = crypto.decrypt(credential.secret, settings)
    except InvalidToken as e:
        raise CredentialError(
            f"git credential {credential.name!r} can't be decrypted with the platform's "
            "encryption key (rotated?): create it again"
        ) from e
    return GitAuth(
        kind=credential.kind,
        host=credential.host,
        secret=secret,
        username=credential.username or DEFAULT_USERNAME,
        known_hosts=credential.known_hosts or "",
    )


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    """`text` without the given secrets - a whole secret, and each line of a
    multi-line one such as a private key - and without passwords in URLs."""
    fragments: set[str] = set()
    for secret in secrets:
        fragments.add(secret.strip())
        fragments.update(line.strip() for line in secret.splitlines())
    for fragment in sorted(fragments, key=len, reverse=True):
        if len(fragment) >= MIN_TOKEN_LENGTH:
            text = text.replace(fragment, REDACTED)
    return _URL_PASSWORD.sub(rf"\1{REDACTED}@", text)


def redact_credential(credential, text: str, settings) -> str:
    """`text` (an error, a build log) without the secret of `credential` (a
    models.GitCredential, or None for a public repository)."""
    secrets: list[str] = []
    if credential is not None:
        try:
            secrets = auth_for(credential, settings).secrets
        except CredentialError:
            secrets = []  # undecryptable: then nothing used it either
    return redact(text, secrets)


# GIT_ASKPASS for HTTPS tokens: git runs it with its prompt ("Username for
# 'https://host': ", "Password for 'https://user@host': ") and reads the
# answer from stdout. It answers from the credential files in
# $ORBITAL_GIT_CREDENTIAL_DIR, and only for $ORBITAL_GIT_HOST. Shared by the
# control plane (git_env) and build pods (FETCH_SH, via the build ConfigMap).
GIT_ASKPASS_SH = r"""#!/bin/sh
url=${1#*\'}
url=${url%%\'*}
host=${url#*://}
host=${host%%/*}
host=${host##*@}
host=$(printf '%s' "${host%%:*}" | tr 'A-Z' 'a-z')
if [ -z "${ORBITAL_GIT_HOST:-}" ] || [ "$host" != "$ORBITAL_GIT_HOST" ]; then
  echo "orbital: no git credential for '$host'" >&2
  exit 1
fi
case "$1" in
  Username*) cat "$ORBITAL_GIT_CREDENTIAL_DIR/username" ;;
  Password*) cat "$ORBITAL_GIT_CREDENTIAL_DIR/password" ;;
  *) exit 1 ;;
esac
"""

# Environment for every git run with a credential: no credential helper may
# store it (an empty credential.helper resets the list), and ssh never asks.
_NO_CREDENTIAL_HELPER = {
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "credential.helper",
    "GIT_CONFIG_VALUE_0": "",
}


def ssh_command(key_path: str, known_hosts_path: str) -> str:
    """GIT_SSH_COMMAND for a deploy key: only this key, only hosts in this
    known_hosts file (never trust a new host key), never prompt, no user or
    system ssh configuration."""
    return " ".join(
        [
            "ssh -F /dev/null",
            f"-i {shlex.quote(key_path)}",
            "-o IdentitiesOnly=yes -o IdentityAgent=none",
            f"-o UserKnownHostsFile={shlex.quote(known_hosts_path)}",
            "-o GlobalKnownHostsFile=/dev/null -o StrictHostKeyChecking=yes",
            "-o BatchMode=yes -o ConnectTimeout=20",
        ]
    )


def _write_private(path: Path, content: str, mode: int = 0o600) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "w") as f:
        f.write(content)


@contextmanager
def git_env(auth: GitAuth | None) -> Iterator[dict[str, str]]:
    """Environment variables that give a git subprocess `auth`, valid inside
    the block: the files they point to (in a private temporary directory)
    are deleted when it ends. Nothing for a public repository."""
    if auth is None:
        yield {}
        return
    with tempfile.TemporaryDirectory(prefix="orbital-git-") as tmp:  # mode 0700
        d = Path(tmp)
        if auth.kind is GitCredentialKind.https_token:
            _write_private(d / "username", auth.username)
            _write_private(d / "password", auth.secret)
            _write_private(d / "askpass", GIT_ASKPASS_SH, 0o700)
            yield {
                **_NO_CREDENTIAL_HELPER,
                "GIT_ASKPASS": str(d / "askpass"),
                "ORBITAL_GIT_CREDENTIAL_DIR": tmp,
                "ORBITAL_GIT_HOST": auth.host,
            }
        else:
            _write_private(d / "key", auth.secret)
            _write_private(d / "known_hosts", auth.known_hosts)
            yield {
                **_NO_CREDENTIAL_HELPER,
                "GIT_SSH_COMMAND": ssh_command(str(d / "key"), str(d / "known_hosts")),
            }
