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

    @pytest.mark.parametrize("page", ["README.md", "CONTRIBUTING.md", "docs/index.md"])
    def test_a_broken_link_is_named(self, subject: Callable[..., Subject], page: str) -> None:
        """With the page it is on. A project without mkdocs is checked too."""
        files = {**SOUND, page: "[a](#gone)\n"}
        del files["mkdocs.yml"]

        result = subject(files).run("test_docs")

        assert "1 failed, 1 skipped" in result.stdout, result.stdout
        assert f"No such heading: {page} -> #gone." in result.stdout, result.stdout

    def test_a_link_to_another_page_is_followed(self, subject: Callable[..., Subject]) -> None:
        """From where the link is, not from the root."""
        result = subject({**SOUND, "docs/index.md": "[a](guide.md#gone) [b](guide.md#set-up)\n"}).run("test_docs")

        assert "No such heading: docs/index.md -> guide.md#gone." in result.stdout, result.stdout

    def test_a_page_that_does_not_exist_is_not_reported(self, subject: Callable[..., Subject]) -> None:
        """That is a link checker's job."""
        result = subject({**SOUND, "docs/index.md": "[a](gone.md#b)\n"}).run("test_docs")

        assert "2 passed" in result.stdout, result.stdout

    def test_a_page_completed_by_the_build_gives_a_warning(self, subject: Callable[..., Subject]) -> None:
        """Its headings are not in the file, so the link may well be right."""
        files = {**SOUND, "docs/guide.md": "# Guide\n\n::: demo\n", "README.md": "[a](docs/guide.md#demo.run)\n"}

        result = subject(files).run("test_docs")

        assert "2 passed" in result.stdout, result.stdout
        assert "building the site adds headings to the linked page: README.md" in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("page", "anchor"),
    [
        ("# Two  Words", "two-words"),
        ("# Q&amp;A: what?", "qa-what"),
        ("## `code_name` here ##", "code_name-here"),
        ("Title\n=====", "title"),
        ("# [Link](https://a.b) text", "link-text"),
        ("# Déjà vu", "déjà-vu"),
        ("# Déjà vu", "deja-vu"),
        ("# A & B", "a--b"),
        ("# A & B", "a-b"),
        ("# \N{ROCKET} Start", "-start"),
        ("# \N{HAMMER AND WRENCH}\N{VARIATION SELECTOR-16} Build", "\N{VARIATION SELECTOR-16}-build"),
        ("# \N{HAMMER AND WRENCH}\N{VARIATION SELECTOR-16} Build", "-build"),
        ("> ## Quoted", "quoted"),
        ("!!! note\n    ## Inside", "inside"),
        ("# Same\n# Same\n# Same", "same-2"),
        ("# Same\n# Same", "same_1"),
        ("# Any {#own-name .wide}", "own-name"),
        ('<a id="old"></a>', "old"),
        ("<a name='older'></a>", "older"),
        ("<h1 align='center'>Centred</h1>", "centred"),
    ],
)
def test_an_anchor_is_found(page: str, anchor: str) -> None:
    """In each spelling GitHub or mkdocs may give it."""
    assert anchor in anchors(page)


@pytest.mark.parametrize("page", ["```\n# a\n```", "<!--\n# a\n-->", "#a", "text a\n\n---", "text\na"])
def test_what_is_no_heading_has_no_anchor(page: str) -> None:
    """Code, comments, and ordinary text."""
    assert anchors(page) == set()


@pytest.mark.parametrize(
    ("page", "links"),
    [
        ("[a](#b)", [Link("", "b")]),
        ("[a](<c.md#b> 'title')", [Link("c.md", "b")]),
        ("[a]: ../c.md#b", [Link("../c.md", "b")]),
        ('<a href="#b">a</a>', [Link("", "b")]),
        ("[a](c%20d.md#%C3%A9)", [Link("c d.md", "é")]),
        ("- one\n    - [a](#b)", [Link("", "b")]),
        ("`[a](#b)`\n\n    [a](#b)\n\n```\n[a](#b)\n```\n", []),
        ("[a](#top) [a](#fn:1) [a](https://c.d/e.md#b) [a](/c.md#b) [a](c.py#L1) [a](c.md)", []),
    ],
)
def test_which_links_are_followed(page: str, links: list[Link]) -> None:
    """Relative ones that name a heading of a markdown file, outside code."""
    assert heading_links(page) == links


@pytest.mark.parametrize(
    ("page", "expected"),
    [("::: a.b", True), ('--8<-- "README.md"', True), ("{{ a }}", True), ("{% a %}", True), ("`{{ a }}` a: b", False)],
)
def test_which_pages_the_build_completes(page: str, expected: bool) -> None:
    """Showing the syntax as code adds nothing to the page."""
    assert is_completed_later(page) is expected


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        ("a.md", True),
        ("b c.md", True),
        ("d.md", True),
        ("e/f.md", True),
        ("g/h.md", True),
        ("f.md", False),
        ("x/a.md", False),
        ("old.md", False),
        ("a.md.md", False),
    ],
)
def test_what_the_menu_names(page: str, expected: bool) -> None:
    """A title may be missing, a path quoted, and a folder stands for its pages."""
    menu = "\n  - a.md\n  - B: 'b c.md'\n  - D: ./d.md # new\n  - E:\n    - e/f.md\n  - G: g/\n  # - old.md\n"

    assert is_in_menu(PurePosixPath(page), menu) is expected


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
