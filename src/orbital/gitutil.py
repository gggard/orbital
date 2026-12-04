import os
import subprocess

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
