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


def test_main_prints_the_tables(capsys):
    assert access.main([]) == 0
    assert capsys.readouterr().out == access.render_markdown()


def test_main_write_updates_only_the_generated_block(tmp_path, monkeypatch):
    doc = tmp_path / "ADMIN.md"
    doc.write_text(f"intro\n{access.BEGIN}\nstale\n{access.END}\noutro\n")
    monkeypatch.setattr(access, "DOC_PATH", doc)
    assert access.main(["--write"]) == 0
    text = doc.read_text()
    assert text.startswith("intro\n") and text.endswith("outro\n")
    assert "stale" not in text and "`GET /api/v1/me`" in text


def test_main_rejects_other_arguments(capsys):
    assert access.main(["--output", "/tmp/x"]) == 2
    assert "usage" in capsys.readouterr().err
