"""Unit tests for pure Settings helper methods (orbital.config)."""

import logging

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from orbital.config import INSECURE_DEFAULT_SESSION_SECRET, Settings, warn_if_privileged_builds


def test_resolved_buildkit_image_explicit_override():
    s = Settings(buildkit_image="custom/buildkit:latest")
    assert s.resolved_buildkit_image() == "custom/buildkit:latest"


def test_resolved_buildkit_image_rootless_default():
    s = Settings(buildkit_image="", buildkit_rootless=True)
    assert s.resolved_buildkit_image() == "moby/buildkit:rootless"


def test_resolved_buildkit_image_privileged_default():
    s = Settings(buildkit_image="", buildkit_rootless=False)
    assert s.resolved_buildkit_image() == "moby/buildkit:latest"


def test_base_image_for():
    s = Settings(registry_push_url="registry.local:80")
    assert s.base_image_for("3.12") == "registry.local:80/streamlit-base:py3.12"


def test_app_image_pull_vs_push():
    s = Settings(registry_push_url="push.local", registry_pull_prefix="pull.local")
    assert s.app_image("app1", "build1", pull=True) == "pull.local/apps/app1:build1"
    assert s.app_image("app1", "build1", pull=False) == "push.local/apps/app1:build1"


def test_missing_secrets_encryption_key_rejected():
    with pytest.raises(ValidationError, match="ORBITAL_SECRETS_ENCRYPTION_KEY"):
        Settings(secrets_encryption_key="")


def test_malformed_secrets_encryption_key_rejected():
    with pytest.raises(ValidationError, match="not a valid Fernet key"):
        Settings(secrets_encryption_key="not-a-valid-key")


def test_valid_secrets_encryption_key_accepted():
    key = Fernet.generate_key().decode()
    assert Settings(secrets_encryption_key=key).secrets_encryption_key == key


def test_session_secret_default_rejected_when_ui_auth_enabled():
    with pytest.raises(ValidationError, match="insecure default"):
        Settings(ui_auth_enabled=True, session_secret=INSECURE_DEFAULT_SESSION_SECRET)


def test_session_secret_too_short_rejected_when_ui_auth_enabled():
    with pytest.raises(ValidationError, match="too short"):
        Settings(ui_auth_enabled=True, session_secret="short-but-not-the-default")


def test_session_secret_default_allowed_when_ui_auth_disabled():
    s = Settings(ui_auth_enabled=False, session_secret=INSECURE_DEFAULT_SESSION_SECRET)
    assert s.session_secret == INSECURE_DEFAULT_SESSION_SECRET


def test_session_secret_strong_value_accepted_when_ui_auth_enabled():
    s = Settings(ui_auth_enabled=True, session_secret="x" * 32)
    assert s.session_secret == "x" * 32


def test_privileged_buildkit_warns_at_startup(caplog):
    with caplog.at_level(logging.WARNING, logger="orbital.config"):
        warn_if_privileged_builds(Settings(buildkit_rootless=False))
    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "WARNING"
    assert "privileged" in caplog.text.lower()
    assert "ORBITAL_BUILDKIT_ROOTLESS" in caplog.text


def test_rootless_buildkit_does_not_warn_at_startup(caplog):
    with caplog.at_level(logging.WARNING, logger="orbital.config"):
        warn_if_privileged_builds(Settings(buildkit_rootless=True))
    assert caplog.records == []


# -- system packages (issue #362) ------------------------------------------------------


def test_system_packages_allowlist_takes_debian_names_once_each():
    s = Settings(system_packages_allowed=["graphviz", "g++", "libc6.1", "graphviz", "7zip"])
    assert s.system_packages_allowed == ["graphviz", "g++", "libc6.1", "7zip"]
    assert Settings().system_packages_allowed == []


@pytest.mark.parametrize(
    "name", ["Graphviz", "a", "-x", "+x", ".x", "graphviz=1", "a b", "a;b", "graph*", "", "é1"]
)
def test_system_packages_allowlist_refuses_what_isnt_a_debian_name(name):
    with pytest.raises(ValidationError, match="ORBITAL_SYSTEM_PACKAGES_ALLOWED: .* is not a "):
        Settings(system_packages_allowed=["graphviz", name])


def test_system_packages_allowlist_from_the_environment(monkeypatch):
    """As the chart sets it: a JSON list."""
    monkeypatch.setenv("ORBITAL_SYSTEM_PACKAGES_ALLOWED", '["graphviz", "tesseract-ocr"]')
    monkeypatch.setenv("ORBITAL_APT_PROXY", "http://apt-cacher.infra:3142")
    s = Settings()
    assert s.system_packages_allowed == ["graphviz", "tesseract-ocr"]
    assert s.apt_proxy == "http://apt-cacher.infra:3142"


@pytest.mark.parametrize(
    ("url", "stored"),
    [
        ("http://apt-cacher:3142", "http://apt-cacher:3142"),
        ("https://mirror.example.com/debian-all/", "https://mirror.example.com/debian-all"),
        ("http://10.0.0.5:8080/artifactory/deb.debian.org", None),
        ("https://m.example.com/a_b/c~d/e%20f/g+h", None),
    ],
)
def test_apt_urls(url, stored):
    for field in ("apt_proxy", "apt_mirror"):
        assert getattr(Settings(**{field: url}), field) == (stored or url)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://mirror.example.com",
        "mirror.example.com",
        "http://user:secret@proxy:3128",  # credentials would show in build logs
        "http://proxy:3128/?x=1",
        "http://proxy:3128/#x",
        "http://proxy:3128/a b",
        "http://proxy:3128/a'b",
        'http://proxy:3128/a"b',
        "http://proxy:3128/$(id)",
        "http://proxy:3128/a;b",
        "http://proxy:3128/a#b",
        "http://proxy:3128\nRUN id",
        "http://",
        "http://proxy:123456",
        "http://proxy:\u0663\u0661\u0662\u0668",  # Arabic-Indic digits: not a port
    ],
)
def test_apt_urls_refused(url):
    with pytest.raises(ValidationError, match="ORBITAL_APT_PROXY must be an http"):
        Settings(apt_proxy=url)
    with pytest.raises(ValidationError, match="ORBITAL_APT_MIRROR must be an http"):
        Settings(apt_mirror=url)


# -- the npm build stage's image (issue #395) -----------------------------------------


def test_node_image_default_is_a_supported_lts():
    assert Settings().node_image == "node:24-alpine"


@pytest.mark.parametrize(
    "ref",
    [
        "node:24-alpine",
        "registry.example.com:5000/mirror/library/node:24.23.0-alpine3.24",
        "registry.example.com/node@sha256:" + "a" * 64,
        "registry.example.com/node:24@sha256:" + "0" * 64,
        "Node_Mirror/node:LTS",
    ],
)
def test_node_image_accepts_image_references(ref):
    assert Settings(node_image=ref).node_image == ref


@pytest.mark.parametrize(
    "ref",
    [
        "",
        "node:24 AS x",
        "node:24\nRUN id",
        "node;id",
        "node:$(id)",
        "node'x",
        "-node",
        "/node",
        "node@sha256:abc",
        "node@sha512:" + "a" * 128,
        "n\u00f6de",
    ],
)
def test_node_image_refuses_what_isnt_an_image_reference(ref):
    """It's written into the generated Dockerfile's FROM line."""
    with pytest.raises(ValidationError, match="ORBITAL_NODE_IMAGE must be an image reference"):
        Settings(node_image=ref)
