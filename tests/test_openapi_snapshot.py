"""The committed ui/openapi.json must match the API, so the console's
generated types (ui/src/lib/api-schema.ts) track every API change."""

import json
from pathlib import Path

from orbital import openapi
from orbital.openapi import render, snapshot

SNAPSHOT = Path(__file__).resolve().parent.parent / "ui" / "openapi.json"


def test_ui_openapi_snapshot_is_current():
    expected = render(snapshot())
    committed = SNAPSHOT.read_text() if SNAPSHOT.exists() else ""
    assert committed == expected, (
        "the API schema changed: run `make api-types` and commit ui/openapi.json and "
        "ui/src/lib/api-schema.ts (then fix any console code that no longer compiles)"
    )


def test_snapshot_is_version_independent():
    assert json.loads(render(snapshot()))["info"]["version"] == ""


def test_snapshot_path_is_the_committed_file():
    assert openapi.SNAPSHOT_PATH == SNAPSHOT


def test_main_writes_the_snapshot(tmp_path, monkeypatch):
    target = tmp_path / "openapi.json"
    monkeypatch.setattr(openapi, "SNAPSHOT_PATH", target)
    assert openapi.main([]) == 0
    assert target.read_text() == render(snapshot())


def test_main_takes_no_arguments(capsys):
    assert openapi.main(["somewhere/else.json"]) == 2
    assert "usage" in capsys.readouterr().err


def test_snapshot_works_without_an_encryption_key(monkeypatch):
    """`make api-types` must run on a dev machine with no ORBITAL_* env."""
    monkeypatch.delenv("ORBITAL_SECRETS_ENCRYPTION_KEY", raising=False)
    assert snapshot()["info"]["title"] == "orbital"
