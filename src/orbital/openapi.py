"""Committed OpenAPI snapshot, the source of the console's generated types.

`make api-types` writes the control plane's schema to ui/openapi.json and
regenerates ui/src/lib/api-schema.ts from it (openapi-typescript). Two
checks keep them in sync: tests/test_openapi_snapshot.py fails when the
API changes without regenerating, and the UI build runs
`npm run api-types:check` then `tsc`, so console code that no longer matches
the API fails to compile.

    python -m orbital.openapi     # rewrites ui/openapi.json
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

# fixed output location: the tool takes no path argument, so it can only ever
# write the snapshot the console's type generation reads
SNAPSHOT_PATH = Path(__file__).resolve().parents[2] / "ui" / "openapi.json"


def snapshot() -> dict[str, Any]:
    """The schema with the release version blanked, so version bumps don't
    churn the snapshot."""
    # importing the app builds Settings, which requires an encryption key;
    # the schema doesn't depend on it, so any valid key will do here
    if not os.environ.get("ORBITAL_SECRETS_ENCRYPTION_KEY"):
        from cryptography.fernet import Fernet

        os.environ["ORBITAL_SECRETS_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
    from .main import app

    schema = json.loads(json.dumps(app.openapi()))  # deep copy, JSON types only
    schema["info"]["version"] = ""
    return schema


def render(schema: dict[str, Any]) -> str:
    return json.dumps(schema, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    if argv:
        print("usage: python -m orbital.openapi  (writes ui/openapi.json)", file=sys.stderr)
        return 2
    SNAPSHOT_PATH.write_text(render(snapshot()))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
