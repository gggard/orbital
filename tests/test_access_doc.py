"""docs/ADMIN.md's permission tables must match the access policy they are
generated from (src/orbital/access.py)."""

import pytest

from orbital import access


def test_admin_doc_tables_are_current():
    document = access.DOC_PATH.read_text()
    assert access.splice(document, access.render_markdown()) == document, (
        "docs/ADMIN.md's API permission tables are stale: run `make access-doc`"
    )


def test_rendered_tables_list_every_operation():
    rendered = access.render_markdown()
    for method, path in access.POLICY:
        assert f"`{method} {path}`" in rendered


def test_splice_requires_markers():
    with pytest.raises(ValueError):
        access.splice("no markers here", "x")
