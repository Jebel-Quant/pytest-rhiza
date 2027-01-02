"""The text of a markdown document, without its fences and comments, for :mod:`pytest_rhiza._docs`.

It reads the document line by line, as Markdown does. With one pattern for each spelling of a fence,
those without a pattern were taken for text (#175, #182, #194, #202).
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence

# A line that opens a fence. A line of backticks with another backtick after them is inline
# code: a paragraph that mentions a fence does not open one. Like every block below it may be
# indented by three spaces at most; with four it is an indented code block, shown as text.
_OPENING = re.compile(r" {0,3}(?P<marker>`{3,}(?=[^`]*$)|~{3,})")

# What may hold a fence: a block quote, or a list item with its content after the bullet.
_QUOTE = re.compile(r" {0,3}> ?")
_ITEM = re.compile(r"(?P<bullet> {0,3}(?:[-*+]|\d{1,9}[.)]))(?P<gap> +|$)")
_COMMENT = re.compile(r" {0,3}<!--")

# Everything that starts a block of its own, and so cannot carry on the paragraph above it.
_BLOCK_START = re.compile(r" {0,3}(?:#{1,6}(?:[ \t]|$)|```|~~~|<!--|>|(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$))")

# The part of a line that can say what it is nested in. Tabs in it count to the next stop.
_LEADING = re.compile(r"(?:[ \t>]|[-*+](?=[ \t])|\d+[.)](?=[ \t]))+")


def _expand_tabs(line: str) -> str:
    r"""Return ``line`` with the tabs before its content written as spaces.

    Examples:
        >>> _expand_tabs("-\tcut -f\t2") == "-   cut -f\t2"
        True
    """
    leading = _LEADING.match(line)
    return line if leading is None else leading[0].expandtabs(4) + line[leading.end() :]


def _enter(line: str, containers: Sequence[int]) -> tuple[str, int]:
    """Return ``line`` without the marks of the containers it is still in, and their number.

    Args:
        line: One line of the document.
        containers: The open containers, outermost first: 0 for a block quote, and for a
            list item the width its content is indented by.

    Returns:
        The rest of the line, and how many of the containers it belongs to.

    Examples:
        >>> _enter("> - make", [0])
        ('- make', 1)
        >>> _enter("    make", [2])
        ('  make', 1)
        >>> _enter("make", [2])
        ('make', 0)
    """
    if containers:
        line = _expand_tabs(line)
    for depth, width in enumerate(containers):
        if width == 0:
            quote = _QUOTE.match(line)
            if quote is None:
                return line, depth
            line = line[quote.end() :]
        elif line.strip() and not line.startswith(" " * width):
            return line, depth
        else:
            line = line[width:]
    return line, len(containers)


def _nest(line: str, containers: list[int]) -> str:
    """Open the block quotes and list items that start on ``line``.

    Args:
        line: The line, without the marks of the containers it was already in.
        containers: The open containers; the new ones are added to it.

    Returns:
        The rest of the line.

    Examples:
        >>> containers = []
        >>> _nest("> 1. ls", containers), containers
        ('ls', [0, 3])
    """
    line = _expand_tabs(line)
    while found := _QUOTE.match(line) or _ITEM.match(line):
        width = 0
        if found.re is _ITEM:
            # Five spaces or more after the bullet are one, and then an indented code block.
            gap = len(found["gap"])
            width = len(found["bullet"]) + (gap if 1 <= gap <= 4 else 1)
        containers.append(width)
        line = line[width or found.end() :]
    return line


def _fence_length(lines: Sequence[str], marker: str, containers: Sequence[int]) -> int:
    """Return how many lines a fence takes up after the one that opens it.

    Args:
        lines: The document after the opening line.
        marker: The characters that open it. A line with only the same character, at least as
            many times, closes it.
        containers: What the fence was opened in, as for :func:`_enter`.

    Returns:
        The number of lines, the closing one included. A fence that is never closed runs to the end
        of its list item, its quote or the document, as Markdown shows it.
    """
    closing = re.compile(rf" {{0,3}}{marker}{marker[0]}*[ \t]*")
    for number, raw in enumerate(lines):
        line, depth = _enter(raw, containers)
        if depth < len(containers):
            return number
        if closing.fullmatch(line):
            return number + 1
    return len(lines)


def _comment_length(lines: Sequence[str]) -> int:
    """Return how many lines an HTML comment takes up; nothing in it is shown.

    Args:
        lines: The document from the line that opens the comment.

    Returns:
        The number of lines up to the one with ``-->``, or all of them without one.

    Examples:
        >>> _comment_length(["<!-- a", "b -->", "c"]), _comment_length(["<!-- a", "b"])
        (2, 2)
    """
    return next((number for number, line in enumerate(lines, 1) if "-->" in line), len(lines))


def _is_paragraph_text(rest: str) -> bool:
    """Return whether a line, once inside its containers, is ordinary paragraph text.

    Asked twice by :func:`text_lines`: whether the line starts a paragraph, and whether it
    carries on the one before it.

    Args:
        rest: The line without the prefixes of the containers holding it.

    Returns:
        False for a blank line and for one that starts another kind of block.
    """
    return bool(rest.strip()) and not _BLOCK_START.match(rest)


def text_lines(content: str) -> Iterator[str]:
    r"""Yield each line of a markdown document that is in no fence.

    A line comes without the marks of the lists and quotes around it. The text of an HTML
    comment is left out. An indented code block is not, and still has its four spaces.

    Args:
        content: The markdown source.

    Yields:
        The lines, in document order.

    Examples:
        >>> list(text_lines("# A\n> - b\n<!-- c -->\n```sh\nd\n```\n"))
        ['# A', 'b']
    """
    lines = content.removesuffix("\n").split("\n")
    containers: list[int] = []
    in_paragraph = False
    index = 0
    while index < len(lines):
        rest, depth = _enter(lines[index], containers)
        index += 1
        if in_paragraph and _is_paragraph_text(rest):
            yield rest  # the paragraph goes on, even where the line is not indented like it
            continue
        del containers[depth:]
        rest = _nest(rest, containers)
        in_paragraph = False
        if opening := _OPENING.match(rest):
            index += _fence_length(lines[index:], opening["marker"], containers)
        elif _COMMENT.match(rest):
            index += _comment_length(lines[index - 1 :]) - 1
        else:
            in_paragraph = _is_paragraph_text(rest)
            yield rest
