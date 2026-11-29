"""The committed ui/openapi.json must match the API, so the console's
generated types (ui/src/lib/api-schema.ts) track every API change."""

import json
from pathlib import Path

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
