import os
import re
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from . import tls
from .gitcred import GitAuth, git_env, redact

# Transports git may use for app repositories (no local paths, file:// or
# ext::). See schemas.py, REPO_URL_RE.
ALLOWED_PROTOCOLS = "https:http:ssh"


class GitError(Exception):
    pass


def resolve_branch_head(
    repo_url: str,
    branch: str,
    timeout: int = 30,
    auth: GitAuth | None = None,
    trusted_ca: str = "",
) -> str:
    """Return the commit sha of the branch head using git ls-remote. `auth`:
    the credential of a private repository (orbital.gitcred), passed to git
    through files, never on its command line. `trusted_ca`: the extra CA
    certificates (Settings.trusted_ca), added to git's trust (orbital.tls)."""
    secrets = auth.secrets if auth else []
    with git_env(auth) as credential_env:
        env = {
            **os.environ,
            "GIT_ALLOW_PROTOCOL": ALLOWED_PROTOCOLS,
            "GIT_TERMINAL_PROMPT": "0",
            **tls.git_env(trusted_ca),
            **credential_env,
        }
        if auth is not None:
            env.pop("SSH_ASKPASS", None)
        try:
            out = subprocess.run(
                # `--`: the URL is always the repository, never an option
                ["git", "ls-remote", "--", repo_url, f"refs/heads/{branch}"],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=True,
                env=env,
            ).stdout
        except subprocess.CalledProcessError as e:
            raise GitError(redact(f"git ls-remote failed: {e.stderr.strip()}", secrets)) from e
        except subprocess.TimeoutExpired as e:
            raise GitError(redact(f"git ls-remote timed out for {repo_url}", secrets)) from e
    for line in out.splitlines():
        sha, _, ref = line.partition("\t")
        if ref.strip() == f"refs/heads/{branch}":
            return sha.strip()
    raise GitError(redact(f"branch {branch!r} not found in {repo_url}", secrets))


# -- reading a remote repository without a checkout (POST /repos/inspect) -------------
#
# `inspect_remote` answers "what is in this repository?" for the console's New
# app dialog (api/repos.py) with as little as git allows: `ls-remote --symref`
# for the default branch, then a depth-1, blob-less fetch of that branch into
# a private, temporary bare repository (commits and trees only: the file
# list), then the contents of the few files the caller asks for (a fetch of
# those blobs by id, as a partial clone does). Nothing is checked out and
# nothing is kept. The same rules as the poller apply: remote transports
# only, `--` before the URL, the credential through files (gitcred.git_env),
# the admin's CAs (tls.git_env), and every message through gitcred.redact.
# On top of that, git runs with no global or system configuration and no
# credential helper, so a request can never borrow the control plane's own
# git credentials.

# how much of a file `inspect_remote` reads (detection looks at imports)
MAX_READ_BYTES = 64 * 1024
# at most this many files are read, and at most this many paths listed
MAX_READ_FILES = 40
MAX_TREE_ENTRIES = 50_000
# where the fetched branch is kept, in the temporary repository
_REF = "refs/orbital/inspect"


class RemoteErrorKind(StrEnum):
    """Why git couldn't read a repository, as far as its output tells."""

    AUTH = "auth"  # the host asked for a credential, or refused the one given
    NOT_FOUND = "not_found"  # no repository there (hosts may say so for private ones)
    HOST = "host"  # the host can't be reached: name, connection, proxy
    TLS = "tls"  # its certificate isn't trusted
    HOST_KEY = "host_key"  # SSH: its host key isn't in the credential's known_hosts
    TIMEOUT = "timeout"
    BRANCH = "branch"  # the branch asked for doesn't exist
    EMPTY = "empty"  # a repository without any commit
    OTHER = "other"


_MESSAGES = {
    RemoteErrorKind.AUTH: "the host asks for a credential: the repository is private, "
    "or doesn't exist",
    RemoteErrorKind.NOT_FOUND: "repository not found (or private: a git credential may be needed)",
    RemoteErrorKind.HOST: "the git host can't be reached",
    RemoteErrorKind.TLS: "the git host's TLS certificate isn't trusted (an admin can add "
    "its CA: trusted CA certificates)",
    RemoteErrorKind.HOST_KEY: "the git host's SSH key isn't in the credential's known_hosts",
    RemoteErrorKind.TIMEOUT: "the git host didn't answer in time",
}

# what git (and curl, ssh) print, lowercase, for each kind; first match wins
_CLASSIFY: list[tuple[RemoteErrorKind, tuple[str, ...]]] = [
    (RemoteErrorKind.HOST_KEY, ("host key verification failed",)),
    (
        RemoteErrorKind.TLS,
        ("ssl certificate problem", "server certificate verification failed", "certificate"),
    ),
    (
        RemoteErrorKind.AUTH,
        (
            "could not read username",
            "could not read password",
            "terminal prompts disabled",
            "authentication failed",
            "access denied",
            "permission denied (publickey",
            "no git credential for",  # gitcred.GIT_ASKPASS_SH: another host asked
            "requested url returned error: 401",
            "requested url returned error: 403",
            "invalid username or password",
        ),
    ),
    (
        RemoteErrorKind.NOT_FOUND,
        (
            "repository not found",
            "not found",
            "does not appear to be a git repository",
            "is this a git repository",
            "requested url returned error: 404",
        ),
    ),
    (
        RemoteErrorKind.HOST,
        (
            "could not resolve",
            "failed to connect",
            "couldn't connect",
            "connection refused",
            "connection timed out",
            "no route to host",
            "network is unreachable",
            "unable to access",
            "proxy",
            "connection reset",
            "empty reply",
            "connection closed",
        ),
    ),
]


class RemoteError(GitError):
    """git couldn't read the repository. `kind` says why; the message is
    meant for the user and holds no secret (redacted)."""

    def __init__(
        self, kind: RemoteErrorKind, message: str, default_branch: str | None = None
    ) -> None:
        super().__init__(message)
        self.kind = kind
        # what's known of the repository when it was reached (BRANCH, EMPTY)
        self.default_branch = default_branch


def classify(stderr: str) -> RemoteErrorKind:
    text = stderr.lower()
    for kind, needles in _CLASSIFY:
        if any(n in text for n in needles):
            return kind
    return RemoteErrorKind.OTHER


def _remote_error(stderr: str, secrets: list[str]) -> RemoteError:
    kind = classify(stderr)
    if kind in _MESSAGES:
        return RemoteError(kind, _MESSAGES[kind])
    # anything else: git's own last word on it, redacted and short
    lines = [ln.strip() for ln in stderr.strip().splitlines() if ln.strip()]
    detail = redact(lines[-1] if lines else "git failed", secrets)
    return RemoteError(kind, f"git could not read the repository: {detail[:300]}")


@dataclass(frozen=True)
class RemoteTree:
    """What `inspect_remote` found: the repository's default branch (its
    HEAD, None if the host doesn't say), the branch read and its head
    commit, the paths of the files in it (symbolic links included, submodules
    not: a build's clone doesn't have them), and the start of the files read."""

    default_branch: str | None
    branch: str
    commit: str
    paths: frozenset[str]
    contents: dict[str, bytes] = field(default_factory=dict)
    truncated: bool = False  # more than MAX_TREE_ENTRIES paths: only those


class _Deadline:
    def __init__(self, seconds: float) -> None:
        self.end = time.monotonic() + seconds

    def left(self) -> float:
        left = self.end - time.monotonic()
        if left <= 0:
            raise RemoteError(RemoteErrorKind.TIMEOUT, _MESSAGES[RemoteErrorKind.TIMEOUT])
        return left


def _isolated_env(credential_env: dict[str, str], trusted_ca: str) -> dict[str, str]:
    """git's environment for `inspect_remote`: this process's, without any
    git configuration or credential source it may hold (a global or system
    gitconfig, askpass helpers, `-c` values), plus the transport allow-list,
    the trusted CAs and the request's own credential, if any."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("GIT_", "SSH_ASKPASS", "ORBITAL_GIT_")) and k != "SSH_AUTH_SOCK"
    }
    return {
        **env,
        "GIT_ALLOW_PROTOCOL": ALLOWED_PROTOCOLS,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_NO_LAZY_FETCH": "1",  # (git >= 2.44) only the blobs asked for
        "GCM_INTERACTIVE": "never",
        # no credential helper (an empty value resets git's list)
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "credential.helper",
        "GIT_CONFIG_VALUE_0": "",
        **tls.git_env(trusted_ca),
        **credential_env,
    }


def _run(
    args: list[str], env: dict[str, str], deadline: _Deadline, stdin: bytes = b""
) -> subprocess.CompletedProcess[bytes]:
    """Run git until the deadline; then kill it with its helpers
    (git-remote-https, ssh), which would otherwise keep its pipes open.

    CodeQL flags this as an "uncontrolled command line": the repository URL
    and branch come from the request, by design (the New app dialog inspects
    the repository a creator names). They can't change what runs: an argv
    list, no shell; the URL after `--`, so never an option; both checked by
    the API (`schemas._repo_url`, `schemas._branch`) before they get here;
    and GIT_ALLOW_PROTOCOL allows https, http and ssh only (no `ext::`, no
    `file://`). docs/ADMIN.md, "Rate limiting", records the dismissal."""
    # NOSONAR below: the argument injection Sonar sees is ruled out above
    # (argv list, URL after `--`, values validated, transports allow-listed)
    proc = subprocess.Popen(  # NOSONAR
        args,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        start_new_session=True,  # its own process group, killed as one
    )
    try:
        out, err = proc.communicate(stdin, timeout=deadline.left())
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        raise RemoteError(RemoteErrorKind.TIMEOUT, _MESSAGES[RemoteErrorKind.TIMEOUT]) from None
    return subprocess.CompletedProcess(args, proc.returncode, out, err)


def _default_branch(ls_remote: str) -> str | None:
    """HEAD's branch, if it's one an app accepts (the host says what it
    likes: the name goes into a refspec, and back to the user)."""
    from .schemas import _branch

    for line in ls_remote.splitlines():
        target, _, ref = line.partition("\t")
        if ref == "HEAD" and target.startswith("ref: refs/heads/"):
            try:
                return _branch(target.removeprefix("ref: refs/heads/"))
            except ValueError:
                return None
    return None


def _head(ls_remote: str, ref_name: str) -> str | None:
    for line in ls_remote.splitlines():
        sha, _, ref = line.partition("\t")
        if ref == ref_name and re.fullmatch(r"[0-9a-f]{40,64}", sha):
            return sha
    return None


def _tree(out: bytes) -> tuple[dict[str, str], bool]:
    """`git ls-tree -r -z` output -> {path: blob id} (files and symbolic
    links; submodules aren't in a build's clone), and whether it was cut."""
    blobs: dict[str, str] = {}
    for entry in out.split(b"\0"):
        if not entry:
            continue
        meta, _, raw_path = entry.partition(b"\t")
        parts = meta.split()
        if len(parts) != 3 or parts[1] != b"blob":
            continue
        if len(blobs) >= MAX_TREE_ENTRIES:
            return blobs, True
        blobs[raw_path.decode(errors="surrogateescape")] = parts[2].decode()
    return blobs, False


def _batch_contents(out: bytes) -> dict[str, bytes]:
    """`git cat-file --batch` output -> {blob id: the start of its content}."""
    found: dict[str, bytes] = {}
    pos = 0
    while pos < len(out):
        end = out.index(b"\n", pos)
        header = out[pos:end].split()
        pos = end + 1
        if len(header) != 3:  # "<id> missing"
            continue
        size = int(header[2])
        found[header[0].decode()] = out[pos : pos + min(size, MAX_READ_BYTES)]
        pos += size + 1
    return found


def _target(ls_remote: str, branch: str | None) -> tuple[str | None, str, str]:
    """The default branch, the branch to read and its head commit, from
    `ls-remote --symref`'s output. Raises RemoteError."""
    default_branch = _default_branch(ls_remote)
    target = branch or default_branch
    if target is None:
        if not ls_remote.strip():
            raise RemoteError(RemoteErrorKind.EMPTY, "the repository is empty (no commit yet)")
        raise RemoteError(RemoteErrorKind.OTHER, "the host doesn't say which branch is the default")
    commit = _head(ls_remote, f"refs/heads/{branch}" if branch else "HEAD")
    if commit is None:
        if branch is None:
            raise RemoteError(
                RemoteErrorKind.EMPTY, "the repository is empty (no commit yet)", default_branch
            )
        raise RemoteError(RemoteErrorKind.BRANCH, f"branch {branch!r} not found", default_branch)
    return default_branch, target, commit


def _read_blobs(
    git: list[str],
    repo_url: str,
    blobs: dict[str, str],
    wanted: list[str],
    env: dict[str, str],
    deadline: _Deadline,
) -> dict[str, bytes]:
    """The start of the `wanted` files: their blobs by id, as a partial clone
    fetches them lazily; a host that won't send them leaves them unread (not
    an error)."""
    if not wanted:
        return {}
    ids = "".join(f"{blobs[p]}\n" for p in wanted).encode()
    _run(
        [*git, "-c", "fetch.negotiationAlgorithm=noop", "fetch", "-q", "--no-tags",
         "--no-write-fetch-head", "--recurse-submodules=no", "--filter=blob:none",
         "--stdin", "--", repo_url],
        env,
        deadline,
        stdin=ids,
    )  # fmt: skip
    batch = _run([*git, "cat-file", "--batch"], env, deadline, stdin=ids)
    by_id = _batch_contents(batch.stdout) if batch.returncode == 0 else {}
    return {p: by_id[blobs[p]] for p in wanted if blobs[p] in by_id}


def inspect_remote(
    repo_url: str,
    branch: str | None = None,
    *,
    read: Callable[[Iterable[str]], list[str]] = lambda paths: [],
    timeout: float = 20,
    auth: GitAuth | None = None,
    trusted_ca: str = "",
) -> RemoteTree:
    """The files of `branch` (the default branch if None) of a remote
    repository, without a checkout; `read(paths)` picks the files whose
    content is wanted too (at most MAX_READ_FILES, each up to MAX_READ_BYTES).
    The whole inspection takes at most `timeout` seconds. Raises RemoteError.
    The caller has checked `auth` fits the repository (gitcred.check_repo)."""
    secrets = auth.secrets if auth else []
    deadline = _Deadline(timeout)

    def fail(result: subprocess.CompletedProcess[bytes]) -> RemoteError:
        return _remote_error(result.stderr.decode(errors="replace"), secrets)

    with (
        git_env(auth) as credential_env,
        tempfile.TemporaryDirectory(prefix="orbital-inspect-") as tmp,
    ):
        env = _isolated_env(credential_env, trusted_ca)
        patterns = ["HEAD"] + ([f"refs/heads/{branch}"] if branch else [])
        # `--`: the URL is always the repository, never an option
        listed = _run(["git", "ls-remote", "--symref", "--", repo_url, *patterns], env, deadline)
        if listed.returncode != 0:
            raise fail(listed)
        refs = listed.stdout.decode(errors="replace")
        default_branch, target, commit = _target(refs, branch)

        git = ["git", "-C", tmp]
        init = _run([*git, "init", "-q", "--bare"], env, deadline)
        if init.returncode != 0:  # pragma: no cover - a local failure (disk full...)
            raise fail(init)
        fetched = _run(
            [*git, "fetch", "-q", "--depth=1", "--filter=blob:none", "--no-tags",
             "--recurse-submodules=no", "--", repo_url, f"+refs/heads/{target}:{_REF}"],
            env,
            deadline,
        )  # fmt: skip
        if fetched.returncode != 0:
            raise fail(fetched)
        head = _run([*git, "rev-parse", "--verify", f"{_REF}^{{commit}}"], env, deadline)
        commit = head.stdout.decode().strip() or commit  # (it may have moved since)
        listing = _run([*git, "ls-tree", "-r", "-z", "--full-tree", _REF], env, deadline)
        if listing.returncode != 0:
            raise fail(listing)
        blobs, truncated = _tree(listing.stdout)

        wanted = [p for p in read(blobs) if p in blobs][:MAX_READ_FILES]
        contents = _read_blobs(git, repo_url, blobs, wanted, env, deadline)
        return RemoteTree(
            default_branch=default_branch,
            branch=target,
            commit=commit,
            paths=frozenset(blobs),
            contents=contents,
            truncated=truncated,
        )
