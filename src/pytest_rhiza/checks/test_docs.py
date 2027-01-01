"""Tests for the documentation pages, whatever the project is written in.

Both rules are about something a reader notices and a build does not: a page that no menu
leads to, and a link that opens the right page at the wrong place, because the heading it
names was reworded.

Based on tests ``rhiza-task`` wrote for its own pages (#236). Collected by name:
``pytest --pyargs pytest_rhiza.checks.test_docs``.

Pages the rhiza template owns are left out, since a project cannot fix those. A page that is
meant to be in no menu is named in mkdocs's own ``not_in_nav`` setting.
"""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

import pytest

from pytest_rhiza._docs import (
    Link,
    Site,
    anchors,
    find_pages,
    heading_links,
    is_completed_later,
    is_in_menu,
    is_left_out,
    read_site,
)
from pytest_rhiza._findings import Places
from pytest_rhiza._notices import notice
from pytest_rhiza._skips import strict_requested, unmeasured
from pytest_rhiza._template import own_files


@pytest.fixture
def site(root: Path, pytestconfig: pytest.Config) -> Site | None:
    """Return what ``mkdocs.yml`` says, and say when the folder it names for the pages is missing.

    No page would be read then, under a passing check (#291). Without strict mode the README and
    the contributing guide are still judged, with a warning.
    """
    found = read_site(root)
    if found is not None and not found.docs.is_dir():
        said = f"the folder for the pages in mkdocs.yml does not exist: {found.docs}"
        if strict_requested(bool(pytestconfig.getoption("rhiza_strict")), os.environ):
            unmeasured(said)
        notice(said)
    return found


def test_every_page_is_in_the_menu(root: Path, site: Site | None) -> None:
    """A page missing from ``nav`` is built and published, and nobody finds it."""
    if site is None:
        pytest.skip("no mkdocs.yml")
    if site.menu is None:
        pytest.skip("mkdocs.yml has no nav, so mkdocs puts every page in the menu")
    pages = own_files(root, find_pages(root, site.docs))
    if not pages:
        pytest.skip("no pages of the project's own")

    names = [PurePosixPath(page.relative_to(site.docs).as_posix()) for page in pages]
    missing = [str(page) for page in names if not is_in_menu(page, site.menu) and not is_left_out(page, site.left_out)]
    assert not missing, Places(
        "Not in the menu, so no reader finds them: ",
        missing,
        ". Add each to `nav` in mkdocs.yml. One that is meant to be in no menu belongs under `not_in_nav` there.",
    )


def _wrong_links(root: Path, links: list[tuple[Path, Link]]) -> tuple[list[str], list[str]]:
    """Return the links whose heading is missing, and those to a page that the build adds headings to."""
    broken: list[str] = []
    unknown: list[str] = []
    for page, link in links:
        target = page.parent / link.target if link.target else page
        content = target.read_text(encoding="utf-8") if target.is_file() else None
        if content is None or link.anchor in anchors(content):
            continue
        name = f"{page.relative_to(root).as_posix()} -> {link.target}#{link.anchor}"
        (unknown if is_completed_later(content) else broken).append(name)
    return broken, unknown


def test_every_link_to_a_heading_finds_it(root: Path, site: Site | None) -> None:
    """In the README, the contributing guide and every page of the documentation.

    Whether the linked page exists is left to a link checker.
    """
    guides = [path for name in ("README.md", "CONTRIBUTING.md") if (path := root / name).is_file()]
    pages = own_files(root, [*guides, *find_pages(root, site.docs if site else root / "docs")])
    links = [(page, link) for page in pages for link in heading_links(page.read_text(encoding="utf-8"))]
    if not links:
        pytest.skip("no page links to a heading")

    broken, unknown = _wrong_links(root, links)
    if unknown:
        notice(f"not checked, because building the site adds headings to the linked page: {', '.join(unknown)}")
    assert not broken, Places(
        "No such heading: ",
        broken,
        ". It was probably reworded: link to the anchor of the new "
        'heading, or keep the old one with `<a id="..."></a>` above it.',
    )
