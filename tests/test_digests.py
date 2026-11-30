"""orbital.k8s.digests: builds and deployments use images by digest."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from orbital.config import Settings
from orbital.k8s import digests
from orbital.k8s.scripts import BUILD_SH

DIGEST = "sha256:" + "ab" * 32
OTHER = "sha256:" + "cd" * 32


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("registry.kube-system.svc.cluster.local:80/streamlit-base:py3.12",
         f"registry.kube-system.svc.cluster.local:80/streamlit-base@{DIGEST}"),
        ("localhost:5000/apps/abc:build1", f"localhost:5000/apps/abc@{DIGEST}"),
        ("localhost:5000/apps/abc", f"localhost:5000/apps/abc@{DIGEST}"),
        (f"registry:5000/static-base@{OTHER}", f"registry:5000/static-base@{DIGEST}"),
        ("static-base:latest", f"static-base@{DIGEST}"),
    ],
)  # fmt: skip
def test_pinned(ref, expected):
    assert digests.pinned(ref, DIGEST) == expected


def _pod(message: str | None, *, phase="Succeeded", container="buildkit", created="2026-01-01"):
    terminated = SimpleNamespace(message=message) if message is not None else None
    status = SimpleNamespace(name=container, state=SimpleNamespace(terminated=terminated))
    return SimpleNamespace(
        metadata=SimpleNamespace(creation_timestamp=created),
        status=SimpleNamespace(phase=phase, container_statuses=[status]),
    )


@pytest.fixture
def pods(monkeypatch):
    """Pods by label selector, as the cluster would list them."""
    by_selector: dict[str, list] = {}
    monkeypatch.setattr(digests, "_pods", lambda ns, selector: by_selector.get(selector, []))
    return by_selector


def test_a_build_reports_the_digest_it_pushed(pods):
    pods["app.orbital.io/build-id=b1"] = [_pod(DIGEST)]
    assert digests.build_digest("b1", Settings()) == DIGEST


@pytest.mark.parametrize(
    "message",
    [None, "", "sha256:short", f"{DIGEST}\nsha256:{'00' * 32}", f"latest {DIGEST}", "garbage"],
)
def test_only_a_well_formed_digest_counts(pods, message):
    """The termination message is the build's own word, and the build ran
    the app's code: anything but exactly one digest is ignored."""
    pods["app.orbital.io/build-id=b1"] = [_pod(message)]
    assert digests.build_digest("b1", Settings()) is None


def test_another_containers_message_does_not_count(pods):
    pods["app.orbital.io/build-id=b1"] = [_pod(DIGEST, container="fetch")]
    assert digests.build_digest("b1", Settings()) is None


def test_base_images_the_chart_does_not_build_are_used_as_configured(pods):
    configured = "registry.example.com/streamlit-base:py3.12"
    assert digests.base_image("python-3.12", configured, Settings()) == configured


def test_a_chart_built_base_image_is_pinned_to_its_jobs_latest_digest(pods):
    pods["app.orbital.io/base-image=python-3.12"] = [
        _pod(OTHER, created="2026-01-01"),
        _pod(DIGEST, created="2026-02-01"),  # the latest successful run
        _pod(None, phase="Failed", created="2026-03-01"),
    ]
    assert (
        digests.base_image("python-3.12", "reg:80/streamlit-base:py3.12", Settings())
        == f"reg:80/streamlit-base@{DIGEST}"
    )


def test_a_base_image_still_being_built_is_not_used_by_tag(pods):
    """Its Job exists but hasn't succeeded (e.g. during an upgrade): using
    the tag meanwhile would undo the pinning."""
    pods["app.orbital.io/base-image=static"] = [_pod(None, phase="Running")]
    with pytest.raises(digests.BaseImageNotReady, match="still being built"):
        digests.base_image("static", "reg:80/static-base:latest", Settings())


def test_base_image_kinds_match_the_chart_labels():
    assert digests.base_image_kind("3.12") == "python-3.12"
    assert digests.base_image_kind(None) == "static"


def test_the_build_script_reports_its_digest_or_fails(tmp_path):
    """BUILD_SH extracts BuildKit's digest from its metadata file into the
    termination message, and fails the build when there is none."""
    import subprocess

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "buildctl-daemonless.sh"
    termination = tmp_path / "termination-log"
    script = BUILD_SH.replace("/dev/termination-log", str(termination))
    for metadata, ok in (
        ('{\n  "containerimage.digest": "' + DIGEST + '",\n  "image.name": "x"\n}', True),
        ('{"image.name": "x"}', False),
    ):
        fake.write_text(
            "#!/bin/sh\nwhile [ $# -gt 0 ]; do\n"
            '  if [ "$1" = --metadata-file ]; then printf \'%s\' "$META" > "$2"; fi\n'
            "  shift\ndone\n"
        )
        fake.chmod(0o755)
        termination.unlink(missing_ok=True)
        result = subprocess.run(
            ["sh", "-c", script],
            env={
                "PATH": f"{bin_dir}:/usr/bin:/bin",
                "SRC_DIR": str(tmp_path / "src"),
                "IMAGE": "reg/apps/a:b1",
                "META": metadata,
            },  # fmt: skip
            capture_output=True,
            text=True,
        )
        if ok:
            assert result.returncode == 0, result.stdout + result.stderr
            assert termination.read_text() == DIGEST
        else:
            assert result.returncode != 0
            assert "no image digest" in result.stdout
            assert not termination.exists()
