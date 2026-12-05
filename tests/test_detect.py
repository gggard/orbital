"""Tests for the dependency-detection script (SPEC §4.3) run against fixture repos."""

import subprocess
from pathlib import Path

import pytest

from orbital.k8s.scripts import DETECT_SH

BASE = "registry.test:80/streamlit-base:py3.12"


def run_detect(src: Path, main_file: str = "streamlit_app.py", **env: str):
    script = src.parent / "detect.sh"
    script.write_text(DETECT_SH)
    return subprocess.run(
        ["sh", str(script)],
        env={
            "PATH": "/usr/bin:/bin",
            "SRC_DIR": str(src),
            "MAIN_FILE": main_file,
            "BASE_IMAGE": BASE,
            **env,
        },
        capture_output=True,
        text=True,
    )


STATIC_BASE = "registry.test:80/static-base:latest"
NODE = "registry.test:80/mirror/node:24-alpine"


def run_detect_static(
    src: Path, build_command: str = "", output_dir: str = ".", node_image: str = NODE
):
    script = src.parent / "detect.sh"
    script.write_text(DETECT_SH)
    return subprocess.run(
        ["sh", str(script)],
        env={
            "PATH": "/usr/bin:/bin",
            "SRC_DIR": str(src),
            "APP_TYPE": "static",
            "BUILD_COMMAND": build_command,
            "OUTPUT_DIR": output_dir,
            "BASE_IMAGE": STATIC_BASE,
            "NODE_IMAGE": node_image,
        },
        capture_output=True,
        text=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    src = tmp_path / "src"
    src.mkdir()
    (src / "streamlit_app.py").write_text("import streamlit as st\n")
    return src


def dockerfile(src: Path) -> str:
    return (src / "Dockerfile.orbital").read_text()


def test_requirements_txt(repo: Path):
    (repo / "requirements.txt").write_text("pandas\n")
    r = run_detect(repo)
    assert r.returncode == 0, r.stderr
    df = dockerfile(repo)
    assert f"FROM {BASE}" in df
    assert "uv pip install --system -r /tmp/deps/requirements.txt" in df
    assert 'CMD ["streamlit", "run", "streamlit_app.py"' in df
    assert "--client.showErrorDetails=false" in df


def test_uv_lock_takes_priority(repo: Path):
    (repo / "requirements.txt").write_text("pandas\n")
    (repo / "uv.lock").write_text("")
    (repo / "pyproject.toml").write_text("[project]\nname='x'\nversion='0'\n")
    r = run_detect(repo)
    assert r.returncode == 0, r.stderr
    assert "uv export --frozen" in dockerfile(repo)


def test_pyproject_fallback(repo: Path):
    (repo / "pyproject.toml").write_text("[project]\nname='x'\nversion='0'\n")
    r = run_detect(repo)
    assert r.returncode == 0, r.stderr
    assert "uv pip compile pyproject.toml" in dockerfile(repo)


def test_entrypoint_dir_searched_first(repo: Path):
    sub = repo / "sub"
    sub.mkdir()
    (sub / "app.py").write_text("import streamlit\n")
    (sub / "requirements.txt").write_text("numpy\n")
    (repo / "requirements.txt").write_text("pandas\n")
    r = run_detect(repo, main_file="sub/app.py")
    assert r.returncode == 0, r.stderr
    assert "COPY sub/requirements.txt" in dockerfile(repo)


def test_pipfile_alone_fails(repo: Path):
    (repo / "Pipfile").write_text("")
    r = run_detect(repo)
    assert r.returncode == 1
    assert "not supported" in r.stdout


def test_no_deps_warns(repo: Path):
    r = run_detect(repo)
    assert r.returncode == 0, r.stderr
    assert "no dependency file found" in r.stdout
    assert f"FROM {BASE}" in dockerfile(repo)


def test_missing_main_file_fails(repo: Path):
    r = run_detect(repo, main_file="nope.py")
    assert r.returncode == 1
    assert "not found" in r.stdout


# -- static app_type ---------------------------------------------------------


@pytest.fixture
def static_repo(tmp_path: Path) -> Path:
    src = tmp_path / "static-src"
    src.mkdir()
    (src / "index.html").write_text("<html></html>\n")
    return src


def test_static_no_build_serves_output_dir_as_is(static_repo: Path):
    r = run_detect_static(static_repo)
    assert r.returncode == 0, r.stderr
    df = dockerfile(static_repo)
    assert f"FROM {STATIC_BASE}" in df
    assert "COPY --chown=1000:1000 . /usr/share/nginx/html" in df
    assert "FROM node" not in df


def test_static_no_build_missing_output_dir_fails(static_repo: Path):
    r = run_detect_static(static_repo, output_dir="dist")
    assert r.returncode == 1
    assert "not found" in r.stdout


def test_static_npm_build_generates_multistage_dockerfile(static_repo: Path):
    (static_repo / "package.json").write_text('{"name": "x"}\n')
    r = run_detect_static(static_repo, build_command="npm run build", output_dir="dist")
    assert r.returncode == 0, r.stderr
    df = dockerfile(static_repo)
    assert f"FROM {NODE} AS build" in df
    assert "RUN sh .orbital-build-command.sh" in df
    assert (static_repo / ".orbital-build-command.sh").read_text() == "npm run build\n"
    assert f"FROM {STATIC_BASE}" in df
    assert "COPY --from=build --chown=1000:1000 /src/dist /usr/share/nginx/html" in df


def test_static_npm_build_without_a_node_image_fails(static_repo: Path):
    """The control plane always passes ORBITAL_NODE_IMAGE (issue #395); a
    build without one fails rather than guess an image."""
    (static_repo / "package.json").write_text('{"name": "x"}\n')
    r = run_detect_static(static_repo, build_command="npm run build", node_image="")
    assert r.returncode == 1
    assert "no Node.js image" in r.stdout
    assert not (static_repo / "Dockerfile.orbital").exists()


def test_static_build_command_injection_cannot_break_out_of_run_instruction(static_repo: Path):
    """build_command is intentionally unsanitized (it's the app's own build
    step), so a '"'/newline in it must not be able to splice extra
    instructions into the generated Dockerfile - it should only ever affect
    the *contents* of the build-command script, never the Dockerfile text."""
    (static_repo / "package.json").write_text('{"name": "x"}\n')
    malicious = 'npm run build"\nUSER root\nRUN echo pwned > /etc/pwned'
    r = run_detect_static(static_repo, build_command=malicious, output_dir="dist")
    assert r.returncode == 0, r.stderr
    df = dockerfile(static_repo)
    assert "USER root" not in df
    assert "RUN echo pwned" not in df
    assert df.count("RUN sh .orbital-build-command.sh") == 1
    assert (static_repo / ".orbital-build-command.sh").read_text() == malicious + "\n"


def test_static_build_command_without_package_json_fails(static_repo: Path):
    r = run_detect_static(static_repo, build_command="npm run build", output_dir="dist")
    assert r.returncode == 1
    assert "package.json" in r.stdout


def test_static_npm_build_carries_manifest_for_scanning(static_repo: Path):
    """The multi-stage build otherwise discards node_modules/package-lock.json
    along with the rest of the build stage - copy the manifest into a
    non-served path so the vulnerability scanner can still see npm deps."""
    (static_repo / "package.json").write_text('{"name": "x"}\n')
    (static_repo / "package-lock.json").write_text("{}\n")
    r = run_detect_static(static_repo, build_command="npm run build", output_dir="dist")
    assert r.returncode == 0, r.stderr
    df = dockerfile(static_repo)
    # destination is /opt/app-manifest, outside /usr/share/nginx/html (the
    # nginx webroot) - never publicly served
    assert "COPY --from=build /src/package.json /opt/app-manifest/package.json" in df
    assert "COPY --from=build /src/package-lock.json /opt/app-manifest/package-lock.json" in df


def test_static_npm_build_prefers_lockfile_present(static_repo: Path):
    (static_repo / "package.json").write_text('{"name": "x"}\n')
    (static_repo / "yarn.lock").write_text("")
    r = run_detect_static(static_repo, build_command="npm run build", output_dir="dist")
    assert r.returncode == 0, r.stderr
    df = dockerfile(static_repo)
    assert "COPY --from=build /src/yarn.lock /opt/app-manifest/yarn.lock" in df


def test_static_npm_build_without_lockfile_still_copies_package_json(static_repo: Path):
    (static_repo / "package.json").write_text('{"name": "x"}\n')
    r = run_detect_static(static_repo, build_command="npm run build", output_dir="dist")
    assert r.returncode == 0, r.stderr
    df = dockerfile(static_repo)
    assert "COPY --from=build /src/package.json /opt/app-manifest/package.json" in df
    assert "package-lock.json" not in df
    assert "yarn.lock" not in df
    assert "pnpm-lock.yaml" not in df


# -- static builds don't inherit the repo's .dockerignore (issue #296) -------


def ignore_file(src: Path) -> Path:
    return src / "Dockerfile.orbital.dockerignore"


def ignore_patterns(src: Path) -> list[str]:
    lines = ignore_file(src).read_text().splitlines()
    return [line for line in lines if line.strip() and not line.lstrip().startswith("#")]


def test_static_no_build_writes_pattern_free_dockerfile_specific_ignore(static_repo: Path):
    (static_repo / "docs").mkdir()
    (static_repo / "docs" / "index.html").write_text("<html></html>\n")
    (static_repo / ".dockerignore").write_text(".venv/\ndocs/\n")
    r = run_detect_static(static_repo, output_dir="docs")
    assert r.returncode == 0, r.stderr
    assert "COPY --chown=1000:1000 docs /usr/share/nginx/html" in dockerfile(static_repo)
    # BuildKit prefers Dockerfile.orbital.dockerignore over .dockerignore, and
    # it excludes nothing, so docs/ stays in the build context
    assert ignore_file(static_repo).exists()
    assert ignore_patterns(static_repo) == []
    assert "does not apply to static builds" in r.stdout
    # the repo's own file is left untouched
    assert (static_repo / ".dockerignore").read_text() == ".venv/\ndocs/\n"


def test_static_npm_build_writes_dockerfile_specific_ignore(static_repo: Path):
    (static_repo / "package.json").write_text('{"name": "x"}\n')
    (static_repo / ".dockerignore").write_text("src/\n")
    r = run_detect_static(static_repo, build_command="npm run build", output_dir="dist")
    assert r.returncode == 0, r.stderr
    assert ignore_patterns(static_repo) == []


def test_static_without_repo_dockerignore_has_no_note(static_repo: Path):
    r = run_detect_static(static_repo)
    assert r.returncode == 0, r.stderr
    assert ignore_file(static_repo).exists()
    assert "does not apply" not in r.stdout


def test_streamlit_build_keeps_honouring_repo_dockerignore(repo: Path):
    (repo / "requirements.txt").write_text("pandas\n")
    (repo / ".dockerignore").write_text("data/\n")
    r = run_detect(repo)
    assert r.returncode == 0, r.stderr
    assert not ignore_file(repo).exists()


# -- system packages: packages.txt and the admin's allowlist (issue #362) ------------

ALLOWED = "graphviz poppler-utils tesseract-ocr libgl1 fonts-dejavu-core g++ libc6.1"
APT_LINE = "    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends {}"


def system_packages_stage(packages: str, apt_get: str = "apt-get") -> list[str]:
    return [
        f"FROM {BASE} AS system-packages",
        "RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \\",
        "    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \\",
        f"    {apt_get} update && \\",
        "    DEBIAN_FRONTEND=noninteractive "
        f"{apt_get} install -y --no-install-recommends {packages}",
        "FROM system-packages",
    ]


def test_packages_txt_is_ignored_with_a_warning_when_nothing_is_allowed(repo: Path):
    """The default (an empty allowlist) keeps the behaviour of v1: the build
    goes on without the packages."""
    (repo / "requirements.txt").write_text("pandas\n")
    (repo / "packages.txt").write_text("libmysqlclient-dev\n")
    for env in ({}, {"SYSTEM_PACKAGES_ALLOWED": ""}):
        r = run_detect(repo, **env)
        assert r.returncode == 0, r.stderr
        assert "./packages.txt found - this platform allows no Linux (apt) packages" in r.stdout
        assert "the file is ignored" in r.stdout
        df = dockerfile(repo)
        assert "apt-get" not in df and "system-packages" not in df
        assert df.splitlines()[:2] == [f"FROM {BASE}", "WORKDIR /app"]


def test_allowed_packages_are_installed_in_a_stage_of_their_own(repo: Path):
    """The stage comes first, so the dependency file and the code are layered
    on top of it: a push that changes neither the packages nor the base image
    reuses it (FR-2.3)."""
    (repo / "requirements.txt").write_text("pandas\n")
    (repo / "packages.txt").write_text("poppler-utils\ngraphviz\n")
    r = run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "installing system packages from ./packages.txt: graphviz poppler-utils" in r.stdout
    lines = dockerfile(repo).splitlines()
    assert lines[:6] == system_packages_stage("graphviz poppler-utils")
    assert lines[6:9] == [
        "WORKDIR /app",
        "COPY ./requirements.txt /tmp/deps/requirements.txt",
        "RUN uv pip install --system -r /tmp/deps/requirements.txt",
    ]
    # the final image still runs as the app user
    assert lines[9:11] == ["COPY --chown=1000:1000 . /app", "USER 1000"]
    assert sum(line.startswith("FROM ") for line in lines) == 2


def test_the_install_step_depends_on_the_set_of_packages_only(repo: Path, tmp_path: Path):
    """Order, duplicates, comments, blank lines, several names on a line and
    Windows line endings don't change the Dockerfile: no rebuild of the
    stage for a reformatted file."""
    (repo / "packages.txt").write_text("graphviz\npoppler-utils\n")
    assert run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED).returncode == 0
    plain = dockerfile(repo)
    (repo / "packages.txt").write_text(
        "# PDF rendering\r\n\r\npoppler-utils  graphviz\t# both\r\n  graphviz\n#libfoo\n"
    )
    r = run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED)
    assert r.returncode == 0, r.stdout + r.stderr
    assert dockerfile(repo) == plain


def test_package_names_are_matched_whole(repo: Path):
    """`g++` and `libc6.1` are names, not patterns; `graph` isn't `graphviz`."""
    (repo / "packages.txt").write_text("g++\nlibc6.1\n")
    r = run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED)
    assert r.returncode == 0, r.stdout + r.stderr
    assert APT_LINE.format("g++ libc6.1") in dockerfile(repo).splitlines()
    for name in ("graph", "viz", "libc6", "libc6x1", "g+"):
        (repo / "packages.txt").write_text(name + "\n")
        r = run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED)
        assert r.returncode == 1, name
        assert f"not allowed on this platform: {name}\n" in r.stdout


def test_packages_not_on_the_allowlist_fail_the_build_and_are_named(repo: Path):
    (repo / "requirements.txt").write_text("pandas\n")
    (repo / "packages.txt").write_text("graphviz\nffmpeg\nlibreoffice\n")
    r = run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED)
    assert r.returncode == 1
    assert "[detect] ERROR: ./packages.txt: not allowed on this platform: ffmpeg libreoffice\n" in (
        r.stdout
    )
    assert f"[detect] Allowed system packages: {ALLOWED}" in r.stdout
    assert "ask your admin to allow them" in r.stdout
    assert "not Debian package names" not in r.stdout
    assert not (repo / "Dockerfile.orbital").exists()


@pytest.mark.parametrize(
    "name",
    [
        "Graphviz",  # upper case
        "a",  # one character
        "-graphviz",  # an option to apt-get
        "+x",
        ".x",
        "graphviz=2.42",  # versions, architectures and globs aren't names
        "graphviz:amd64",
        "graph*",
        "*",
        "libgl1_1",
        "$(touch${IFS}pwned)",
        "`touch pwned`",
        "graphviz;id",
        "graphviz&&id",
        "a\\nRUN",
        "café",
        "graphviz\x0b",  # vertical tab: not a separator, part of the word
    ],
)
def test_words_that_are_not_debian_package_names_fail_the_build(repo: Path, name: str):
    (repo / "packages.txt").write_text(f"graphviz\n{name}\n")
    r = run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED + " " + name.lower())
    assert r.returncode == 1, r.stdout
    assert f"[detect] ERROR: ./packages.txt: not Debian package names: {name}\n" in r.stdout
    assert not (repo / "Dockerfile.orbital").exists()
    assert not (repo / "pwned").exists() and not (repo.parent / "pwned").exists()


def test_words_are_never_expanded_as_file_names(repo: Path):
    """`*` in packages.txt is a word, not the names of the repository's files."""
    (repo / "graphviz").write_text("")
    (repo / "packages.txt").write_text("graphv?z\n*\n")
    r = run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED)
    assert r.returncode == 1
    assert "not Debian package names: graphv?z *\n" in r.stdout


def test_invalid_and_disallowed_names_are_both_reported(repo: Path):
    (repo / "packages.txt").write_text("Bad_Name\nffmpeg\ngraphviz\n")
    r = run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED)
    assert r.returncode == 1
    assert "not Debian package names: Bad_Name\n" in r.stdout
    assert "not allowed on this platform: ffmpeg\n" in r.stdout


def test_packages_txt_next_to_the_main_file_comes_first(repo: Path):
    sub = repo / "sub"
    sub.mkdir()
    (sub / "app.py").write_text("import streamlit\n")
    (sub / "packages.txt").write_text("graphviz\n")
    (repo / "packages.txt").write_text("ffmpeg\n")  # not allowed, but not used either
    r = run_detect(repo, main_file="sub/app.py", SYSTEM_PACKAGES_ALLOWED=ALLOWED)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "installing system packages from sub/packages.txt: graphviz" in r.stdout
    # and the repository root's when there's none next to the main file
    (sub / "packages.txt").unlink()
    r = run_detect(repo, main_file="sub/app.py", SYSTEM_PACKAGES_ALLOWED=ALLOWED)
    assert r.returncode == 1
    assert "./packages.txt: not allowed on this platform: ffmpeg" in r.stdout


def test_a_packages_txt_without_packages_adds_no_stage(repo: Path):
    (repo / "packages.txt").write_text("# nothing yet\n\n")
    r = run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "./packages.txt lists no packages" in r.stdout
    assert "system-packages" not in dockerfile(repo)


def test_no_packages_txt_adds_no_stage(repo: Path):
    r = run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "packages.txt" not in r.stdout
    assert "system-packages" not in dockerfile(repo)


def test_a_huge_packages_txt_fails_the_build(repo: Path):
    (repo / "packages.txt").write_text("graphviz\n" * 8000)  # 72 000 bytes
    r = run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED)
    assert r.returncode == 1
    assert "./packages.txt is larger than 64 KiB" in r.stdout
    (repo / "packages.txt").write_text("graphviz\n" * 7281)  # 65 529 bytes: fine
    assert run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED).returncode == 0


def test_apt_proxy_and_mirror(repo: Path):
    """For builds without internet egress (docs/ADMIN.md, "System packages"):
    apt goes through the proxy, and the base image's sources point at the
    mirror instead of deb.debian.org."""
    (repo / "packages.txt").write_text("graphviz\n")
    proxy = "http://apt-cacher.infra:3142"
    mirror = "https://mirror.example.com/deb"
    r = run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED, APT_PROXY=proxy, APT_MIRROR=mirror)
    assert r.returncode == 0, r.stdout + r.stderr
    apt_get = f"apt-get -o Acquire::http::Proxy={proxy} -o Acquire::https::Proxy={proxy}"
    assert dockerfile(repo).splitlines()[:8] == [
        f"FROM {BASE} AS system-packages",
        "RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \\",
        "    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \\",
        "    find /etc/apt \\( -name '*.list' -o -name '*.sources' \\) -type f \\",
        f"      -exec sed -i -E 's#https?://deb\\.debian\\.org#{mirror}#g' {{}} + && \\",
        f"    {apt_get} update && \\",
        f"    DEBIAN_FRONTEND=noninteractive {apt_get} install -y --no-install-recommends graphviz",
        "FROM system-packages",
    ]
    # each on its own
    r = run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED, APT_PROXY=proxy)
    assert dockerfile(repo).splitlines()[:6] == system_packages_stage("graphviz", apt_get)
    r = run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED, APT_MIRROR=mirror)
    lines = dockerfile(repo).splitlines()
    assert f"#{mirror}#g" in lines[4] and lines[5] == "    apt-get update && \\"


def test_the_mirror_rewrites_debian_sources(tmp_path: Path, repo: Path):
    """The generated sed command, run on the sources of a Debian 12 image
    (deb822) and of an older one (sources.list)."""
    (repo / "packages.txt").write_text("graphviz\n")
    run_detect(repo, SYSTEM_PACKAGES_ALLOWED=ALLOWED, APT_MIRROR="http://m.local:8080/debian-all")
    lines = dockerfile(repo).splitlines()
    # the two lines as the shell gets them, without the line continuations
    find = lines[3].removesuffix("\\") + lines[4].removesuffix(" && \\")
    find = find.replace("find /etc/apt", f"find {tmp_path / 'etc/apt'}", 1)
    apt = tmp_path / "etc/apt"
    (apt / "sources.list.d").mkdir(parents=True)
    (apt / "sources.list.d/debian.sources").write_text(
        "Types: deb\nURIs: http://deb.debian.org/debian\nSuites: bookworm\n\n"
        "Types: deb\nURIs: http://deb.debian.org/debian-security\nSuites: bookworm-security\n"
    )
    (apt / "sources.list").write_text("deb https://deb.debian.org/debian bullseye main\n")
    (apt / "trusted.gpg.d").mkdir()
    (apt / "trusted.gpg.d/debian.asc").write_text("http://deb.debian.org/debian\n")
    subprocess.run(["sh", "-c", find], check=True)
    assert (apt / "sources.list.d/debian.sources").read_text().count(
        "URIs: http://m.local:8080/debian-all/debian"
    ) == 2
    assert (
        "http://m.local:8080/debian-all/debian-security"
        in (apt / "sources.list.d/debian.sources").read_text()
    )
    assert (apt / "sources.list").read_text() == (
        "deb http://m.local:8080/debian-all/debian bullseye main\n"
    )
    assert (apt / "trusted.gpg.d/debian.asc").read_text() == "http://deb.debian.org/debian\n"


def test_static_sites_ignore_packages_txt(static_repo: Path):
    (static_repo / "packages.txt").write_text("graphviz\nffmpeg\n")
    r = run_detect_static(static_repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "apt-get" not in dockerfile(static_repo)


# -- python web apps (issue #361) -------------------------------------------------

FASTAPI_CMD = '["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8501"]'


def run_detect_python(src: Path, command_json: str = FASTAPI_CMD, **env: str):
    return run_detect(src, main_file="", APP_TYPE="python", START_COMMAND_JSON=command_json, **env)


@pytest.fixture
def web_repo(tmp_path: Path) -> Path:
    src = tmp_path / "src"
    src.mkdir()
    (src / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n")
    return src


def test_python_app_runs_its_command(web_repo: Path):
    (web_repo / "requirements.txt").write_text("fastapi\nuvicorn\n")
    r = run_detect_python(web_repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert dockerfile(web_repo).split("\n") == [
        f"FROM {BASE}",
        "WORKDIR /app",
        "COPY ./requirements.txt /tmp/deps/requirements.txt",
        "RUN uv pip install --system -r /tmp/deps/requirements.txt",
        "COPY --chown=1000:1000 . /app",
        "USER 1000",
        "ENV HOME=/home/appuser",
        "EXPOSE 8501",
        f"CMD {FASTAPI_CMD}",
        "",
    ]
    assert f"[detect] start command: {FASTAPI_CMD}" in r.stdout
    assert "streamlit run" not in dockerfile(web_repo)


def test_python_app_dependencies_come_from_the_repository_root(web_repo: Path):
    # no main file: a dependency file in a subdirectory isn't the app's
    (web_repo / "sub").mkdir()
    (web_repo / "sub" / "requirements.txt").write_text("flask\n")
    (web_repo / "uv.lock").write_text("")
    (web_repo / "pyproject.toml").write_text("[project]\nname='x'\nversion='0'\n")
    r = run_detect_python(web_repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "using ./uv.lock" in r.stdout
    assert "sub/requirements.txt" not in dockerfile(web_repo)


def test_python_app_without_a_dependency_file_warns(web_repo: Path):
    r = run_detect_python(web_repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no dependency file found" in r.stdout


def test_python_app_system_packages(web_repo: Path):
    (web_repo / "requirements.txt").write_text("gradio\n")
    (web_repo / "packages.txt").write_text("ffmpeg\n")
    r = run_detect_python(web_repo, SYSTEM_PACKAGES_ALLOWED="ffmpeg graphviz")
    assert r.returncode == 0, r.stdout + r.stderr
    df = dockerfile(web_repo)
    assert "install -y --no-install-recommends ffmpeg" in df
    assert df.split("\n")[-2] == f"CMD {FASTAPI_CMD}"


@pytest.mark.parametrize("command_json", ["", "uvicorn main:app", "[unterminated"])
def test_python_app_without_a_start_command_fails(web_repo: Path, command_json: str):
    r = run_detect_python(web_repo, command_json=command_json)
    assert r.returncode == 1
    assert "python app without a start command" in r.stdout
    assert not (web_repo / "Dockerfile.orbital").exists()


def test_python_app_needs_no_main_file(web_repo: Path):
    # MAIN_FILE is empty for python apps: the Streamlit check must not run
    r = run_detect_python(web_repo)
    assert "main file" not in r.stdout
