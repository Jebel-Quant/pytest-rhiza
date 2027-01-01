"""Markdown fence parsing shared by the two README checks.

**Why this module exists.** Upstream, ``SKIP_FLAG`` and ``_should_skip`` are duplicated
between ``core``'s ``test_readme.py`` and the ``tests`` bundle's
``test_readme_validation.py``, and both files say why::

    Bundles are copied independently — a Rust project receives this file and not the
    other — so a shared helper would need a third home that both bundles ship, which is
    a worse trade for four lines.

One distribution *is* that third home, so the trade reverses. The duplication also had a
second cost that is easy to miss: the ``TestSkipFlag`` classes exercising these helpers
shipped into every consumer repository, where they tested template code against itself.
They now live in this package's own suite instead.

The flag keeps its upstream name so the ported checks read as a move.

**The pycon fence is the convention; python + result is legacy.** A runnable README
example is written as a ```pycon fence holding a doctest transcript — ``>>>`` and ``...``
prompts with the expected output inline, underneath the statement that produces it. The
older shape, a ```python fence whose stdout is diffed against a separate ```result fence,
kept the code and its output apart, so a reader had to match them up by eye and the check
could only report a drift as "line N of all the results merged". A transcript keeps each
output next to its cause, and doctest names the exact example that disagreed. Both shapes
are still parsed here: consumer repositories migrate on their own schedule, and one that
has not must not go red because this package moved first.
"""

from __future__ import annotations

import doctest
import functools
import re
import shutil
import subprocess  # nosec B404
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import NamedTuple

from pytest_rhiza._process import GIT, inspect_timeout

# The labels each kind of fence is written with, in lower case; a README may capitalise them.
#
# `shell-session` and `shellsession` are absent on purpose: they hold a transcript with its
# output, not a script (#175).
SHELL_LABELS = ("bash", "sh", "shell")

# Doctest transcripts — the convention for a runnable README example. A list of their own
# because the two Python kinds are *judged* differently: a pycon body is a doctest, a python
# body is a script.
PYCON_LABELS = ("pycon",)

# Legacy: scripts whose stdout is diffed against the `result` fences. Still collected so a
# consumer that has not migrated to `pycon` keeps its coverage.
PYTHON_LABELS = ("python", "python3")
RESULT_LABELS = ("result",)

# A line that opens a fence. A line of backticks with another backtick after them is inline
# code: a paragraph that mentions a fence does not open one. Like every block below it may be
# indented by three spaces at most; with four it is an indented code block, shown as text.
_OPENING = re.compile(r"(?P<indent> {0,3})(?P<marker>`{3,}(?=[^`]*$)|~{3,})[ \t]*(?P<label>[\w-]*)(?P<flags>.*)$")

# What may hold a fence: a block quote, or a list item with its content after the bullet.
_QUOTE = re.compile(r" {0,3}> ?")
_ITEM = re.compile(r"(?P<bullet> {0,3}(?:[-*+]|\d{1,9}[.)]))(?P<gap> +|$)")
_COMMENT = re.compile(r" {0,3}<!--")

# Everything that starts a block of its own, and so cannot carry on the paragraph above it.
_BLOCK_START = re.compile(r" {0,3}(?:#{1,6}(?:[ \t]|$)|```|~~~|<!--|>|(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$))")

# The part of a line that can say what it is nested in. Tabs in it count to the next stop.
_LEADING = re.compile(r"(?:[ \t>]|[-*+](?=[ \t])|\d+[.)](?=[ \t]))+")


class Fence(NamedTuple):
    """One fence of a markdown document, whichever character it is written with.

    Attributes:
        label: The language on the opening line, in lower case.
        flags: Text following the language on the opening line.
        body: The fence body, without the indentation of the list or quote around it.
        line: Zero-based line of the document on which the body starts.
    """

    label: str
    flags: str
    body: str
    line: int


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


def _fence_body(lines: Sequence[str], opening: re.Match[str], containers: Sequence[int]) -> tuple[list[str], int]:
    """Return the body of a fence, and how many lines it takes up.

    Args:
        lines: The document after the opening line.
        opening: The :data:`_OPENING` match. The fence is closed by a line holding only the
            same character, at least as many times.
        containers: What the fence was opened in, as for :func:`_enter`.

    Returns:
        The body, without the indentation that places it in its container, and the number of
        lines read, the closing one included. A fence that is never closed runs to the end
        of its list item, its quote or the document, as Markdown shows it.
    """
    marker = opening["marker"]
    closing = re.compile(rf" {{0,3}}{marker}{marker[0]}*[ \t]*")
    indent = re.compile(rf" {{0,{len(opening['indent'])}}}")
    body: list[str] = []
    for raw in lines:
        line, depth = _enter(raw, containers)
        if depth < len(containers):
            break
        if closing.fullmatch(line):
            return body, len(body) + 1
        body.append(indent.sub("", line, count=1))
    return body, len(body)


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

    Asked twice by :func:`read_blocks`: whether the line starts a paragraph, and whether it
    carries on the one before it.

    Args:
        rest: The line without the prefixes of the containers holding it.

    Returns:
        False for a blank line and for one that starts another kind of block.
    """
    return bool(rest.strip()) and not _BLOCK_START.match(rest)


def find_fences(content: str, labels: Sequence[str]) -> Iterator[Fence]:
    r"""Yield the fences written with one of ``labels``, in document order.

    This reads the document line by line, as Markdown does. One pattern per spelling came
    before it, and every spelling without a pattern went unchecked in silence: ``sh`` (#175),
    ``~~~`` (#182), then a space or a capital in the label and an unclosed fence (#194).

    A fence inside another is that fence's text, so a script writing markdown is not read
    twice. One in an indented code block or an HTML comment is not a fence either (#202).

    Args:
        content: The markdown source.
        labels: The languages wanted, in lower case.

    Yields:
        Each fence.

    Examples:
        >>> doc = "~~~bash +RHIZA_SKIP\na\n~~~\n``` Bash\nb\n```\n~~~~sh\n~~~\n~~~~\n"
        >>> for fence in find_fences(doc, SHELL_LABELS):
        ...     print(fence)
        Fence(label='bash', flags=' +RHIZA_SKIP', body='a\n', line=1)
        Fence(label='bash', flags='', body='b\n', line=4)
        Fence(label='sh', flags='', body='~~~\n', line=7)

        A list item or a block quote may hold one, and its end closes a fence left open. The
        indentation that places the fence there is not part of the body:

        >>> [f.body for f in find_fences("- ```sh\n  a\n\nprose\n\n> ```sh\n> b\nprose\n", SHELL_LABELS)]
        ['a\n\n', 'b\n']
    """
    for block in read_blocks(content):
        if isinstance(block, Fence) and block.label in labels:
            yield block


def read_blocks(content: str) -> Iterator[Fence | str]:
    r"""Yield everything a markdown document shows: its fences, and each line outside them.

    A line comes without the marks of the lists and quotes around it. The text of an HTML
    comment is left out. An indented code block is not, and still has its four spaces.

    Args:
        content: The markdown source.

    Yields:
        A :class:`Fence`, or one line of text, in document order.

    Examples:
        >>> list(read_blocks("# A\n> - b\n<!-- c -->\n```sh\nd\n```\n"))
        ['# A', 'b', Fence(label='sh', flags='', body='d\n', line=4)]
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
            body, length = _fence_body(lines[index:], opening, containers)
            yield Fence(opening["label"].lower(), opening["flags"], "".join(f"{line}\n" for line in body), index)
            index += length
        elif _COMMENT.match(rest):
            index += _comment_length(lines[index - 1 :]) - 1
        else:
            in_paragraph = _is_paragraph_text(rest)
            yield rest


# Bash executable used for syntax checking; `bash -n` parses without executing.
#
# Resolved through PATH, as `_process.GIT` is, and never left as a bare name. On Windows,
# `CreateProcess` searches System32 *before* PATH, so a bare "bash" reaches
# `C:\Windows\System32\bash.exe`, the WSL launcher, even when a working Git Bash is first
# on PATH. With no WSL distribution installed that launcher cannot parse anything, so the
# README check measured nothing on every Windows machine, and `--rhiza-strict` made that
# red on the Windows leg of the `wheel` job (#143). `shutil.which` honours PATH order,
# which is the order the consumer chose.
BASH = shutil.which("bash") or "bash"

# A snippet that is unambiguously valid bash: `:` is the no-op builtin. Used to probe
# the toolchain rather than the README.
_PROBE = ":\n"

# Flag marking a fence as intentionally excluded. Usage: add it after the language
# identifier on the opening fence line, e.g. ```bash +RHIZA_SKIP
SKIP_FLAG = "+RHIZA_SKIP"

# A line that *starts* with one of these is drawn, not typed: the fence is a directory tree
# rather than runnable shell. Anchored to the line start because a command may print such a
# character, and matching it anywhere exempted that whole fence from parsing (#167).
TREE_LINE = re.compile(r"^[ \t]*(?:├──|└──|│)", re.MULTILINE)


def should_skip(flags: str) -> bool:
    """Return True if the fence flags string contains the +RHIZA_SKIP marker.

    Args:
        flags: Text following the language identifier on the opening fence line.

    Returns:
        True when the block is intentionally excluded.

    Examples:
        >>> should_skip(" +RHIZA_SKIP")
        True
        >>> should_skip("other-flag")
        False
    """
    return SKIP_FLAG in flags


def _holds_a_command(code: str) -> bool:
    r"""Report whether a fence holds anything besides blank lines and comments.

    Args:
        code: The fence body.

    Returns:
        True when at least one non-comment, non-blank line is present.

    Examples:
        >>> _holds_a_command("make test\n")
        True
        >>> _holds_a_command("# just explaining\n#\n\n")
        False
        >>> _holds_a_command("")
        False

        An inline comment does not make the line a comment:

        >>> _holds_a_command("make test  # runs the suite")
        True
    """
    lines = [line.strip() for line in code.split("\n") if line.strip()]
    return any(not line.startswith("#") for line in lines)


def skip_reason(flags: str, code: str) -> str | None:
    r"""Return why a bash fence needs no parsing, or None when it should be parsed.

    The three exclusions are each here for a different reason, which is why this returns
    the reason rather than a bool: the caller logs it, and "skipped 4 of 6 fences" with
    no explanation is the kind of green that hides a mistake.

    Args:
        flags: Text following the language identifier on the opening fence line.
        code: The fence body.

    Returns:
        A short phrase naming the exclusion, or None to parse the fence.

    Examples:
        >>> skip_reason("", "make test") is None
        True
        >>> skip_reason(" +RHIZA_SKIP", "make test")
        '+RHIZA_SKIP flag'

        A directory tree is prose drawn with box characters, not shell:

        >>> skip_reason("", "src/\n\u251c\u2500\u2500 pytest_rhiza/")
        'directory tree representation'

        A command that prints one of those characters is still shell:

        >>> skip_reason("", 'echo "\u2502"') is None
        True

        A comment-only fence has nothing to parse and no way to be wrong:

        >>> skip_reason("", "# see the Makefile")
        'only comments'

        Order matters where a fence qualifies twice — the flag is the author's explicit
        instruction, so it is reported ahead of anything inferred:

        >>> skip_reason(" +RHIZA_SKIP", "# see the Makefile")
        '+RHIZA_SKIP flag'
    """
    if should_skip(flags):
        return f"{SKIP_FLAG} flag"
    if TREE_LINE.search(code):
        return "directory tree representation"
    if not _holds_a_command(code):
        return "only comments"
    return None


def classify_bash_blocks(content: str) -> list[tuple[int, str, str | None]]:
    r"""Return every ``bash``, ``sh`` or ``shell`` fence in a document, with its exclusion verdict.

    Args:
        content: The markdown source.

    Returns:
        One ``(index, code, skip_reason)`` triple per fence, in document order. The index
        is the fence's position among *all* such fences, so a failure message names the
        same block a reader counting fences would.

    Examples:
        >>> doc = "```bash\nmake test\n```\n\n```bash +RHIZA_SKIP\nrm -rf /\n```\n"
        >>> [(i, reason) for i, _code, reason in classify_bash_blocks(doc)]
        [(0, None), (1, '+RHIZA_SKIP flag')]

        ``sh`` and ``shell`` are parsed alike; a session transcript is not a script:

        >>> doc = "```sh\nls\n```\n```shell +RHIZA_SKIP\nx\n```\n```shell-session\n$ ls\na (b\n```\n"
        >>> classify_bash_blocks(doc)
        [(0, 'ls\n', None), (1, 'x\n', '+RHIZA_SKIP flag')]

        A document with no bash fences is empty rather than an error — a Rust project's
        README may legitimately have none:

        >>> classify_bash_blocks("# Title\n")
        []
    """
    fences = find_fences(content, SHELL_LABELS)
    return [(index, fence.body, skip_reason(fence.flags, fence.body)) for index, fence in enumerate(fences)]


def _git_bash() -> list[str]:
    r"""Return the ``bash`` shipped with the git in use, if it ships one.

    Git for Windows does, but its default installation puts only ``<Git>\cmd`` on the PATH,
    where ``git`` is and ``bash`` is not (#218). Git itself may sit one or two folders below
    ``<Git>``, as in ``<Git>\mingw64\bin``. No other system has a ``bash.exe``, so this
    finds nothing there.

    Returns:
        The path as a list of one, or an empty list.
    """
    places = [folder / "bin" / "bash.exe" for folder in Path(GIT).parents[1:3]]
    return [str(place) for place in places if place.is_file()][:1]


def _parses(bash: str) -> bool:
    """Return whether this ``bash`` accepts :data:`_PROBE`.

    Args:
        bash: A name or path to run.

    Returns:
        False too when it is absent, not executable, or does not answer in time: whatever
        the reason, it cannot parse fences.
    """
    try:
        result = subprocess.run(  # noqa: S603, TID251 - fixed argument list, own time limit  # nosec B603
            [bash, "-n"],
            input=_PROBE,
            capture_output=True,
            encoding="utf-8",
            timeout=inspect_timeout(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


@functools.lru_cache(maxsize=1)
def working_bash() -> str | None:
    r"""Return a ``bash`` whose ``-n`` actually parses a trivially valid snippet.

    The one on the PATH is the first choice, since the user chose it (#143). When it does
    not work, the one belonging to git is tried; see :func:`_git_bash`.

    **Why probe instead of just running the check.** ``bash -n`` reports a syntax error
    by exiting non-zero, so anything else that exits non-zero is indistinguishable from
    one. On Windows that is not hypothetical: ``bash`` can resolve to
    ``C:\Windows\System32\bash.exe``, the WSL launcher, which exits non-zero having
    written nothing to stderr when no distribution is installed. The README checks then
    fail on ``make install`` and print an empty error, which is worse than not running:
    it accuses the project of a defect the tool invented.

    Probing with :data:`_PROBE` separates "this fence is broken" from "there is no usable
    bash here", so the checks can skip honestly in the second case. The result is cached
    because it cannot change within a session and every fence would otherwise re-pay it.

    Returns:
        The name or path to run, or None when there is no usable bash.
    """
    return next((bash for bash in (BASH, *_git_bash()) if _parses(bash)), None)


def bash_usable() -> bool:
    """Return whether shell fences can be parsed on this machine; see :func:`working_bash`.

    Returns:
        True when a working bash was found, False otherwise.
    """
    return working_bash() is not None


class PyconFence(NamedTuple):
    """One ```pycon fence, located in its document.

    A named tuple rather than a dataclass for one practical reason: the executing check
    hands these to a child interpreter as JSON, and a named tuple serialises as a plain
    list and rebuilds with ``PyconFence(*row)`` — no custom encoder on either side of the
    process boundary. The one cost of being a tuple is that ``index`` is taken — by
    ``tuple.index`` — which is why the fence's ordinal is called ``position``.

    Attributes:
        position: Position among *all* pycon fences, skipped ones included, so a message
            names the fence a reader counting from the top of the file would name.
        line: Zero-based line of the document on which the fence *body* starts — the
            line after the opening ```pycon. Doctest adds its own offset within the body
            to this, which is what lets a failure report cite a README line number.
        body: The fence body, verbatim.
        skipped: True when the opening line carries :data:`SKIP_FLAG`.
    """

    position: int
    line: int
    body: str
    skipped: bool


def classify_pycon_blocks(content: str) -> list[PyconFence]:
    r"""Return every pycon fence in a markdown document, with where it starts.

    Args:
        content: The markdown source.

    Returns:
        One :class:`PyconFence` per fence, in document order.

    Examples:
        >>> doc = "# Demo\n\n```pycon\n>>> 1 + 1\n2\n```\n\n```pycon +RHIZA_SKIP\n>>> boom()\n```\n"
        >>> [(f.position, f.line, f.skipped) for f in classify_pycon_blocks(doc)]
        [(0, 3, False), (1, 8, True)]
        >>> classify_pycon_blocks(doc)[0].body
        '>>> 1 + 1\n2\n'

        The flag is honoured exactly as for bash and python fences — anywhere after the
        language identifier:

        >>> classify_pycon_blocks("```pycon  other +RHIZA_SKIP\n>>> 1\n```\n")[0].skipped
        True

        A mention in inline code is prose, not a fence:

        >>> [f.line for f in classify_pycon_blocks("Write a ` ```pycon ` fence.\n\n```pycon\n>>> 1\n1\n```\n")]
        [3]

        Neither legacy shape is collected, so the two checks never judge a fence twice:

        >>> classify_pycon_blocks("```python\nprint(1)\n```\n```result\n1\n```\n")
        []
    """
    return [
        PyconFence(index, fence.line, fence.body, should_skip(fence.flags))
        for index, fence in enumerate(find_fences(content, PYCON_LABELS))
    ]


class TranscriptError(ValueError):
    """A pycon fence that cannot be run as a transcript, located in the document.

    A ``ValueError`` subclass because that is what doctest raises and what a caller
    catching doctest's own error would already expect; the subclass exists to carry the
    location. Doctest's message counts lines from the start of the text it was given — a
    fence body the reader never sees on its own — so the message here leads with the fence
    index and the README line instead, and keeps doctest's wording after it.
    """

    def __init__(self, fence: PyconFence, filename: str, error: ValueError) -> None:
        """Build the message from the fence and doctest's own complaint.

        Args:
            fence: The fence that failed to parse.
            filename: What the report calls the document, e.g. ``README.md``.
            error: What is wrong with it, usually the ``ValueError`` doctest's parser raised.
        """
        line = fence.line + 1 + _first_offending_line(str(error))
        super().__init__(f"pycon fence {fence.position} ({filename} line {line}): {error}")


def pycon_doctest(fences: Sequence[PyconFence], filename: str, globs: dict[str, object]) -> doctest.DocTest:
    r"""Build *one* doctest out of every non-skipped pycon fence, in document order.

    **Why one test rather than one per fence.** The legacy check concatenated every python
    fence into a single script, so an import in the first fence served the examples in the
    third. READMEs are written that way — set up once, then show things — and splitting
    the transcript per fence would break every one of them for no gain. So the fences
    share a namespace, exactly as the joined script did.

    **Why the examples are parsed per fence and then combined, rather than parsing the
    joined text.** The outcome is the same one doctest over the same examples — a fence
    boundary ends an example's expected output either way, as a blank line would — but
    parsing each body separately lets every example's line number be shifted by the line
    its fence starts on. Doctest's failure report then reads ``File "README.md", line 94``
    and means line 94 *of the README*, which is the line to fix, instead of a line of an
    intermediate text the reader has never seen.

    Parsing executes nothing, which is why this is safe to call in-process: the syntax
    check does exactly that, and only the executing check runs the result — in a child.

    Args:
        fences: Every pycon fence of the document; the skipped ones contribute nothing.
        filename: What the report calls the document, e.g. ``README.md``.
        globs: The namespace the examples run in. The executing check passes
            ``{"__name__": "__main__"}``, which is what the legacy ``python -c`` script saw.

    Returns:
        The doctest, ready for :class:`doctest.DocTestRunner`.

    Raises:
        TranscriptError: A fence is not a well-formed transcript — doctest's own parser
            refuses, e.g., a prompt with no space after it — or it holds no example at all,
            which would pass having run nothing (#194). The message is prefixed with the
            fence and README line it concerns.

    Examples:
        >>> fences = [PyconFence(0, 4, ">>> x = 21\n", False), PyconFence(1, 9, ">>> x * 2\n42\n", False)]
        >>> test = pycon_doctest(fences, "README.md", {})
        >>> [(e.source, e.want, e.lineno) for e in test.examples]
        [('x = 21\n', '', 4), ('x * 2\n', '42\n', 9)]
        >>> doctest.DocTestRunner(verbose=False).run(test)
        TestResults(failed=0, attempted=2)

        A skipped fence is not parsed at all, so it may hold anything:

        >>> pycon_doctest([PyconFence(0, 0, ">>>broken", True)], "README.md", {}).examples
        []

        A malformed prompt names the fence and the README line:

        >>> try:
        ...     pycon_doctest([PyconFence(2, 40, ">>> 1\n>>>2\n", False)], "README.md", {})
        ... except TranscriptError as error:
        ...     print(error)
        pycon fence 2 (README.md line 42): line 2 of the docstring for README.md lacks blank after >>>: '>>>2'

        Printed rather than shown as a traceback because a traceback's first token is the
        exception's qualified name, which depends on how this module was imported.
    """
    parser = doctest.DocTestParser()
    examples: list[doctest.Example] = []
    bodies: list[str] = []
    for fence in fences:
        if fence.skipped:
            continue
        try:
            parsed = parser.get_examples(fence.body, filename)
        except ValueError as error:
            # Doctest's own line number is relative to the body; add where the body
            # starts, so the reader is sent to a line of the file they can open.
            raise TranscriptError(fence, filename, error) from error
        if not parsed:
            raise TranscriptError(fence, filename, ValueError("no line starts with `>>>`, so nothing in it runs"))
        for example in parsed:
            example.lineno += fence.line
            examples.append(example)
        bodies.append(fence.body)
    docstring = "\n".join(bodies)
    return doctest.DocTest(examples, globs, filename, filename, 0, docstring)


_DOCTEST_LINE = re.compile(r"^line (\d+) of")


def _first_offending_line(message: str) -> int:
    """Return the zero-based body line a doctest parse error names, or 0 if it names none.

    Doctest reports parse errors as ``line N of the docstring for …``, one-based and
    relative to the text it was given. That wording is doctest's, not a contract, so an
    unrecognised message degrades to "the fence's first line" rather than raising — the
    error itself is still shown in full; only the pointer gets coarser.

    Args:
        message: The text of doctest's ``ValueError``.

    Returns:
        The zero-based line within the fence body.

    Examples:
        >>> _first_offending_line("line 3 of the docstring for README.md lacks blank after >>>: '>>>x'")
        2
        >>> _first_offending_line("something doctest has never said")
        0
    """
    match = _DOCTEST_LINE.match(message)
    return int(match.group(1)) - 1 if match else 0
