"""Filing findings as GitHub issues, after the ``pytest-rhiza`` command has printed its report.

An issue is public, and the project is often someone else's. So nothing is selected to begin with,
each issue can be read before it is filed, and only a person at a terminal is asked at all.

The ``gh`` program files the issues, as it already has a login. Without it, the command prints
links that open GitHub's own form, filled in. So it needs neither a token nor another dependency.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from collections.abc import Callable
from typing import NamedTuple
from urllib.parse import urlencode

import pytest

from pytest_rhiza._findings import Places
from pytest_rhiza._process import run
from pytest_rhiza._report import Outcome, Report, Result, Style, code_at, printable, say, title

LONGEST_BODY = 60_000
"""Characters in an issue. GitHub takes 65,536."""

LONGEST_LINK = 8_000
"""Characters in a link. GitHub refuses one that is a little longer."""

PREFIX = "Check fails: "
"""What the title of every issue starts with. A check is named for its rule, not for the mistake."""

_GITHUB = re.compile(r"(?:https://(?:[^/@]+@)?|ssh://git@|git@)github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?", re.I)


class Issue(NamedTuple):
    """An issue that could be filed."""

    title: str
    before: str
    evidence: list[str]
    """The places, or the lines of the message. What is cut if the issue gets too long."""
    after: str

    def body(self, most: int) -> str:
        r"""Return the text in Markdown, with some of the evidence.

        Args:
            most: How many lines of it.

        Returns:
            The text. The evidence is in a code block that nothing in it can end.

        Examples:
            >>> print(Issue("", "Why.", ["a:1", "```", "b:2"], "Fix.").body(2))
            Why.
            <BLANKLINE>
            ````text
            a:1
            ```
            ... and 1 more
            ````
            <BLANKLINE>
            Fix.
        """
        shown = self.evidence[:most]
        if len(self.evidence) > most:
            shown = [*shown, f"... and {len(self.evidence) - most} more"]
        text = "\n".join(shown)
        fence = "`" * max([3, *(len(ticks) + 1 for ticks in re.findall("`+", text))])
        return f"{self.before}\n\n{fence}text\n{text}\n{fence}\n\n{self.after}"

    def fitting(self, fits: Callable[[str], bool]) -> str:
        """Return the text with as much of the evidence as there is room for.

        Examples:
            >>> issue = Issue("", "", ["x" * 50] * 8, "")
            >>> issue.fitting(lambda text: len(text) < 200).count("x" * 50)
            2
        """
        most = len(self.evidence)
        while most and not fits(self.body(most)):
            most //= 2
        return self.body(most)


def repository(address: str) -> str:
    """Return the ``owner/name`` of a project on GitHub, or nothing for one that is elsewhere.

    Examples:
        >>> repository("https://github.com/pallets/click"), repository("git@github.com:pallets/click.git")
        ('pallets/click', 'pallets/click')
        >>> repository("https://gitlab.com/a/b"), repository("https://example.com/github.com/a/b"), repository("")
        ('', '', '')
    """
    found = _GITHUB.fullmatch(address)
    return found[1] if found else ""


def as_issue(report: Report, result: Result) -> Issue:
    """Return the issue for one finding.

    Args:
        report: The report it is in, for the code at each place.
        result: The finding.

    Returns:
        The issue.
    """
    before, after = result.about.replace("``", "`"), ""
    if isinstance(result.message, Places):
        places, advice = result.message.places, result.message.advice
        before += f"\n\n{result.message.headline or f'{len(places)} place(s)'}:"
        column = max(len(place) for place in places)
        lines = [f"{place:<{column}}  {code_at(report.root, place)}".rstrip() for place in places]
        after = f"{advice[:1].upper()}{advice[1:]}\n\n"
    else:
        lines = result.message.splitlines()
    after += f"Found by [pytest-rhiza](https://github.com/jebel-quant/pytest-rhiza), check `{result.check}`."
    return Issue(PREFIX + title(result.check), before, [printable(line) for line in lines], after)


def link(repo: str, issue: Issue) -> str:
    """Return the address of GitHub's form for a new issue, filled in."""

    def address(body: str) -> str:
        """Return the address for one text."""
        return f"https://github.com/{repo}/issues/new?{urlencode({'title': issue.title, 'body': body})}"

    return address(issue.fitting(lambda body: len(address(body)) <= LONGEST_LINK))


def _gh(repo: str, *args: str, stdin: str = "") -> tuple[str, str]:
    """Run ``gh issue`` on a repository.

    Args:
        repo: Its ``owner/name``.
        args: The arguments after ``issue``.
        stdin: What to give it to read.

    Returns:
        What it printed, and what went wrong, one of which is empty.
    """
    program = shutil.which("gh")
    if not program:
        return "", "gh is not installed"
    # With the host, or GH_HOST may send it to another one.
    argv = [program, "issue", *args, "--repo", f"github.com/{repo}"]
    try:
        done = run(argv, stdin=stdin, on_timeout="gh did not answer")
    except pytest.fail.Exception as error:
        return "", str(error)
    if done.returncode != 0:
        return "", (done.stderr.strip() or "gh failed").splitlines()[0]
    return done.stdout.strip(), ""


def _open_issues(repo: str) -> tuple[dict[str, str], str]:
    """Return the address of each open issue this command filed, by title, and what went wrong."""
    query = f'"{PREFIX.strip(" :")}" in:title'
    printed, problem = _gh(repo, "list", "--search", query, "--limit", "200", "--json", "title,url")
    return {issue["title"]: issue["url"] for issue in json.loads(printed or "[]")}, problem


def switched(answer: str, chosen: set[int], count: int) -> set[int] | None:
    """Return the selection after an answer, or None for one that makes no sense.

    Args:
        answer: Numbers to switch on or off, or ``a`` for all of them.
        chosen: The selection so far.
        count: How many there are to select from.

    Returns:
        The new selection.

    Examples:
        >>> switched("1, 3", {3}, 3), switched("a", {1}, 2), switched("a", {1, 2}, 2)
        ({1}, {1, 2}, set())
        >>> switched("4", set(), 3), switched("x", set(), 3)
        (None, None)
    """
    everything = set(range(1, count + 1))
    if answer == "a":
        return set() if chosen == everything else everything
    words = answer.replace(",", " ").split()
    numbers = {int(word) for word in words if word.isdecimal()}
    return chosen ^ numbers if numbers <= everything and all(word.isdecimal() for word in words) else None


def _answer(style: Style) -> str:
    """Ask for one line. Ctrl-C and Ctrl-D mean the same as ``q``."""
    say(style("> ", "bold"), end="")
    try:
        line = sys.stdin.readline()
    except KeyboardInterrupt:
        line = ""
    if not line:
        say("")
        return "q"
    return line.strip().lower()


def _menu(issues: list[Issue], chosen: set[int], style: Style) -> str:
    """Return the list to select from, and the keys."""
    lines = [""]
    for number, issue in enumerate(issues, start=1):
        box = style("[x]", "bold", "green") if number in chosen else "[ ]"
        lines.append(f"  {box} {style(str(number), 'bold')}  {style(issue.title.removeprefix(PREFIX))}")
    enter = f"Enter = file {len(chosen)} issue(s)" if chosen else "Enter = file nothing"
    return "\n".join([*lines, "", style(f"number = select, a = all, p = preview, {enter}, q = quit", "dim")])


def _choose(issues: list[Issue], style: Style) -> list[Issue]:
    """Let the user select issues.

    Args:
        issues: What there is.
        style: How to write.

    Returns:
        The selected ones, or none of them if the user quits.
    """
    chosen: set[int] = set()
    while issues:
        say(_menu(issues, chosen, style))
        answer = _answer(style)
        if answer == "q":
            return []
        selected = [issues[number - 1] for number in sorted(chosen)]
        if not answer:
            return selected
        if answer == "p":
            for issue in selected or issues:
                say(f"\n{style(issue.title, 'bold')}\n\n{issue.fitting(_is_short)}")
            continue
        new = switched(answer, chosen, len(issues))
        if new is None:
            say(style(f"{answer!r} is not one of the choices", "yellow"))
        else:
            chosen = new
    return []


def _is_short(body: str) -> bool:
    """Return whether GitHub takes a text."""
    return len(body) <= LONGEST_BODY


def _file(repo: str, issue: Issue, style: Style) -> None:
    """File one issue and print its address, or a link to file it by hand if that fails."""
    body = issue.fitting(_is_short)
    address, problem = _gh(repo, "create", "--title", issue.title, "--body-file", "-", stdin=body)
    if problem:
        say(f"{style(f'not filed: {issue.title}: {problem}', 'red')}\n  {link(repo, issue)}")
    else:
        say(f"{style('filed', 'green')} {style(address)}")


def _print_link(repo: str, issue: Issue, style: Style) -> None:
    """Print the link to file one issue by hand."""
    say(f"\n{style(issue.title, 'bold')}\n  {link(repo, issue)}")


def offer(report: Report, address: str, style: Style) -> None:
    """Ask which findings to file, and file them.

    Args:
        report: The report, already printed.
        address: Where the project is. Nothing is offered unless that is GitHub.
        style: How to write.
    """
    repo = repository(address)
    if not repo:
        return
    existing, problem = _open_issues(repo)
    issues = [as_issue(report, result) for result in report.of(Outcome.FOUND)]
    say(f"\n{style(f'File issues in {repo}?', 'bold')}")
    if problem:
        say(style(f"{problem}: you get a link for each issue, to file it in the browser", "yellow"))
    for issue in issues:
        if issue.title in existing:
            say(style(f"  already open: {issue.title.removeprefix(PREFIX)}  {existing[issue.title]}", "dim"))
    new = [issue for issue in issues if issue.title not in existing]
    act = _print_link if problem else _file
    for issue in _choose(new, style):
        act(repo, issue, style)
