"""Subject-repository tests for ``checks/test_docs.py`` (#236)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path, PurePosixPath

from conftest import Subject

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
from pytest_rhiza._markdown import text_lines

MENU = "docs_dir: docs\nnav:\n  - Home: index.md\n  - Guide: guide.md\n"

SOUND = {
    "mkdocs.yml": MENU,
    "README.md": "# Demo\n\nSee [the guide](docs/guide.md#set-up).\n",
    "docs/index.md": "# Home\n",
    "docs/guide.md": "# Guide\n\n[Below](#set-up)\n\n## Set up\n",
}


def test_a_complete_menu_passes(subject: Callable[..., Subject]) -> None:
    """Both checks run, neither skips."""
    subject(SOUND).passes("test_docs", "2 passed", args=("--rhiza-strict",))


def test_a_page_may_be_left_out(subject: Callable[..., Subject]) -> None:
    """With mkdocs's own setting, here in the file inherited from, or since it is the template's."""
    files = {
        **SOUND,
        "mkdocs.yml": f"INHERIT: docs/base.yml\n{MENU}",
        "docs/base.yml": "nav:\n  - index.md\nnot_in_nav: |\n  /plans/\n",
        "docs/plans/one.md": "# One\n",
        "docs/rhiza.md": "# Rhiza\n",
        ".rhiza/template.lock": "files:\n- docs/rhiza.md\n",
    }

    subject(files).passes("test_docs", "2 passed", "1 of 4 files not checked")


def test_nothing_to_check_skips(subject: Callable[..., Subject]) -> None:
    """Not applicable, so strict mode leaves it alone."""
    for files, reason in (
        ({}, "no mkdocs.yml"),
        ({"mkdocs.yml": "site_name: Demo\n", "docs/a.md": "# A\n"}, "mkdocs.yml has no nav"),
        ({"mkdocs.yml": MENU, "docs/a.txt": ""}, "no pages of the project's own"),
    ):
        said = ("2 skipped", reason, "no page links to a heading")
        subject(files).passes("test_docs", *said, args=("--rhiza-strict",))


def test_a_missing_folder_for_the_pages_is_unmeasured(subject: Callable[..., Subject]) -> None:
    """Strict mode fails both checks. Otherwise it is a warning, and the README is still read (#291)."""
    said = "the folder for the pages in mkdocs.yml does not exist: "
    files = {**SOUND, "mkdocs.yml": MENU.replace("docs_dir: docs", "docs_dir: dosc")}

    output = subject(files).fails("test_docs", "2 errors", args=("--rhiza-strict",))
    assert output.count(said) >= 2, output
    subject(files).passes("test_docs", said, "1 passed, 1 skipped")
    subject({**files, "README.md": "[a](#gone)\n"}).fails("test_docs", "README.md -> #gone")


def test_what_is_wrong_is_named(subject: Callable[..., Subject]) -> None:
    """A page missing in the menu, and links. That a page exists is a link checker's job."""
    files = {
        **SOUND,
        "README.md": "[a](#gone)\n",
        "CONTRIBUTING.md": "[a](#gone)\n",
        "docs/index.md": "[a](guide.md#gone) [b](guide.md#set-up) [c](missing.md#b)\n",
        "docs/api/lost.md": "# Lost\n",
    }
    links = [f"{page}#gone" for page in ("README.md -> ", "CONTRIBUTING.md -> ", "docs/index.md -> guide.md")]

    output = subject(files).fails("test_docs", "2 failed", "no reader finds them: api/lost.md.", *links)

    assert "missing.md" not in output


def test_a_page_completed_by_the_build_gives_a_warning(subject: Callable[..., Subject]) -> None:
    """Its headings are not in the file, so the link may well be right."""
    files = {**SOUND, "docs/guide.md": "# Guide\n\n::: demo\n", "README.md": "[a](docs/guide.md#demo.run)\n"}

    subject(files).passes("test_docs", "2 passed", "building the site adds headings to the linked page: README.md")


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
    # Code, comments and ordinary text are no headings.
    assert not any(map(anchors, ["```\n# a\n```\n\n<!--\n# a\n-->", "#a", "text a\n\n---", "text\na"]))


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


def test_which_files_are_pages(subject: Callable[..., Subject], tmp_path: Path) -> None:
    """Not those mkdocs leaves out, nor those a build wrote, which only git knows."""
    pages = ["docs/a/README.md", "docs/index.md", "docs/new.md", "docs/sub/templates/b.md"]
    others = ["docs/README.md", "docs/.hidden/c.md", "docs/templates/d.md", "docs/built/e.md", "docs/f.txt"]
    repo = subject({**dict.fromkeys([*pages, *others], "# A\n"), ".gitignore": "built/\n"})

    assert [page.relative_to(repo.path).as_posix() for page in find_pages(repo.path, repo.path / "docs")] == pages

    (tmp_path / "a.md").touch()
    assert find_pages(tmp_path, tmp_path) == [tmp_path / "a.md"]


def test_every_spelling_of_a_fence_hides_what_is_in_it() -> None:
    """All in one document, and each with its own content, so one that is missed is named."""
    spellings = [
        "```bash\nls\n```",
        "``` bash title=x\nls\n```",
        "````\nls\n````",
        "```bash\nls\n`````",
        "~~~ bash\nls\n~~~",
        "  ```bash\n  ls\n  ```",
        "<!-- a comment -->\n```bash\nls\n```",
        "- ```bash\n  ls\n  ```",
        "- ```bash\n  ls\nprose",
        "-\t```bash\n\tls\n\t```",
        "text\n-\t```bash\n\tls",
        "-\n  ```bash\n  ls\n  ```",
        "- item\n\n  1. nested\n\n     ```bash\n     ls\n     ```",
        "- a paragraph\ngoing on\n  ```bash\n  ls\n  ```",
        "10. a paragraph\ngoing on\n    ```bash\n    ls\n    ```",
        "> ```bash\n> ls\n> ```",
        "> ```bash\n> ls",
        "<!--\nls\n-->",
        "- <!-- a\n  ls\n  -->",
    ]
    doc = "\n\nText.\n\n".join(text.replace("ls", f"ls {number}") for number, text in enumerate(spellings))

    lines = list(text_lines(doc))

    assert [line for line in lines if "ls" in line] == []
    assert lines.count("Text.") == len(spellings) - 1


def test_what_is_no_fence_hides_nothing() -> None:
    """A mention of one, too few characters, or an indented code block, which still has its spaces."""
    for doc in ("Write ```bash in prose.\nls\n", "```bash` is inline code\nls\n", "``bash\nls\n``\n"):
        assert "ls" in list(text_lines(doc)), doc
    assert list(text_lines("    ```bash\n    ls\n")) == ["    ```bash", "    ls"]


def test_only_a_line_of_the_marker_alone_closes_a_fence() -> None:
    """Fewer characters, the other character, or text after them are content (#182)."""
    assert list(text_lines("````bash\n```\n~~~~\n```` x\n````\nafter\n")) == ["after"]
    assert list(text_lines("```text\n~~~bash\n```\nafter\n")) == ["after"]
    # One that is never closed runs to the end.
    assert list(text_lines("before\n```text\nafter\n")) == ["before"]
