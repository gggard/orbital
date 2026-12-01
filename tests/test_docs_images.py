"""Images in the documentation resolve both on GitHub and on the docs site.

The site (mkdocs, `use_directory_urls`) serves docs/USER.md at /USER/, and
only rewrites Markdown image paths for that: a raw HTML `<img
src="images/...">` then points at /USER/images/..., which doesn't exist (the
user manual's screenshots were broken on GitHub Pages). So: Markdown image
syntax only, pointing at files that exist.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parent.parent / "docs"
PAGES = sorted(p for p in DOCS.rglob("*.md"))
MARKDOWN_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)")
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)  # examples, not images


def prose(page: Path) -> str:
    return CODE.sub("", page.read_text())


@pytest.mark.parametrize("page", PAGES, ids=lambda p: str(p.relative_to(DOCS)))
def test_no_raw_html_images(page):
    raw = [line for line in prose(page).splitlines() if "<img" in line]
    assert not raw, f"use ![alt](images/x.png), not <img>: {raw}"


@pytest.mark.parametrize("page", PAGES, ids=lambda p: str(p.relative_to(DOCS)))
def test_markdown_images_exist(page):
    for target in MARKDOWN_IMAGE.findall(prose(page)):
        if "://" in target:
            continue
        assert (page.parent / target).is_file(), f"{page.name}: {target} not found"


def test_every_image_is_used():
    """docs/images holds only pictures something shows: a page, the README or
    the landing page (docs/index.html). Unused ones piled up before (27
    were removed at once)."""
    root = DOCS.parent
    texts = [p.read_text() for p in PAGES]
    texts += [(root / "README.md").read_text(), (DOCS / "index.html").read_text()]
    used = "\n".join(texts)
    unused = [p.name for p in sorted((DOCS / "images").iterdir()) if p.name not in used]
    assert not unused, f"not shown anywhere, remove them: {unused}"
