"""Subject-repository tests for ``checks/test_docs.py`` (#236)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import pytest

from pytest_rhiza._docs import (
    Link,
    anchors,
    find_pages,
    heading_links,
    is_completed_later,
    is_in_menu,
    is_left_out,
    read_site,
)

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from pathlib import Path

    from conftest import Subject

MENU = "docs_dir: docs\nnav:\n  - Home: index.md\n  - Guide: guide.md\n"

SOUND = {
    "mkdocs.yml": MENU,
    "README.md": "# Demo\n\nSee [the guide](docs/guide.md#set-up).\n",
    "docs/index.md": "# Home\n",
    "docs/guide.md": "# Guide\n\n[Below](#set-up)\n\n## Set up\n",
}


class TestTheMenu:
    """Every page is in ``nav``, or left out on purpose."""

    def test_a_complete_menu_passes(self, subject: Callable[..., Subject]) -> None:
        """Both checks run, neither skips."""
        result = subject(SOUND).run("test_docs", args=("--rhiza-strict",))

        assert result.returncode == 0, result.stdout + result.stderr
        assert "2 passed" in result.stdout, result.stdout

    def test_a_missing_page_is_named(self, subject: Callable[..., Subject]) -> None:
        """By the path to write in the menu."""
        result = subject({**SOUND, "docs/api/lost.md": "# Lost\n"}).run("test_docs")

        assert "1 failed, 1 passed" in result.stdout, result.stdout
        assert "no reader finds them: api/lost.md." in result.stdout, result.stdout

    def test_a_page_left_out_on_purpose_passes(self, subject: Callable[..., Subject]) -> None:
        """The setting mkdocs has for it, in the file inherited from."""
        files = {
            **SOUND,
            "mkdocs.yml": f"INHERIT: docs/base.yml\n{MENU}",
            "docs/base.yml": "nav:\n  - index.md\nnot_in_nav: |\n  /plans/\n",
            "docs/plans/one.md": "# One\n",
        }

        result = subject(files).run("test_docs")

        assert "2 passed" in result.stdout, result.stdout

    def test_a_page_from_the_template_is_left_out_and_counted(self, subject: Callable[..., Subject]) -> None:
        """The project cannot remove it."""
        files = {**SOUND, "docs/rhiza.md": "# Rhiza\n", ".rhiza/template.lock": "files:\n- docs/rhiza.md\n"}

        result = subject(files).run("test_docs")

        assert "2 passed" in result.stdout, result.stdout
        assert "1 of 3 files not checked" in result.stdout, result.stdout

    @pytest.mark.parametrize(
        ("files", "reason"),
        [
            ({}, "no mkdocs.yml"),
            ({"mkdocs.yml": "site_name: Demo\n", "docs/a.md": "# A\n"}, "mkdocs.yml has no nav"),
            ({"mkdocs.yml": MENU}, "no pages of the project's own"),
        ],
    )
    def test_nothing_to_check_skips(self, subject: Callable[..., Subject], files: dict[str, str], reason: str) -> None:
        """Not applicable, so strict mode leaves it alone."""
        result = subject(files).run("test_docs", args=("--rhiza-strict",))

        assert result.returncode == 0, result.stdout
        assert "2 skipped" in result.stdout, result.stdout
        assert reason in result.stdout, result.stdout
        assert "no page links to a heading" in result.stdout, result.stdout


class TestTheLinks:
    """Every link to a heading finds it."""

    def test_broken_links_are_named(self, subject: Callable[..., Subject]) -> None:
        """With the page they are on. A project without mkdocs is checked too."""
        pages = ("README.md", "CONTRIBUTING.md", "docs/index.md")
        files = {**SOUND, **dict.fromkeys(pages, "[a](#gone)\n")}
        del files["mkdocs.yml"]

        result = subject(files).run("test_docs")

        assert "1 failed, 1 skipped" in result.stdout, result.stdout
        assert all(f"{page} -> #gone" in result.stdout for page in pages), result.stdout

    def test_a_link_to_another_page_is_followed(self, subject: Callable[..., Subject]) -> None:
        """From where the link is. That the page exists is a link checker's job."""
        links = "[a](guide.md#gone) [b](guide.md#set-up) [c](missing.md#b)\n"
        result = subject({**SOUND, "docs/index.md": links}).run("test_docs")

        assert "No such heading: docs/index.md -> guide.md#gone." in result.stdout, result.stdout

    def test_a_page_completed_by_the_build_gives_a_warning(self, subject: Callable[..., Subject]) -> None:
        """Its headings are not in the file, so the link may well be right."""
        files = {**SOUND, "docs/guide.md": "# Guide\n\n::: demo\n", "README.md": "[a](docs/guide.md#demo.run)\n"}

        result = subject(files).run("test_docs")

        assert "2 passed" in result.stdout, result.stdout
        assert "building the site adds headings to the linked page: README.md" in result.stdout, result.stdout


def test_every_spelling_of_an_anchor_is_found() -> None:
    """Both GitHub's and mkdocs's, where they differ."""
    hammer = "\N{HAMMER AND WRENCH}\N{VARIATION SELECTOR-16}"
    headings = {
        "# Two  Words": ["two-words"],
        "# Q&amp;A: what?": ["qa-what"],
        "## `code_name` here ##": ["code_name-here"],
        "Title\n=====": ["title"],
        "# [Link](https://a.b) text": ["link-text"],
        "# Déjà vu": ["déjà-vu", "deja-vu"],
        "# A & B": ["a--b", "a-b"],
        "# \N{ROCKET} Start": ["-start"],
        f"# {hammer} Build": ["\N{VARIATION SELECTOR-16}-build", "-build"],
        "> ## Quoted": ["quoted"],
        "!!! note\n    ## Inside": ["inside"],
        "# Same\n# Same\n# Same": ["same-2", "same_1"],
        "# Any {#own-name .wide}": ["own-name"],
        '<a id="old"></a>': ["old"],
        "<a name='older'></a>": ["older"],
        "<h1 align='center'>Centred</h1>": ["centred"],
    }

    found = anchors("\n\n".join(headings))

    assert {anchor for names in headings.values() for anchor in names} <= found


@pytest.mark.parametrize("page", ["```\n# a\n```\n\n<!--\n# a\n-->", "#a", "text a\n\n---", "text\na"])
def test_what_is_no_heading_has_no_anchor(page: str) -> None:
    """Code, comments, and ordinary text."""
    assert anchors(page) == set()


def test_which_links_are_followed() -> None:
    """Relative ones that name a heading of a markdown file, outside code."""
    followed = {
        "[a](#b)": Link("", "b"),
        "[a](<c.md#b> 'title')": Link("c.md", "b"),
        "[a]: ../c.md#b": Link("../c.md", "b"),
        '<a href="#d">a</a>': Link("", "d"),
        "[a](c%20d.md#%C3%A9)": Link("c d.md", "é"),
        "- one\n    - [a](#e)": Link("", "e"),
    }
    others = [
        "`[a](#b)`\n\n    [a](#b)\n\n```\n[a](#b)\n```\n",
        "[a](#top) [a](#fn:1) [a](https://c.d/e.md#b) [a](/c.md#b) [a](c.py#L1) [a](c.md)",
    ]

    assert sorted(heading_links("\n\n".join(followed))) == sorted(followed.values())
    assert [heading_links(page) for page in others] == [[], []]


def test_which_pages_the_build_completes() -> None:
    """Showing the syntax as code adds nothing to the page."""
    assert all(is_completed_later(page) for page in ("::: a.b", '--8<-- "README.md"', "{{ a }}", "{% a %}"))
    assert not is_completed_later("`{{ a }}` a: b")


def test_what_the_menu_names() -> None:
    """A title may be missing, a path quoted, and a folder stands for its pages."""
    menu = "\n  - a.md\n  - B: 'b c.md'\n  - D: ./d.md # new\n  - E:\n    - e/f.md\n  - G: g/\n  # - old.md\n"
    named = ["a.md", "b c.md", "d.md", "e/f.md", "g/h.md"]
    others = ["f.md", "x/a.md", "old.md", "a.md.md"]

    assert [page for page in [*named, *others] if is_in_menu(PurePosixPath(page), menu)] == named


def test_the_last_pattern_decides() -> None:
    """As in ``.gitignore``, and a page no pattern names is not left out."""
    assert is_left_out(PurePosixPath("a/b.md"), ("!b.md", "a/"))
    assert not is_left_out(PurePosixPath("a/b.md"), ("a/", "!b.md"))
    assert not is_left_out(PurePosixPath("b.md"), ("a/",))


def test_settings_come_from_the_nearest_file(tmp_path: Path) -> None:
    """Two files that inherit from each other end the search, and so does a missing one."""
    (tmp_path / "mkdocs.yaml").write_text('INHERIT: "base.yml" # shared\ndocs_dir: pages\n', encoding="utf-8")
    base = tmp_path / "base.yml"

    base.write_text("INHERIT: mkdocs.yaml\ndocs_dir: docs\nexclude_docs: |\n  a.md\n", encoding="utf-8")
    looped = read_site(tmp_path)
    base.unlink()
    alone = read_site(tmp_path)

    assert looped == (tmp_path / "pages", None, ("a.md",))
    assert alone == (tmp_path / "pages", None, ())


def test_which_files_are_pages(subject: Callable[..., Subject]) -> None:
    """Not those mkdocs leaves out, nor those a build wrote."""
    pages = ["docs/a/README.md", "docs/index.md", "docs/new.md", "docs/sub/templates/b.md"]
    others = ["docs/README.md", "docs/.hidden/c.md", "docs/templates/d.md", "docs/built/e.md", "docs/f.txt"]
    repo = subject({**dict.fromkeys([*pages, *others], "# A\n"), ".gitignore": "built/\n"})

    assert [page.relative_to(repo.path).as_posix() for page in find_pages(repo.path, repo.path / "docs")] == pages


def test_pages_are_found_without_git(tmp_path: Path) -> None:
    """Then nothing says which files a build wrote."""
    (tmp_path / "a.md").touch()

    assert find_pages(tmp_path, tmp_path) == [tmp_path / "a.md"]
