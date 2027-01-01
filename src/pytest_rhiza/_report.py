"""What the ``pytest-rhiza`` command prints: every check with its outcome, then each finding in full.

The colours are written by hand. A library for them would be installed in every rhiza-managed
repository along with this package. Without a terminal, or with ``NO_COLOR`` set, there are none.
"""

from __future__ import annotations

import enum
import json
import re
import sys
import textwrap
from collections.abc import Mapping
from itertools import groupby
from pathlib import Path
from typing import NamedTuple

from pytest_rhiza._findings import Places

WIDEST = 110
"""Columns used at most, since longer lines are hard to read."""

MOST_PLACES = 25
"""Places listed for one finding. ``--json`` has all of them."""

SHORTEST_CODE = 30
"""Characters of a line of code worth showing if there is no room for all of it."""

MOST_LINES = 40
"""Lines printed of a message that lists no places, such as a README's broken example."""

LEFT_OUT = (
    "examples in docstrings and the README, and the comparison of the public API, "
    "since that would run the project's code"
)


class Outcome(enum.Enum):
    """What came of a check. The value is its mark, and one for consoles without that character."""

    PASSED = ("✓", "ok")
    FOUND = ("✗", "X")
    UNCHECKED = ("?", "?")
    NOT_APPLICABLE = ("·", "-")


class Result(NamedTuple):
    """One check and what it said."""

    check: str
    about: str
    outcome: Outcome
    message: str


class Report(NamedTuple):
    """Everything there is to print about a project."""

    name: str
    root: Path
    folders: list[str]
    results: list[Result]
    warned: dict[str, str]
    """What a check could not read although it judged the rest, and which check that was."""

    def of(self, outcome: Outcome) -> list[Result]:
        """Return the checks with one outcome."""
        return [result for result in self.results if result.outcome is outcome]

    def unchecked(self) -> list[tuple[str, str]]:
        """Return what was not checked: the check and the reason."""
        whole = [(result.check, result.message) for result in self.of(Outcome.UNCHECKED)]
        return whole + [(check, message) for message, check in self.warned.items()]


def printable(text: str) -> str:
    r"""Return text from a project so that it cannot control the terminal it is printed on.

    Examples:
        >>> printable("a\x1b[2Jb\n\tc")
        'a?[2Jb\n        c'
    """
    return "".join(char if char.isprintable() or char == "\n" else "?" for char in text.expandtabs())


def say(text: str, end: str = "\n") -> None:
    """Print text at once, with a ``?`` for what the console cannot show.

    As bytes, because a Windows console may not have every character of a README.

    Args:
        text: The text.
        end: What follows it.
    """
    sys.stdout.buffer.write(f"{text}{end}".encode(sys.stdout.encoding, errors="replace"))
    sys.stdout.flush()


def has_colour(environ: Mapping[str, str], terminal: bool) -> bool:
    """Return whether to print in colour, by the variables most programs follow.

    Args:
        environ: The environment.
        terminal: Whether the output goes to one.

    Returns:
        Whether to.

    Examples:
        >>> has_colour({}, True), has_colour({}, False)
        (True, False)
        >>> has_colour({"NO_COLOR": "1", "FORCE_COLOR": "1"}, True), has_colour({"TERM": "dumb"}, True)
        (False, False)
        >>> has_colour({"FORCE_COLOR": "1"}, False)
        True
    """
    if environ.get("NO_COLOR"):
        return False
    return bool(environ.get("FORCE_COLOR")) or (terminal and environ.get("TERM") != "dumb")


class Style:
    """Writes text in colour, or plain, in characters the console has."""

    _CODES: Mapping[str, str] = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "cyan": "36"}
    _COLOURS: Mapping[Outcome, str] = {
        Outcome.PASSED: "green",
        Outcome.FOUND: "red",
        Outcome.UNCHECKED: "yellow",
        Outcome.NOT_APPLICABLE: "dim",
    }

    def __init__(self, colour: bool, encoding: str) -> None:
        """Choose once for the whole report.

        Args:
            colour: Whether to use colours.
            encoding: The console's encoding.
        """
        self.colour = colour
        try:
            "✓✗·│".encode(encoding)
        except UnicodeEncodeError:
            self.plain = True
        else:
            self.plain = False

    def __call__(self, text: str, *names: str) -> str:
        r"""Return text in some colours. Whatever a project put into it is made harmless first.

        Examples:
            >>> Style(True, "utf-8")("no", "bold", "red"), Style(False, "utf-8")("no", "red")
            ('\x1b[1;31mno\x1b[0m', 'no')
        """
        safe = printable(text)
        if not (self.colour and names and safe):
            return safe
        return f"\x1b[{';'.join(self._CODES[name] for name in names)}m{safe}\x1b[0m"

    def mark(self, outcome: Outcome) -> str:
        """Return the sign for an outcome, in its colour and two columns wide.

        Examples:
            >>> Style(False, "utf-8").mark(Outcome.FOUND), Style(False, "ascii").mark(Outcome.PASSED)
            ('✗ ', 'ok')
        """
        return self(f"{outcome.value[self.plain]:<2}", "bold", self._COLOURS[outcome])

    def bar(self) -> str:
        """Return the line between a place and the code there."""
        return self("|" if self.plain else "│", "dim")


def title(check: str) -> str:
    """Return the name of a test as words.

    Examples:
        >>> title("test_workflows::test_every_job_has_a_time_limit")
        'every job has a time limit'
    """
    return check.rpartition("::")[2].removeprefix("test_").replace("_", " ")


def code_at(root: Path, place: str) -> str:
    r"""Return the line of code a place names, or nothing.

    Args:
        root: The project.
        place: Such as ``ci.yml:3`` or ``tests/test_a.py::test_b (line 3)``.

    Returns:
        The line without its indentation. Nothing for a file outside the project, which a link in
        the project may lead to.

    Examples:
        >>> import tempfile
        >>> root = Path(tempfile.mkdtemp())
        >>> _ = (root / "a.py").write_text("import os\n  x = 1\n")
        >>> code_at(root, "a.py:2"), code_at(root, "a.py::test (line 1)")
        ('x = 1', 'import os')
        >>> [code_at(root, place) for place in ("a.py:9", "b.py:1", "../a.py:1", "a -> b")]
        ['', '', '', '']
    """
    named = re.match(r"([^:]+):(\d+)", place) or re.match(r"([^:]+)::.*\(line (\d+)\)$", place)
    if not named:
        return ""
    file = (root / named[1]).resolve()
    if not file.is_relative_to(root.resolve()) or not file.is_file():
        return ""
    lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
    return "".join(lines[int(named[2]) - 1 : int(named[2])]).strip()


def _wrapped(label: str, text: str, style: Style, width: int) -> list[str]:
    """Return a labelled paragraph, with its further lines below the first."""
    lines = textwrap.wrap(text, width - 9, break_long_words=False, break_on_hyphens=False)
    labels = [label, *([""] * (len(lines) - 1))]
    return [f"  {style(f'{first:<6}', 'cyan')} {style(line)}" for first, line in zip(labels, lines, strict=False)]


def _rest(count: int, most: int, style: Style) -> list[str]:
    """Return a line that says how many of a list are not printed, if any.

    Examples:
        >>> _rest(3, 3, Style(False, "utf-8")), _rest(5, 3, Style(False, "utf-8"))
        ([], ['    ... and 2 more, see --json'])
    """
    return [f"    {style(f'... and {count - most} more, see --json', 'dim')}"] if count > most else []


def _places(root: Path, places: list[str], style: Style, width: int) -> list[str]:
    """Return one line for each place, with the code there if there is room."""
    shown = places[:MOST_PLACES]
    column = min(max(len(place) for place in shown), width - 40)
    lines = []
    for place in shown:
        code, room = code_at(root, place), width - 7 - max(column, len(place))
        beside = ""
        if code and room >= min(len(code), SHORTEST_CODE):
            beside = f" {style.bar()} {style(code if len(code) <= room else code[: room - 3] + '...', 'dim')}"
        lines.append(f"    {style(f'{place:<{column}}', 'bold')}{beside}".rstrip())
    return lines + _rest(len(places), MOST_PLACES, style)


def _finding(root: Path, result: Result, style: Style, width: int) -> list[str]:
    """Return one finding in full: the rule, why it exists, the places and the way out."""
    lines = [
        "",
        f"{style.mark(Outcome.FOUND)} {style(title(result.check), 'bold', 'red')}",
        f"   {style(result.check, 'dim')}",
    ]
    lines += _wrapped("Why", result.about.replace("``", "`"), style, width)
    if isinstance(result.message, Places):
        advice = result.message.advice
        what = result.message.headline or f"{len(result.message.places)} place(s)"
        lines += [*_wrapped("Where", what, style, width), *_places(root, result.message.places, style, width)]
        return lines + _wrapped("Fix", advice[:1].upper() + advice[1:], style, width)
    said = result.message.splitlines()
    lines += [f"    {style(line)}".rstrip() for line in said[:MOST_LINES]]
    return lines + _rest(len(said), MOST_LINES, style)


def _overview(results: list[Result], style: Style) -> list[str]:
    """Return one line for each check, below the name of its module."""
    lines = []
    for module, checks in groupby(results, lambda result: result.check.partition("::")[0]):
        lines += ["", style(module, "bold", "cyan")]
        for result in checks:
            places = f" ({len(result.message.places)})" if isinstance(result.message, Places) else ""
            reason = f"  {result.message}" if result.outcome is Outcome.NOT_APPLICABLE else ""
            lines.append(f"  {style.mark(result.outcome)} {style(title(result.check) + places)}{style(reason, 'dim')}")
    return lines


def as_text(report: Report, style: Style, width: int) -> str:
    """Return the report to read.

    Args:
        report: The report.
        style: How to write it.
        width: Columns to use.

    Returns:
        The text, without a newline at its end.
    """
    found = report.of(Outcome.FOUND)
    lines = [style(report.name, "bold"), style(f"source in {', '.join(report.folders)}", "dim")]
    lines += _overview(report.results, style)
    for result in found:
        lines += _finding(report.root, result, style, width)
    reasons: dict[str, list[str]] = {}
    for check, reason in report.unchecked():
        reasons.setdefault(reason, []).append(title(check))
    if reasons:
        lines += ["", style("Not checked", "bold", "yellow")]
    for reason, checks in reasons.items():
        lines += _wrapped("?", f"{', '.join(checks)}: {reason}", style, width)
    lines += ["", style("Never run", "bold"), *_wrapped("", LEFT_OUT, style, width)]
    counted = [
        style(f"{len(found)} finding(s)", "bold", "red" if found else "green"),
        style(f"{len(report.of(Outcome.PASSED))} passed", "green"),
        style(f"{len(report.unchecked())} not checked", "yellow"),
        style(f"{len(report.of(Outcome.NOT_APPLICABLE))} not applicable", "dim"),
    ]
    return "\n".join([*lines, "", ", ".join(counted)])


def as_json(report: Report) -> str:
    """Return the report for another program, with everything the text leaves out."""
    findings = [
        {"check": result.check, "about": result.about, "message": result.message}
        | (
            {"places": result.message.places, "advice": result.message.advice}
            if isinstance(result.message, Places)
            else {}
        )
        for result in report.of(Outcome.FOUND)
    ]
    return json.dumps(
        {
            "root": report.name,
            "source_folders": report.folders,
            "findings": findings,
            "not_checked": [{"check": check, "message": reason} for check, reason in report.unchecked()],
            "passed": [result.check for result in report.of(Outcome.PASSED)],
        },
        indent=2,
    )
