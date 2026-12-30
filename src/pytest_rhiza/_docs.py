"""Reading documentation pages and the mkdocs menu, for :mod:`pytest_rhiza.checks.test_docs`.

A site's settings decide what an anchor is called and what ends up on a page, and they cannot
all be known here. Where they matter, the doubt goes to the project: every spelling an anchor
may have is accepted, and a page completed while the site is built is not judged.

``mkdocs.yml`` is read as text, for want of a YAML parser among the dependencies.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Iterator
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
from typing import NamedTuple
from urllib.parse import unquote

from pytest_rhiza._fences import read_blocks
from pytest_rhiza._process import git

_HEADING = re.compile(r" *#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$|.*<h[1-6][^>]*>(.+?)</h[1-6]>")
_UNDERLINE = re.compile(r" {0,3}(?:=+|-+)[ \t]*$")
_NAMED = re.compile(r"\b(?:id|name)=[\"']([^\"']+)[\"']|\{[^}]*#([\w:.-]+)[^}]*\}")

_CODE = re.compile(r"(`+)(?!`).*?(?<!`)\1(?!`)")
_LINKS = (
    re.compile(r"\]\(\s*<?([^()\s<>#]*)#([^()\s<>]+)>?(?:\s[^)]*)?\)"),
    re.compile(r"^ {0,3}\[[^\]]+\]:\s*<?([^\s<>#]*)#([^\s<>]+)"),
    re.compile(r"href=[\"']([^\"'#]*)#([^\"']+)[\"']"),
)

_COMPLETED_LATER = re.compile(r"^\s*:::\s|--8<--|\{[{%]", re.MULTILINE)
"""A page of mkdocstrings, snippets or macros. Its headings exist only once the site is built."""


class Link(NamedTuple):
    """A link to a heading.

    Attributes:
        target: The page it is on, as written; empty for the page holding the link.
        anchor: The part after ``#``.
    """

    target: str
    anchor: str


def _text_lines(content: str) -> list[str]:
    """Return the lines of a page outside its fences and comments."""
    return [block for block in read_blocks(content) if isinstance(block, str)]


def _headings(lines: list[str]) -> Iterator[str]:
    """Yield the text of each heading, however it is written.

    Examples:
        >>> list(_headings(["# A #", "text", "B", "---", "<h2 align='center'>C</h2>"]))
        ['A', 'B', 'C']
    """
    for before, line in zip(["", *lines], lines, strict=False):
        if found := _HEADING.match(line):
            yield found[1] or found[2]
        elif before.strip() and _UNDERLINE.match(line):
            yield before.strip()


def _is_kept(character: str) -> bool:
    r"""Return whether GitHub keeps a character of a heading in its anchor.

    Accents and joiners written as characters of their own stay, and so does the invisible
    one that follows some emoji, although the emoji itself goes.

    Examples:
        >>> [_is_kept(character) for character in ("a", "_", "-", " ", "\N{VARIATION SELECTOR-16}", "!")]
        [True, True, True, True, True, False]
    """
    return character.isalnum() or character in "_- \u200c\u200d" or unicodedata.category(character).startswith("M")


def _slugs(heading: str) -> set[str]:
    r"""Return the anchors a heading may get.

    GitHub and the rhiza template's site keep every hyphen and accented letter;
    Python-Markdown, the default of mkdocs, joins hyphens and drops the accents. Underscores
    around a word are emphasis or part of a name, so both readings count.

    Examples:
        >>> sorted(_slugs("[Déjà](x.md) & `vu`"))
        ['deja-vu', 'déjà--vu']
        >>> sorted(_slugs("_New_ in 2 {#new}"))
        ['_new_-in-2', 'new-in-2']

        Where an emoji stood, GitHub keeps the space after it:

        >>> sorted(_slugs("\N{ROCKET} Start"))
        ['-start', 'start']
    """
    text = re.sub(r"!?\[([^\]]*)\](?:\([^)]*\)|\[[^\]]*\])", r"\1", heading)
    text = html.unescape(re.sub(r"<[^>]+>|\{[^}]*\}\s*$", "", text)).strip()
    slugs = set()
    for reading in (text, re.sub(r"(?<!\w)_+|_+(?!\w)", "", text)):
        composed = unicodedata.normalize("NFC", reading).lower()
        for kept in ("".join(filter(_is_kept, composed)), re.sub(r"[^\w\- ]", "", composed)):
            slugs |= {kept.replace(" ", "-"), kept.strip().replace(" ", "-")}
        plain = unicodedata.normalize("NFKD", reading).encode("ascii", "ignore").decode()
        slugs.add(re.sub(r"[-\s]+", "-", re.sub(r"[^\w\s-]", "", plain).strip().lower()))
    return slugs


def anchors(content: str) -> set[str]:
    r"""Return everything a link into this page may name.

    Args:
        content: The page.

    Returns:
        The anchors of its headings, and those written out in the page.

    Examples:
        A heading that comes twice gets a number the second time:

        >>> sorted(anchors("# Use\n## Use\n<a id='old'></a>\n"))
        ['old', 'use', 'use-1', 'use_1']
    """
    lines = _text_lines(content)
    found = {name for line in lines for pair in _NAMED.findall(line) for name in pair if name}
    seen: dict[str, int] = {}
    for heading in _headings(lines):
        for slug in _slugs(heading):
            count = seen.get(slug, 0)
            seen[slug] = count + 1
            found |= {f"{slug}-{count}", f"{slug}_{count}"} if count else {slug}
    return found


def _is_to_a_page(link: Link) -> bool:
    """Return whether a link names a heading of a markdown file of this project.

    Examples:
        >>> [_is_to_a_page(Link(*link)) for link in (("", "a"), ("b.md", "a"), ("/b.md", "a"), ("", "top"))]
        [True, True, False, False]
    """
    relative = not link.target or (link.target.endswith(".md") and not link.target.startswith("/"))
    return relative and ":" not in link.target + link.anchor and link.anchor != "top"


def heading_links(content: str) -> list[Link]:
    r"""Return the links from a page to a heading of this or another page of the project.

    Args:
        content: The page.

    Returns:
        The links, in order. Left out are ``#top``, which every browser knows, footnotes and
        text fragments, which have a colon, and anything that is not a relative link to a
        markdown file.

    Examples:
        >>> heading_links("[a](#b) `[c](#d)` [e](f.md#g 'h') [i](https://j.k/#l) [m](n.py#L3)\n")
        [Link(target='', anchor='b'), Link(target='f.md', anchor='g')]
    """
    links = []
    for line in _text_lines(content):
        if line.startswith("    "):
            continue  # an indented code block
        shown = _CODE.sub("", line)
        links += [Link(unquote(to), unquote(name)) for pattern in _LINKS for to, name in pattern.findall(shown)]
    return [link for link in links if _is_to_a_page(link)]


def is_completed_later(content: str) -> bool:
    """Return whether building the site adds to this page, so its headings are not all known.

    Examples:
        >>> is_completed_later("::: package.module"), is_completed_later("Write `{{ name }}`.")
        (True, False)
    """
    return any(_COMPLETED_LATER.search(_CODE.sub("", line)) for line in _text_lines(content))


class Site(NamedTuple):
    """What ``mkdocs.yml`` says about the pages.

    Attributes:
        docs: The folder holding them.
        menu: The text of ``nav:``, or None when mkdocs makes the menu itself.
        left_out: The patterns of pages that are meant to be in no menu.
    """

    docs: Path
    menu: str | None
    left_out: tuple[str, ...]


def _setting(configs: list[str], key: str) -> str | None:
    r"""Return the text of a setting, from the first file that has it.

    Examples:
        >>> _setting(["a: 1\n", "nav:\n  - b.md\n\n- c.md\nd: 2\n"], "nav")
        '\n  - b.md\n\n- c.md'
        >>> _setting(["a: 1\n"], "nav") is None
        True
    """
    pattern = re.compile(rf"^{key}:(.*(?:\n(?:[ \t#-].*)?)*)", re.MULTILINE)
    return next((found[1].rstrip() for config in configs if (found := pattern.search(config))), None)


def _scalar(value: str) -> str:
    """Return a one-line setting without its comment and quotes.

    Examples:
        >>> _scalar(" 'docs' # the pages")
        'docs'
    """
    return re.sub(r"\s#.*", "", value).strip().strip("\"'")


def _patterns(value: str | None) -> list[str]:
    r"""Return the patterns of ``not_in_nav`` or ``exclude_docs``, one per line.

    Examples:
        >>> _patterns(" |\n  # drafts\n  /drafts/\n  *.tmp.md")
        ['/drafts/', '*.tmp.md']
        >>> _patterns(None)
        []
    """
    lines = [line.strip() for line in (value or "").splitlines()]
    return [line for line in lines if line and not line.startswith(("#", "|", ">"))]


def read_site(root: Path) -> Site | None:
    """Read ``mkdocs.yml`` and the files it inherits from.

    Args:
        root: Repository root.

    Returns:
        The site, or None for a project without one.
    """
    path = next((path for name in ("mkdocs.yml", "mkdocs.yaml") if (path := root / name).is_file()), None)
    if path is None:
        return None
    configs: list[str] = []
    seen: set[Path] = set()
    while path.is_file() and path.resolve() not in seen:
        seen.add(path.resolve())
        configs.append(path.read_text(encoding="utf-8"))
        parent = _setting(configs[-1:], "INHERIT")
        if parent is None:
            break
        path = path.parent / _scalar(parent)
    return Site(
        docs=root / _scalar(_setting(configs, "docs_dir") or "docs"),
        menu=_setting(configs, "nav"),
        left_out=tuple(line for key in ("not_in_nav", "exclude_docs") for line in _patterns(_setting(configs, key))),
    )


def _matches(page: PurePosixPath, pattern: str) -> bool:
    """Return whether a pattern written as in ``.gitignore`` names a page or a folder above it.

    Examples:
        >>> page = PurePosixPath("drafts/new/a.md")
        >>> [_matches(page, pattern) for pattern in ("a.md", "/drafts/", "new/", "/new/", "a.md/", "drafts/*/a.md")]
        [True, True, True, False, False, True]
    """
    name = pattern.strip("/").removeprefix("**/")
    anchored = "/" in pattern.rstrip("/").removeprefix("**/")
    paths = [*page.parents][:-1] if pattern.endswith("/") else [page, *page.parents][:-1]
    return any(fnmatch(path.as_posix() if anchored else path.name, name) for path in paths)


def is_left_out(page: PurePosixPath, patterns: tuple[str, ...]) -> bool:
    """Return whether the last pattern that names a page leaves it out; ``!`` takes it back in.

    Examples:
        >>> [is_left_out(PurePosixPath(page), ("*.md", "!a.md")) for page in ("a.md", "b.md")]
        [False, True]
    """
    matching = [pattern for pattern in patterns if _matches(page, pattern.removeprefix("!"))]
    return bool(matching) and not matching[-1].startswith("!")


def is_in_menu(page: PurePosixPath, menu: str) -> bool:
    r"""Return whether the menu names a page, or a folder it is in.

    Naming a folder is how the plugins that build part of a menu are told about it.

    Examples:
        >>> menu = "\n  - Home: index.md\n  # - Old: old.md\n  - API: api/\n"
        >>> [is_in_menu(PurePosixPath(page), menu) for page in ("index.md", "old.md", "api/a.md", "x/index.md")]
        [True, False, True, False]
    """
    shown = "\n".join(line for line in menu.splitlines() if not line.lstrip().startswith("#"))
    names = [page.as_posix(), *(f"{folder.as_posix()}/" for folder in [*page.parents][:-1])]
    return any(re.search(rf"(?<![\w./-])(?:\./)?{re.escape(name)}(?![\w./-])", shown) for name in names)


def find_pages(root: Path, docs: Path) -> list[Path]:
    """Return the markdown pages in a folder, without what mkdocs or git leaves out.

    Args:
        root: Repository root.
        docs: The folder, below the root.

    Returns:
        The pages. Missing are hidden files, the theme's ``templates``, a ``README.md`` beside
        an ``index.md``, and files git ignores, since those were made by a build.
    """
    listed = git(root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--", str(docs))
    ignored = {root / name for name in listed.stdout.split("\0") if name}
    pages = []
    for page in sorted(docs.rglob("*.md")):
        parts = page.relative_to(docs).parts
        shadowed = page.name == "README.md" and page.with_name("index.md").is_file()
        hidden = any(part.startswith(".") for part in parts) or parts[0] == "templates"
        if not (page in ignored or shadowed or hidden):
            pages.append(page)
    return pages
