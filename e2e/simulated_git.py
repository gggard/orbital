"""Simulated git hosts for the local platform (local_platform.py): repository
inspection (`POST /api/v1/repos/inspect`, issue #400) answers for made-up
repositories such as https://github.com/acme/forecast without any network.

`inspect_remote` stands in for orbital.gitutil.inspect_remote: it makes up
the repository's file tree from its URL, and the real detection rules
(orbital.detection) then describe it, so the console sees what a real
repository of that shape would give. The words of the repository's name
(split on - _ .) decide, first match wins:

- host ending in `.invalid`, or `unreachable`: error `host`;
- `timeout`: error `timeout`;
- `missing`: error `not_found`;
- `empty`: reachable, error `empty`;
- `private` or `secret`, or a host with `internal` in it: error `auth`
  (needs a credential), unless the request gives one;
- a branch asked for that starts with `missing`: reachable, error `branch`;
- `site`, `docs`, `static`, `blog`, `landing`: static (index.html);
- `handbook`, `vite`, `react`, `frontend`: static with an npm build
  (package.json);
- `api`, `assistant`, `gradio`, `fastapi`, `flask`, `service`, `server`,
  `bot`: python (app.py, requirements.txt);
- `uv`: python (main.py, pyproject.toml, uv.lock);
- `pipfile`: streamlit with only a Pipfile (a warning: unsupported);
- `nested`, `monorepo`: streamlit in dashboard/Home.py, with its own
  requirements.txt;
- `readme`, `unknown`: nothing detected;
- `dashboard`: streamlit, dashboard.py;
- `streamlit`, `example`: streamlit, streamlit_app.py;
- anything else: streamlit, app.py and requirements.txt.

The default branch is `master` for names with `legacy`, else `main`; a
name with `slow` takes two seconds to answer (the console's progress).
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable, Iterable

from orbital import gitcred, gitutil
from orbital.gitutil import RemoteError, RemoteErrorKind

STREAMLIT_SOURCE = "import pandas as pd\nimport streamlit as st\n\nst.title('{title}')\n"


def _words(repo_url: str) -> tuple[str, set[str]]:
    path = re.split(r"[:/]", repo_url.rstrip("/"))[-1].removesuffix(".git").lower()
    return path, set(re.split(r"[-_.]", path))


def _streamlit(main: str, title: str) -> dict[str, str]:
    return {
        main: STREAMLIT_SOURCE.format(title=title),
        "requirements.txt": "streamlit==1.50.0\npandas==2.3.3\n",
        "pages/1_Details.py": "import streamlit as st\n",
        "README.md": f"# {title}\n",
    }


def tree_for(repo_url: str) -> dict[str, str]:
    """The made-up files (path -> content) of a reachable repository."""
    name, words = _words(repo_url)
    if words & {"site", "docs", "static", "blog", "landing"}:
        return {"index.html": "<!doctype html>\n<h1>Hello</h1>\n", "style.css": "h1 {}\n"}
    if words & {"handbook", "vite", "react", "frontend"}:
        return {
            "package.json": '{"scripts": {"build": "vite build"}}\n',
            "package-lock.json": "{}\n",
            "index.html": '<!doctype html>\n<script type="module" src="/src/main.js"></script>\n',
            "src/main.js": "console.log('hello')\n",
        }
    if words & {"api", "assistant", "gradio", "fastapi", "flask", "service", "server", "bot"}:
        return {
            "app.py": "import gradio as gr\n\ndemo = gr.Interface(lambda x: x, 'text', 'text')\n",
            "requirements.txt": "gradio==5.49.1\n",
            "README.md": f"# {name}\n",
        }
    if "uv" in words:
        return {
            "main.py": "from fastapi import FastAPI\n\napp = FastAPI()\n",
            "pyproject.toml": f"[project]\nname = '{name}'\nversion = '0.1.0'\n",
            "uv.lock": "version = 1\n",
        }
    if "pipfile" in words:
        return {"app.py": STREAMLIT_SOURCE.format(title=name), "Pipfile": "[packages]\n"}
    if words & {"nested", "monorepo"}:
        return {
            "dashboard/Home.py": STREAMLIT_SOURCE.format(title=name),
            "dashboard/requirements.txt": "streamlit==1.50.0\n",
            "README.md": f"# {name}\n",
        }
    if words & {"readme", "unknown"}:
        return {"README.md": f"# {name}\n"}
    if "dashboard" in words:
        return _streamlit("dashboard.py", name)
    if words & {"streamlit", "example"}:
        return _streamlit("streamlit_app.py", name)
    return _streamlit("app.py", name)


def inspect_remote(
    repo_url: str,
    branch: str | None = None,
    *,
    read: Callable[[Iterable[str]], list[str]] = lambda paths: [],
    timeout: float = 20,
    auth: gitcred.GitAuth | None = None,
    trusted_ca: str = "",
) -> gitutil.RemoteTree:
    name, words = _words(repo_url)
    host = (gitcred.repo_location(repo_url) or ("", ""))[1]
    if "slow" in words:
        time.sleep(2)
    if host.endswith(".invalid") or "unreachable" in words:
        raise RemoteError(RemoteErrorKind.HOST, "the git host can't be reached")
    if "timeout" in words:
        raise RemoteError(RemoteErrorKind.TIMEOUT, "the git host didn't answer in time")
    if "missing" in words:
        raise RemoteError(
            RemoteErrorKind.NOT_FOUND,
            "repository not found (or private: a git credential may be needed)",
        )
    default = "master" if "legacy" in words else "main"
    if "empty" in words:
        raise RemoteError(RemoteErrorKind.EMPTY, "the repository is empty (no commit yet)", default)
    private = words & {"private", "secret"} or "internal" in host
    if private and auth is None:
        raise RemoteError(
            RemoteErrorKind.AUTH,
            "the host asks for a credential: the repository is private, or doesn't exist",
        )
    if branch is not None and branch.startswith("missing"):
        raise RemoteError(RemoteErrorKind.BRANCH, f"branch {branch!r} not found", default)
    files = tree_for(repo_url)
    wanted = set(read(files))
    target = branch or default
    return gitutil.RemoteTree(
        default_branch=default,
        branch=target,
        commit=hashlib.sha1(f"{repo_url}#{target}".encode()).hexdigest(),
        paths=frozenset(files),
        contents={p: files[p].encode() for p in wanted if p in files},
    )


def install() -> None:
    """Replace the real git hosts with these, in this process."""
    gitutil.inspect_remote = inspect_remote
