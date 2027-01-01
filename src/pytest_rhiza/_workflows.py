"""Reading GitHub workflows and composite actions, for :mod:`pytest_rhiza.checks.test_workflows`.

Read as text. A YAML parser would be a fourth dependency in every project's test environment,
and it would drop the comments, which is where an exception is written. What is read is the
block style that workflows are written in; a job written as ``{steps: [...]}`` is not seen.

Each rule is a function from a file's text to the numbers of the lines that break it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Set
from itertools import dropwhile, islice, takewhile
from pathlib import Path
from typing import NamedTuple

from pytest_rhiza._process import git

ALLOW = re.compile(r"#\s*rhiza-allow:\s*\S")
"""A comment that allows what its line, or the line below it, does. It has to give a reason."""

_KEY = re.compile(r"(?P<before>\s*(?:- +)*)(?P<key>[\w-]+|\"[^\"]+\"|'[^']+'):(?:\s+(?P<value>.*))?$")

_QUOTED = r"""\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'"""
_ONE_LINE_ITEM = re.compile(r"(?P<before>\s*(?:- +)+)\{")
_ENTRY = re.compile(
    rf"\s#.*|(?P<key>[\w-]+(?=:\s)|{_QUOTED}(?=:)):\s*(?P<value>{_QUOTED}|[^,{{}}\[\]]*)|{_QUOTED}",
)
"""A key in braces with its value. Without a key it is a comment or a text, which may look like one."""

_KEEPS_COMMENTS = re.compile(r"""[|>]|\"(?:[^\"\\]|\\.)*$|'(?:[^']|'')*$""")
"""The start of a value in which a line with a ``#`` is text: a block, or a quote that is still open."""

_COMMIT = re.compile(r"@[0-9a-f]{40}$")
_DIGEST = re.compile(r"^docker://.+@sha256:[0-9a-f]{64}$")

_EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)

_NAMED_INDEX = re.compile(r"\[\s*'([\w-]+)'\s*\]")
"""``github['head_ref']`` is another way to write ``github.head_ref``."""

_JAVASCRIPT = "actions/github-script@"
"""The action that runs its input ``script``. To other actions that name can mean anything."""

_NOT_TEXT = re.compile(r"\bgithub\.event\.(?:\w+\.)*(?:number|id|sha)\b", re.IGNORECASE)
"""Parts of an event that GitHub writes itself, as a number or a hash."""

_OUTSIDE = re.compile(
    r"(?<![\w.-])(?:github(?:\.(?:event|head_ref|ref|ref_name)\b|\.\*|(?![\w.-]))|(?:inputs|secrets|vars)\b)",
    re.IGNORECASE,
)
"""Values set outside the workflow, or all of ``github``, which holds some (#282). Secrets and ``vars``
are among them although only an admin can set those: a ``$`` or a quote would still be read by the shell."""

_STRING = re.compile(r"'(?:[^']|'')*'")
_GROUP = re.compile(r"(?P<function>[\w-]*)\s*\((?P<arguments>[^()\[\]]*)\)|\[(?P<index>[^()\[\]]*)\]")
"""A call, a part in parentheses or an index, with no other inside it."""

_COMPARISON = re.compile(r"[=!<>]")
_COMPARING_FUNCTIONS = {"contains", "startswith", "endswith"}


class Line(NamedTuple):
    """One line that is neither blank nor a YAML comment.

    Attributes:
        number: Its number in the file, from 1.
        column: Where its key starts, or its text when it has no key.
        key: The key, or an empty string.
        value: What follows the key, without a comment or quotes.
        script: The raw value text on this line (or a continuation line inside a multi-line value).
        item: Whether a list item, such as a step, starts with this key.
    """

    number: int
    column: int
    key: str
    value: str
    script: str
    item: bool = False


def _plain(value: str) -> str:
    """Return a YAML value without the comment after it and the quotes around it.

    Examples:
        >>> _plain("'a/b@v1' # v1"), _plain("# only a comment")
        ('a/b@v1', '')
    """
    return re.sub(r"(?:^|\s+)#.*$", "", value).strip().strip("\"'")


def _indent(raw: str) -> int:
    """Return how far a line is indented."""
    return len(raw) - len(raw.lstrip())


def _read_line(number: int, raw: str) -> Line:
    """Return a line that is not inside a multi-line value."""
    found = _KEY.match(raw)
    if found is None:
        return Line(number, _indent(raw), "", "", "")
    raw_value = found["value"] or ""
    key, value = found["key"].strip("\"'"), _plain(raw_value)
    # A key with nothing after it (such as `run:` under `defaults:`) starts a mapping, not a value.
    script = raw_value if value else ""
    return Line(number, len(found["before"]), key, value, script, "-" in found["before"])


def _read_one_line_item(number: int, raw: str) -> list[Line]:
    """Return every key of a list item written in braces, such as a step, as a line of its own (#283).

    Examples:
        >>> [(line.key, line.value) for line in _read_one_line_item(1, "- {uses: a/b@v1, with: {c: 'd: e'}} # f")]
        [('uses', 'a/b@v1'), ('with', ''), ('c', 'd: e')]
    """
    start = _ONE_LINE_ITEM.match(raw)
    if start is None:
        return []
    entries = [entry for entry in _ENTRY.finditer(raw, start.end()) if entry["key"]]
    column = len(start["before"])
    return [
        Line(number, column, entry["key"].strip("\"'"), _plain(entry["value"]), entry["value"], index == 0)
        for index, entry in enumerate(entries)
    ]


def _is_inside(raw: str, value: Line | None) -> bool:
    """Return whether a line belongs to the value that began above it. A comment may not (#283)."""
    if value is None or _indent(raw) <= value.column:
        return False
    return not raw.lstrip().startswith("#") or _KEEPS_COMMENTS.match(value.script) is not None


def read_lines(text: str) -> Iterator[Line]:
    r"""Yield the lines of a workflow, telling its keys from the text of its scripts.

    Args:
        text: The workflow.

    Yields:
        Each line. One inside a multi-line value has no key, even if it looks like one.

    Examples:
        >>> for line in read_lines("- run: |\n    uses: x\n  shell: bash\n"):
        ...     print(line)
        Line(number=1, column=2, key='run', value='|', script='|', item=True)
        Line(number=2, column=4, key='', value='', script='uses: x', item=False)
        Line(number=3, column=2, key='shell', value='bash', script='bash', item=False)
    """
    inside: Line | None = None
    for number, raw in enumerate(text.splitlines(), 1):
        code = raw.strip()
        if code and _is_inside(raw, inside):
            yield Line(number, _indent(raw), "", "", code)
        elif code and not code.startswith("#"):
            lines = _read_one_line_item(number, raw) or [_read_line(number, raw)]
            inside = lines[-1] if lines[-1].script else None
            yield from lines


def unpinned_actions(text: str) -> list[int]:
    r"""Return the lines that use an action by a name that can be moved to other code.

    An action in the same repository needs no pin, because it changes only with it.

    Examples:
        >>> commit = "a" * 40
        >>> unpinned_actions(f"- uses: a/b@v1\n- uses: a/b@{commit} # v1\n- uses: ./local\n")
        [1]
    """
    return [
        line.number
        for line in read_lines(text)
        if line.key == "uses"
        and line.value
        and not line.value.startswith("./")
        and not _COMMIT.search(line.value)
        and not _DIGEST.match(line.value)
    ]


def tolerated_failures(text: str) -> list[int]:
    r"""Return the lines that let a step or a job fail without anyone noticing.

    A value worked out per run, such as ``${{ matrix.experimental }}``, is a decision about
    some of the runs and is left alone.

    Examples:
        >>> tolerated_failures("- run: a\n  continue-on-error: true\n- continue-on-error: false\n")
        [2]
    """
    return [
        line.number for line in read_lines(text) if line.key == "continue-on-error" and line.value.lower() == "true"
    ]


def _gives_outside_text(expression: str) -> bool:
    """Return whether the result of an expression without parentheses can hold a value from outside.

    A comparison gives ``true`` or ``false``. ``a && b`` gives ``b``, or an ``a`` that is empty
    or false. ``a || b`` gives either.
    """
    results = (part.rsplit("&&", 1)[-1] for part in expression.split("||"))
    return any(_OUTSIDE.search(result) and not _COMPARISON.search(result) for result in results)


def _result_of_group(group: re.Match[str]) -> str:
    """Return what stands for a part in parentheses or brackets: an outside value, or nothing."""
    if (group["function"] or "").lower() in _COMPARING_FUNCTIONS:
        return ""
    inner = (group["arguments"] or group["index"] or "").split(",")
    return " github.ref " if any(map(_gives_outside_text, inner)) else " "


def _with_variables(expression: str, variables: Set[str]) -> str:
    """Return an expression with an outside value in place of each of these variables in ``env``.

    Examples:
        >>> _with_variables("env.A || env.B", {"A"})
        ' github.ref  || env.B'
    """
    if not variables:
        return expression
    names = "|".join(map(re.escape, sorted(variables)))
    pattern = rf"(?<![\w.-])env(?:\.(?:{names})(?![\w-])|\.\*|(?![\w.-]))"
    return re.sub(pattern, " github.ref ", expression, flags=re.IGNORECASE)


def _pastes_outside_text(expression: str, variables: Set[str] = frozenset()) -> bool:
    """Return whether an expression can put a value from outside into the script.

    Args:
        expression: What stands between the braces.
        variables: The variables in ``env`` that hold such a value.

    Examples:
        >>> [_pastes_outside_text(text) for text in ("inputs.a || 'x'", "(inputs.a == 'x') && 'y' || 'z'")]
        [True, False]
    """
    named = _with_variables(_NAMED_INDEX.sub(r".\1", expression), variables)
    text, found = _NOT_TEXT.sub("", _STRING.sub("", named)), 1
    while found:
        text, found = _GROUP.subn(_result_of_group, text)
    return _gives_outside_text(text)


def _entries(value: str) -> list[tuple[str, str]]:
    """Return the keys and values of a mapping written in braces on one line.

    Examples:
        >>> _entries("{A: b, 'C': 'd'}"), _entries("text")
        ([('A', 'b'), ('C', "'d'")], [])
    """
    return [(entry["key"].strip("\"'"), entry["value"]) for entry in _ENTRY.finditer(value) if entry["key"]]


def _variables(text: str) -> Iterator[tuple[str, str]]:
    r"""Yield the name of each variable under an ``env:``, with each line of its value.

    Examples:
        >>> list(_variables("env:\n  A: b\n  C: |\n    d\njobs:\n- env: {E: 'f'}\n  run: g\n"))
        [('A', 'b'), ('C', '|'), ('C', 'd'), ('E', "'f'")]
    """
    above: Line | None = None
    name = ""
    for line in read_lines(text):
        if above is not None and line.number > above.number and line.column <= above.column:
            above = None
        if above is not None:
            name = line.key or name
            yield name, line.script
        elif line.key == "env":
            above = line
            yield from _entries(line.script)


def _outside_variables(text: str) -> set[str]:
    r"""Return the variables in ``env`` that hold a value set outside the workflow, also through another.

    Where a variable is set does not matter, so one name set twice counts if either value does.

    Examples:
        >>> sorted(_outside_variables("env:\n  A: ${{ inputs.a }}\n  B: c\n  D: ${{ env.A }}\n"))
        ['A', 'D']
    """
    values: dict[str, str] = {}
    for name, value in _variables(text):
        values[name] = f"{values.get(name, '')}\n{value}"
    expressions = {name: [found[1] for found in _EXPRESSION.finditer(value)] for name, value in values.items()}
    outside: set[str] = set()
    while True:
        found = {
            name for name, texts in expressions.items() if any(_pastes_outside_text(text, outside) for text in texts)
        }
        if found == outside:
            return outside
        outside = found


def _steps(text: str) -> list[list[Line]]:
    """Return the lines of a workflow by step. What comes before the first one is a part of its own."""
    steps: list[list[Line]] = [[]]
    for line in read_lines(text):
        if line.item:
            steps.append([])
        steps[-1].append(line)
    return steps


def _scripts(step: list[Line]) -> Iterator[list[Line]]:
    """Yield the lines of each script in a step: its ``run:``, or the input of ``actions/github-script``."""
    javascript = any(line.key == "uses" and line.value.startswith(_JAVASCRIPT) for line in step)
    keys = ("run", "script") if javascript else ("run",)
    for index, line in enumerate(step):
        if line.script and line.key in keys:
            yield [line, *takewhile(lambda later: not later.key, step[index + 1 :])]


def pasted_values(text: str) -> list[int]:
    r"""Return the lines of a script that hold a value set outside the workflow.

    GitHub puts the value into the script before the shell reads it, so a branch called
    ``$(command)`` runs that command. In a variable from ``env:`` it stays text, if the script
    reads it as ``$NAME``: ``${{ env.NAME }}`` is pasted like any other value (#289). An expression
    that only compares such a value cannot hold it. Outputs of steps and jobs are not reported,
    since nothing here says which of them hold one.

    Examples:
        >>> pasted_values("- run: echo ${{ github.head_ref }}\n  env:\n    REF: ${{ github.head_ref }}\n")
        [1]
        >>> pasted_values("- run: echo ${{ github.event.number }} ${{ github.event_name }}\n")
        []
        >>> pasted_values("- run: |\n    echo ${{\n      inputs['name'] }}\n")
        [2]
    """
    found = set()
    variables = _outside_variables(text)
    for script in (script for step in _steps(text) for script in _scripts(step)):
        code = "\n".join(line.script for line in script)
        for expression in _EXPRESSION.finditer(code):
            if _pastes_outside_text(expression[1], variables):
                found.add(script[code.count("\n", 0, expression.start())].number)
    return sorted(found)


def _jobs(text: str) -> Iterator[tuple[Line, set[str]]]:
    """Yield the line that names each job, with the job's own keys.

    Args:
        text: The workflow.

    Yields:
        The line and the keys, without those of the steps.
    """
    keys = (line for line in read_lines(text) if line.key)
    jobs = dropwhile(lambda line: (line.column, line.key) != (0, "jobs"), keys)
    body = list(takewhile(lambda line: line.column > 0, islice(jobs, 1, None)))
    names = [index for index, line in enumerate(body) if line.column == body[0].column]
    for first, last in zip(names, [*names[1:], len(body)], strict=False):
        inner = body[first + 1 : last]
        yield body[first], {line.key for line in inner if line.column == inner[0].column}


def unbounded_jobs(text: str) -> list[int]:
    r"""Return the lines that name a job with steps and no time limit.

    A limit on one step does not count, because the others can still hang. A job that calls
    another workflow has no steps, and GitHub accepts no limit there.

    Examples:
        >>> unbounded_jobs("jobs:\n  a:\n    steps:\n      - run: b\n  c:\n    uses: ./d.yml\n")
        [2]
    """
    return [line.number for line, keys in _jobs(text) if "steps" in keys and "timeout-minutes" not in keys]


def _is_allowed(rows: list[str], number: int) -> bool:
    r"""Return whether a comment allows a line: on it, or directly above it.

    Examples:
        >>> rows = ["# rhiza-allow: it may be missing", "# and is optional", "a: b", "c: d # rhiza-allow:"]
        >>> _is_allowed(rows, 3), _is_allowed(rows, 4)
        (True, False)
    """
    above = takewhile(lambda row: row.lstrip().startswith("#"), reversed(rows[: number - 1]))
    return any(ALLOW.search(row) for row in (rows[number - 1], *above))


def violations(rule: Callable[[str], list[int]], text: str) -> list[int]:
    """Return the lines that break a rule and are not allowed to.

    Args:
        rule: One of the rules above.
        text: The workflow.

    Returns:
        Line numbers, from 1.
    """
    rows = text.splitlines()
    return [number for number in rule(text) if not _is_allowed(rows, number)]


def _action_files(root: Path) -> list[Path]:
    """Return every composite action of a repository, whatever folder it is in (#297).

    Git lists them, without the files it ignores, such as those of installed packages. Where it
    cannot, every folder is searched. Hidden ones other than ``.github`` are left out either way.

    Args:
        root: Repository root.

    Returns:
        The files, in order.
    """
    names = (":(glob)**/action.yml", ":(glob)**/action.yaml")
    listed = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *names)
    found = [root / name for name in listed.stdout.split("\0") if name]
    if listed.returncode != 0:
        found = list(root.rglob("action.y*ml"))
    return sorted(
        path
        for path in set(found)
        if path.is_file()
        and not any(part.startswith(".") and part != ".github" for part in path.relative_to(root).parts[:-1])
    )


def workflow_files(root: Path) -> list[Path]:
    """Return every workflow and composite action of a repository.

    Args:
        root: Repository root.

    Returns:
        The files in ``.github/workflows``, and the actions in any folder. An action with a
        folder of its own is how a repository publishes more than one.
    """
    workflows = sorted((root / ".github" / "workflows").glob("*.y*ml"))
    return [*workflows, *(path for path in _action_files(root) if path not in workflows)]
