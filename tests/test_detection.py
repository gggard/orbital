"""orbital.detection: what a repository looks like (issue #400), and its
agreement with the build's own detect step (k8s/scripts.py, DETECT_SH).

The equivalence tests generate repositories (which dependency, packages
and environment files exist, at the root and next to the main file), run
the real DETECT_SH on them and check `python_dependencies` names the same
dependency file, the same packages.txt and the same unsupported files, and
fails exactly when the build fails.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from orbital import detection
from orbital.detection import Dependencies, detect, files_to_read, python_dependencies
from orbital.k8s.scripts import DETECT_SH

EXAMPLES = int(os.environ.get("ORBITAL_PROPERTY_EXAMPLES", "150"))
SLOW = settings(
    max_examples=EXAMPLES,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)


# -- the build's rules: DETECT_SH is the oracle -------------------------------------

DEP_NAMES = ["uv.lock", "pyproject.toml", "requirements.txt", "packages.txt",
             *detection.UNSUPPORTED_ENV_FILES]  # fmt: skip
MAIN_FILES = ["streamlit_app.py", "app/Home.py", "src/app/main.py"]


def _run_detect(src: Path, app_type: str, main_file: str) -> subprocess.CompletedProcess:
    script = src.parent / "detect.sh"
    script.write_text(DETECT_SH)
    env = {
        "PATH": "/usr/bin:/bin",
        "SRC_DIR": str(src),
        "APP_TYPE": app_type,
        "MAIN_FILE": main_file,
        "BASE_IMAGE": "registry.test/base:py3.12",
        "START_COMMAND_JSON": '["python", "app.py"]',
        "SYSTEM_PACKAGES_ALLOWED": "",
    }
    return subprocess.run(["sh", str(script)], env=env, capture_output=True, text=True)


def _norm(path: str) -> str:
    return path.removeprefix("./")


def _build_says(out: str) -> Dependencies:
    """What DETECT_SH's output says it chose."""
    kind = file = packages = None
    if m := re.search(r"^\[detect\] using (\S+)$", out, re.M):
        file = _norm(m.group(1))
        kind = {"uv.lock": "uvlock", "requirements.txt": "requirements",
                "pyproject.toml": "pyproject"}[file.rsplit("/", 1)[-1]]  # fmt: skip
    if m := re.search(r"^\[detect\] WARNING: (\S+) found - this platform allows no", out, re.M):
        packages = _norm(m.group(1))
    unsupported = [
        _norm(m.group(1))
        for m in re.finditer(r"^\[detect\] (?:WARNING|ERROR): (\S+) found but", out, re.M)
    ]
    # (with the main file at the root, the build looks at the root twice and
    # says so twice)
    return Dependencies(kind, file, packages, tuple(dict.fromkeys(unsupported)))


repositories = st.tuples(
    st.sampled_from(MAIN_FILES),
    st.sets(st.sampled_from(DEP_NAMES)),  # at the root
    st.sets(st.sampled_from(DEP_NAMES)),  # next to the main file
)


@SLOW
@given(repo=repositories, app_type=st.sampled_from(["streamlit", "python"]))
@example(repo=("app/Home.py", {"requirements.txt"}, {"uv.lock"}), app_type="streamlit")
@example(repo=("app/Home.py", {"Pipfile"}, {"environment.yml"}), app_type="streamlit")
@example(
    repo=("streamlit_app.py", {"uv.lock", "pyproject.toml", "Pipfile"}, set()), app_type="streamlit"
)
def test_the_dependency_rules_match_the_build(repo, app_type, tmp_path_factory):
    main_file, root_files, main_dir_files = repo
    src = tmp_path_factory.mktemp("repo") / "src"
    src.mkdir()
    directory = detection.main_dir(main_file if app_type == "streamlit" else None)
    paths = {main_file}
    paths |= set(root_files)
    paths |= {f"{directory}/{n}" if directory != "." else n for n in main_dir_files}
    for p in paths:
        (src / p).parent.mkdir(parents=True, exist_ok=True)
        (src / p).write_text("")
    result = _run_detect(src, app_type, main_file)

    ours = python_dependencies(paths, directory)
    build = _build_says(result.stdout)
    assert ours.kind == build.kind and ours.file == build.file, result.stdout
    assert ours.packages_file == build.packages_file, result.stdout
    if result.returncode == 0:
        assert ours.unsupported == build.unsupported, result.stdout
    else:  # the build stops at the first unsupported file
        assert ours.unsupported[:1] == build.unsupported, result.stdout
    assert ours.build_fails == (result.returncode != 0), result.stdout


def test_detect_reports_the_dependency_file_the_build_uses(tmp_path):
    """End to end: for the detected main file, the build installs from the
    file `detect` names."""
    paths = {"app/Home.py", "app/requirements.txt", "requirements.txt", "pyproject.toml"}
    contents = {"app/Home.py": b"import streamlit as st\n"}
    found = detect(paths, contents)
    assert found.main_file_candidates == ["app/Home.py"]
    src = tmp_path / "src"
    for p in paths:
        (src / p).parent.mkdir(parents=True, exist_ok=True)
        (src / p).write_text("")
    out = _run_detect(src, "streamlit", found.main_file_candidates[0]).stdout
    assert f"[detect] using {found.dependency_file}" in out
    assert found.dependency_file == "app/requirements.txt"


# -- the type and the main file -----------------------------------------------------


def test_streamlit_app():
    paths = {"app.py", "requirements.txt", "utils.py", "pages/1_Details.py", "README.md"}
    contents = {
        "app.py": b"import pandas as pd\nimport streamlit as st\n",
        "utils.py": b"import pandas\n",
        "requirements.txt": b"streamlit\npandas\n",
    }
    found = detect(paths, contents)
    assert found.app_type == "streamlit"
    assert found.main_file_candidates == ["app.py"]
    assert found.dependency_file == "requirements.txt"
    assert found.files_found == ["requirements.txt"]
    assert found.warnings == []


@pytest.mark.parametrize(
    "source",
    [
        b"import streamlit as st\n",
        b"import streamlit\n",
        b"  import os, streamlit as st  # indented, in a block\n",
        b"from streamlit import session_state\n",
        b"from streamlit.components.v1 import html\n",
        b'"""doc"""\n\nimport json\nimport streamlit as st\n',
    ],
)
def test_streamlit_imports(source):
    assert detect({"x.py"}, {"x.py": source}).app_type == "streamlit"


@pytest.mark.parametrize(
    "source",
    [
        b"# import streamlit\n",
        b"import streamlit_extras\n",
        b"import mystreamlit\n",
        b"from streamlitx import y\n",
        b"x = 'import streamlit'\n",
    ],
)
def test_not_streamlit_imports(source):
    assert detect({"x.py"}, {"x.py": source}).app_type == "python"


def test_main_file_candidates_are_ranked():
    paths = {"zeta.py", "app.py", "streamlit_app.py", "sub/main.py", "tests/test_app.py",
             ".hidden/app.py", "a/b/deep.py", "setup.py"}  # fmt: skip
    contents = dict.fromkeys(paths, b"import streamlit as st\n")
    found = detect(paths, contents)
    assert found.main_file_candidates == ["streamlit_app.py", "app.py", "zeta.py", "sub/main.py"]
    assert "tests/test_app.py" not in files_to_read(paths)
    assert "a/b/deep.py" not in files_to_read(paths)


def test_main_file_in_a_directory_uses_its_dependency_file():
    paths = {"dashboard/app.py", "dashboard/requirements.txt", "requirements.txt"}
    found = detect(paths, {"dashboard/app.py": b"import streamlit as st\n"})
    assert found.main_file_candidates == ["dashboard/app.py"]
    assert found.dependency_file == "dashboard/requirements.txt"
    assert found.files_found == ["dashboard/requirements.txt", "requirements.txt"]


def test_python_web_app():
    paths = {"app.py", "server.py", "requirements.txt", "Dockerfile"}
    contents = {"app.py": b"import gradio as gr\n", "server.py": b"from fastapi import FastAPI\n"}
    found = detect(paths, contents)
    assert found.app_type == "python"
    assert found.main_file_candidates == ["app.py", "server.py"]
    assert found.dependency_file == "requirements.txt"
    assert found.files_found == ["Dockerfile", "requirements.txt"]
    assert found.warnings == [
        "the repository's Dockerfile isn't used: Orbital builds its own image"
    ]


def test_python_project_without_root_scripts():
    found = detect({"pyproject.toml", "uv.lock", "src/pkg/__init__.py"}, {})
    assert found.app_type == "python"
    assert found.main_file_candidates == []
    assert found.dependency_file == "uv.lock"


@pytest.mark.parametrize(
    ("paths", "warning"),
    [
        ({"index.html", "style.css"}, None),
        ({"package.json", "src/main.js", "public/index.html"}, "no index.html at the root"),
        ({"docs/index.html", "README.md"}, "no index.html at the root"),
        ({"index.html", "scripts/build.py"}, None),  # a helper script doesn't make it Python
    ],
)
def test_static_sites(paths, warning):
    found = detect(paths, {})
    assert found.app_type == "static"
    assert found.main_file_candidates == [] and found.dependency_file is None
    if warning:
        assert any(w.startswith(warning) for w in found.warnings)
    else:
        assert found.warnings == []


def test_a_python_project_with_a_package_json_is_python():
    found = detect({"package.json", "requirements.txt", "app.py"}, {"app.py": b"import flask\n"})
    assert found.app_type == "python"


def test_nothing_recognizable():
    found = detect({"README.md", "LICENSE"}, {})
    assert found.app_type is None and found.main_file_candidates == [] and found.warnings == []


def test_unreadable_files_fall_back_to_the_dependency_file():
    """A host that wouldn't send the files: requirements.txt still says
    streamlit (its content is read with the entry points')."""
    requirements = {"requirements.txt": b"pandas\nstreamlit>=1.30\n"}
    found = detect({"app.py", "requirements.txt"}, requirements)
    assert found.app_type == "streamlit" and found.main_file_candidates == ["app.py"]
    found = detect({"requirements.txt"}, {"requirements.txt": b"streamlit\n"})
    assert found.main_file_candidates == ["streamlit_app.py"]  # the API's default


def test_warnings_follow_the_build():
    found = detect({"app.py", "Pipfile"}, {"app.py": b"import streamlit\n"})
    assert found.warnings == [
        "Pipfile isn't supported: the build needs requirements.txt, uv.lock or pyproject.toml"
    ]
    found = detect({"app.py", "Pipfile", "requirements.txt"}, {"app.py": b"import streamlit\n"})
    assert found.warnings == ["Pipfile is ignored: requirements.txt takes precedence"]
    found = detect({"app.py"}, {"app.py": b"import streamlit\n"})
    assert found.warnings[0].startswith("no dependency file")
    paths = {"app.py", "requirements.txt", "packages.txt"}
    found = detect(paths, {"app.py": b"import streamlit\n"})
    assert found.warnings == ["packages.txt is ignored: this platform allows no Linux packages"]
    found = detect(paths, {"app.py": b"import streamlit\n"}, system_packages_allowed=True)
    assert found.warnings == [] and "packages.txt" in found.files_found


def test_files_to_read_is_bounded():
    paths = [f"m{i}.py" for i in range(100)] + ["requirements.txt", "pyproject.toml"]
    wanted = files_to_read(paths)
    assert len(wanted) == detection.MAX_PYTHON_FILES_READ + 2
    assert wanted[-2:] == ["requirements.txt", "pyproject.toml"]


def test_candidates_are_main_files_an_app_accepts():
    paths = {"my app.py", "-x.py", "ok.py", "é.py"}
    found = detect(paths, dict.fromkeys(paths, b"import streamlit\n"))
    assert found.main_file_candidates == ["ok.py"]
