"""What a repository holds, as a build would see it: its app type, main file
candidates and the dependency file the build would use (issue #400,
`POST /api/v1/repos/inspect`, for the console's New app dialog).

The build itself decides in its `detect` step (k8s/scripts.py, DETECT_SH),
given the app's type and main file. `python_dependencies` restates that
script's rules - which dependency file, which packages.txt, which
unsupported environment files - over a list of paths, so the inspection
reports what the build will do. tests/test_detection.py runs DETECT_SH on
generated repositories and checks the two agree: change them together.

Guessing the type is the inspection's own job (a build is told it):

- streamlit: a Python file near the top of the repository imports streamlit
  (or, if no file could be read, the dependency file lists it);
- static: an index.html or a package.json at the root, and no Python
  dependency file there;
- python: Python files or a Python dependency file at the root;
- static again for an index.html one directory down (docs/, public/...);
- otherwise unknown.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field

from . import schemas

# -- the build's rules (DETECT_SH) ---------------------------------------------------

# in the order DETECT_SH looks for them, in the main file's directory, then
# at the root
UNSUPPORTED_ENV_FILES = ("Pipfile", "environment.yml", "environment.yaml")
PACKAGES_FILE = "packages.txt"
UV_LOCK = "uv.lock"
PYPROJECT = "pyproject.toml"
REQUIREMENTS = "requirements.txt"
INDEX_HTML = "index.html"


def _join(directory: str, name: str) -> str:
    return name if directory in ("", ".") else f"{directory}/{name}"


def main_dir(main_file: str | None) -> str:
    """The directory DETECT_SH searches first: the main file's (`dirname`),
    the root for a python app (no main file)."""
    if not main_file:
        return "."
    return posixpath.dirname(main_file) or "."


@dataclass(frozen=True)
class Dependencies:
    """What DETECT_SH makes of a repository's Python files."""

    # "uvlock", "requirements", "pyproject" or None (base image packages only)
    kind: str | None
    # the file the build installs from (uv.lock for "uvlock"), None without
    file: str | None
    # packages.txt, if there is one (the first found)
    packages_file: str | None
    # Pipfile / conda files found: the build fails on them without a
    # dependency file, and ignores them with one
    unsupported: tuple[str, ...] = ()

    @property
    def build_fails(self) -> bool:
        return self.kind is None and bool(self.unsupported)


def python_dependencies(paths: Collection[str], directory: str = ".") -> Dependencies:
    """DETECT_SH's choices for a streamlit or python app whose main file is
    in `directory` ("." for a python app): `paths` are the repository's
    files. Search order (SPEC 4.3): `directory` first, then the root;
    uv.lock (with pyproject.toml) > requirements.txt > pyproject.toml."""
    dirs = (directory, ".")
    kind = file = None
    for d in dirs:
        if (lock := _join(d, UV_LOCK)) in paths and _join(d, PYPROJECT) in paths:
            kind, file = "uvlock", lock
        elif (req := _join(d, REQUIREMENTS)) in paths:
            kind, file = "requirements", req
        elif (pyproject := _join(d, PYPROJECT)) in paths:
            kind, file = "pyproject", pyproject
        if kind:
            break
    packages = next((p for d in dirs if (p := _join(d, PACKAGES_FILE)) in paths), None)
    unsupported = tuple(
        dict.fromkeys(
            p for name in UNSUPPORTED_ENV_FILES for d in dirs if (p := _join(d, name)) in paths
        )
    )
    return Dependencies(kind, file, packages, unsupported)


# -- the type, and the main file --------------------------------------------------------

# `import streamlit`, `import streamlit as st`, `import os, streamlit`,
# `from streamlit import ...`, `from streamlit.x import ...`
_STREAMLIT_IMPORT = re.compile(
    rb"^[ \t]*(?:import[ \t][^\n#]*\bstreamlit\b|from[ \t]+streamlit(?:\.[\w.]+)?[ \t]+import\b)",
    re.MULTILINE,
)
_MENTIONS_STREAMLIT = re.compile(rb"(?im)^[ \t\"']*streamlit\b")

# the usual names of an entry point, best first
PREFERRED_MAIN_FILES = (
    "streamlit_app.py", "app.py", "main.py", "home.py", "dashboard.py",
    "server.py", "run.py", "wsgi.py", "asgi.py",
)  # fmt: skip
# directories whose Python files are never an app's entry point
_SKIPPED_DIRS = {
    "tests", "test", "docs", "doc", "venv", "env", "node_modules", "site-packages",
    "pages",  # Streamlit's multipage scripts: run by the main file, never on their own
    "build", "dist", "migrations",
}  # fmt: skip
_SKIPPED_FILES = {"setup.py", "conftest.py", "__init__.py", "noxfile.py", "fabfile.py"}
PYTHON_PROJECT_FILES = (REQUIREMENTS, PYPROJECT, UV_LOCK, "setup.py")
# files worth naming in the dialog ("found app.py and requirements.txt")
NOTABLE_FILES = (
    REQUIREMENTS, PYPROJECT, UV_LOCK, PACKAGES_FILE, *UNSUPPORTED_ENV_FILES,
    "package.json", INDEX_HTML, "Dockerfile",
)  # fmt: skip
MAX_CANDIDATES = 10
# at most this many Python files are read for their imports
MAX_PYTHON_FILES_READ = 30


def _entry_point(path: str) -> bool:
    """A Python file at the root or one directory down that could be run."""
    parts = path.split("/")
    if not path.endswith(".py") or len(parts) > 2:
        return False
    if len(parts) == 2 and (parts[0] in _SKIPPED_DIRS or parts[0].startswith((".", "_"))):
        return False
    name = parts[-1]
    if name in _SKIPPED_FILES or name.startswith(("test_", ".")):
        return False
    try:  # one an app accepts as its main_file (a repository's names are anything)
        schemas._file_path(path, "main_file")
    except ValueError:
        return False
    return True


def _rank(path: str) -> tuple[int, int, str]:
    name = path.rsplit("/", 1)[-1].lower()
    preferred = PREFERRED_MAIN_FILES.index(name) if name in PREFERRED_MAIN_FILES else 99
    return (path.count("/"), preferred, path.lower())


def ranked_entry_points(paths: Iterable[str]) -> list[str]:
    return sorted((p for p in paths if _entry_point(p)), key=_rank)


def files_to_read(paths: Iterable[str]) -> list[str]:
    """The files whose start `detect` needs: the likeliest entry points (for
    their imports) and the root's dependency files."""
    paths = list(paths)
    deps = [p for p in (REQUIREMENTS, PYPROJECT) if p in paths]
    return ranked_entry_points(paths)[:MAX_PYTHON_FILES_READ] + deps


@dataclass
class Detection:
    app_type: str | None = None  # schemas.AppType's value
    main_file_candidates: list[str] = field(default_factory=list)
    dependency_file: str | None = None
    files_found: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _imports_streamlit(content: bytes) -> bool:
    return bool(_STREAMLIT_IMPORT.search(content))


def _streamlit_mains(entry_points: list[str], contents: Mapping[str, bytes]) -> list[str]:
    """The entry points that import Streamlit; when none could be read, the
    usual names if a dependency file mentions it."""
    streamlit = [p for p in entry_points if _imports_streamlit(contents.get(p, b""))]
    if streamlit or any(p in contents for p in entry_points):
        return streamlit
    # nothing could be read: the dependency file may still say
    if not any(_MENTIONS_STREAMLIT.search(contents.get(p, b"")) for p in PYTHON_PROJECT_FILES):
        return []
    usual = [p for p in entry_points if p.rsplit("/", 1)[-1].lower() in PREFERRED_MAIN_FILES]
    return usual or ["streamlit_app.py"]  # (the API's default)


def _app_type(
    paths: Collection[str], entry_points: list[str], contents: Mapping[str, bytes]
) -> tuple[str | None, list[str]]:
    """The app type, and its main file candidates."""
    streamlit = _streamlit_mains(entry_points, contents)
    if streamlit:
        return "streamlit", streamlit
    has_python_project = any(p in paths for p in (*PYTHON_PROJECT_FILES, *UNSUPPORTED_ENV_FILES))
    if (INDEX_HTML in paths or "package.json" in paths) and not has_python_project:
        return "static", []
    root_python = [p for p in entry_points if "/" not in p]
    if has_python_project or root_python:
        return "python", root_python
    if any(p.count("/") == 1 and p.endswith("/" + INDEX_HTML) for p in paths):
        return "static", []
    return None, []


def detect(
    paths: Collection[str],
    contents: Mapping[str, bytes],
    *,
    system_packages_allowed: bool = False,
) -> Detection:
    """What the repository looks like: `paths` are its files, `contents` the
    start of those `files_to_read` picked (fewer if some couldn't be read).
    `system_packages_allowed`: whether the platform allows any Linux
    package (Settings.system_packages_allowed), as the build checks."""
    entry_points = ranked_entry_points(paths)
    result = Detection()
    result.app_type, candidates = _app_type(paths, entry_points, contents)
    result.main_file_candidates = candidates[:MAX_CANDIDATES]

    directory = "."
    if result.app_type == "streamlit":
        directory = main_dir(result.main_file_candidates[0])
    notable = {_join(d, n) for d in (directory, ".") for n in NOTABLE_FILES}
    result.files_found = sorted(p for p in notable if p in paths)

    if result.app_type in ("streamlit", "python"):
        _python_warnings(result, python_dependencies(paths, directory), system_packages_allowed)
        if "Dockerfile" in paths:
            result.warnings.append(
                "the repository's Dockerfile isn't used: Orbital builds its own image"
            )
    elif result.app_type == "static" and INDEX_HTML not in paths:
        result.warnings.append(
            "no index.html at the root: set a build command (an npm build) "
            "or the directory to serve"
        )
    return result


def _python_warnings(result: Detection, deps: Dependencies, packages_allowed: bool) -> None:
    result.dependency_file = deps.file
    if deps.build_fails:
        result.warnings.append(
            f"{deps.unsupported[0]} isn't supported: the build needs requirements.txt, "
            "uv.lock or pyproject.toml"
        )
    elif deps.kind is None:
        result.warnings.append(
            "no dependency file (requirements.txt, uv.lock or pyproject.toml): "
            "the app gets the base image's packages only"
        )
    else:
        result.warnings += [
            f"{p} is ignored: {deps.file} takes precedence" for p in deps.unsupported
        ]
    if deps.packages_file and not packages_allowed:
        result.warnings.append(
            f"{deps.packages_file} is ignored: this platform allows no Linux packages"
        )
