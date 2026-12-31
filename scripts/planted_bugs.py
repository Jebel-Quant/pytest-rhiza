"""Plant small bugs in the package and count how many the tests notice.

Coverage says which lines the tests run, not whether they would notice one being wrong: a
suite without a single assertion can reach 100%. So this changes one thing at a time, such
as ``==`` to ``!=``, in a throwaway copy, and runs the tests meant for that module. A bug
they pass with is one they would have missed.

It plants every bug it knows, one at a time, and never edits the checkout::

    python scripts/planted_bugs.py             # as many runs at a time as there are cores
    python scripts/planted_bugs.py --jobs 2    # leave the machine usable meanwhile

It runs in ``weekly.yml`` and is no gate: it is slow, and some planted bugs do no harm, such
as one that only changes a log line. That is also why :data:`REQUIRED` is below 100%. Read
the list of missed ones, and write a test for each that would matter.
"""

from __future__ import annotations

import argparse
import ast
import os
import shutil
import subprocess  # nosec B404
import sys
import tempfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]

#: The share of planted bugs the tests have to notice.
REQUIRED = 0.90

#: Seconds one run of a module's tests may take. A bug can make a loop endless, and then
#: running out of time is how it is noticed.
TIMEOUT = 180

#: What the tests need from the checkout.
COPIED = ("src", "tests", "scripts", "pyproject.toml", "pytest.ini", "README.md")

#: The tests meant to notice a bug in each module. ``tests/scripts/test_planted_bugs.py`` fails when
#: a module is missing here, so a new one cannot go unmeasured.
TESTS: dict[str, tuple[str, ...]] = {
    "_bumpversion.py": ("package/test_bumpversion.py", "checks/test_check_cargo_toml.py"),
    "_code_size.py": ("checks/test_check_code_size.py",),
    "_discovery.py": ("package/test_discovery.py", "checks/test_check_docstrings.py"),
    "_docs.py": ("checks/test_check_docs.py",),
    "_fences.py": ("package/test_fences.py", "checks/test_check_readme.py"),
    "_import_graph.py": ("checks/test_check_imports.py",),
    "_imports.py": ("checks/test_check_imports.py",),
    "_layers.py": ("checks/test_check_imports.py",),
    "_process.py": ("package/test_process.py",),
    "_release_state.py": ("package/test_release_state.py",),
    "_public_api.py": ("checks/test_check_public_api.py",),
    "_settings.py": ("package/test_settings.py",),
    "_skips.py": ("checks/test_strict.py",),
    "_source_folder.py": ("checks/test_check_docstrings.py",),
    "_sources.py": ("checks/test_check_imports.py", "checks/test_check_test_suite.py"),
    "_template.py": ("checks/test_check_workflows.py", "checks/test_check_docs.py"),
    "_test_suite.py": ("checks/test_check_test_suite.py",),
    "_versions.py": ("package/test_versions.py", "checks/test_check_pyproject.py", "checks/test_check_cargo_toml.py"),
    "_workflows.py": ("checks/test_check_workflows.py",),
    "plugin.py": ("package/test_plugin.py", "checks/test_strict.py"),
    "checks/test_cargo_toml.py": ("checks/test_check_cargo_toml.py",),
    "checks/test_code_size.py": ("checks/test_check_code_size.py",),
    "checks/test_docs.py": ("checks/test_check_docs.py",),
    "checks/test_docstrings.py": ("checks/test_check_docstrings.py",),
    "checks/test_go_module.py": ("checks/test_check_go_module.py",),
    "checks/test_imports.py": ("checks/test_check_imports.py",),
    "checks/test_pyproject.py": ("checks/test_check_pyproject.py",),
    "checks/test_readme.py": ("checks/test_check_readme.py",),
    "checks/test_readme_validation.py": ("checks/test_check_readme.py",),
    "checks/test_release_tags.py": ("checks/test_check_release_tags.py",),
    "checks/test_public_api.py": ("checks/test_check_public_api.py",),
    "checks/test_test_suite.py": ("checks/test_check_test_suite.py",),
    "checks/test_workflows.py": ("checks/test_check_workflows.py",),
}

_OPPOSITE: dict[type[ast.cmpop], str] = {
    ast.Eq: "!=",
    ast.NotEq: "==",
    ast.Lt: "<=",
    ast.LtE: "<",
    ast.Gt: ">=",
    ast.GtE: ">",
    ast.In: "not in",
    ast.NotIn: "in",
    ast.Is: "is not",
    ast.IsNot: "is",
}


class Bug(NamedTuple):
    """One change to one module.

    Attributes:
        module: The module, relative to the package.
        line: The line it starts on.
        before: The code as it is.
        after: The code to put there.
        source: The whole module with the change made.
    """

    module: str
    line: int
    before: str
    after: str
    source: str


def _nodes(node: ast.AST) -> Iterator[ast.AST]:
    """Yield a node and all below it, leaving out f-strings.

    Python 3.11 reports positions inside an f-string that are not where the code is.

    Args:
        node: Where to start.

    Yields:
        Each node, parents first.
    """
    if isinstance(node, ast.JoinedStr):
        return
    yield node
    for child in ast.iter_child_nodes(node):
        yield from _nodes(child)


def _replacement(node: ast.AST) -> str | None:
    """Return the code that makes this node wrong.

    Args:
        node: Any node.

    Returns:
        The replacement, or None for a node that is left alone.

    Examples:
        >>> _replacement(ast.parse("a == b", mode="eval").body)
        '(a != b)'
        >>> _replacement(ast.parse("a and not b", mode="eval").body)
        '(a or not b)'
        >>> _replacement(ast.parse("a + b", mode="eval").body) is None
        True
    """
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        return f"({ast.unparse(node.left)} {_OPPOSITE[type(node.ops[0])]} {ast.unparse(node.comparators[0])})"
    if isinstance(node, ast.BoolOp):
        swapped = ast.Or() if isinstance(node.op, ast.And) else ast.And()
        return f"({ast.unparse(ast.BoolOp(swapped, node.values))})"
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return f"bool({ast.unparse(node.operand)})"
    if isinstance(node, ast.Return) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool):
        return f"return {not node.value.value}"
    return "pass" if isinstance(node, ast.Continue) else None


def bugs_in(module: str, source: str) -> list[Bug]:
    r"""Return every bug that can be planted in a module.

    Args:
        module: Its name, for the report.
        source: Its code.

    Returns:
        The bugs, in no order that matters.

    Examples:
        >>> [(bug.line, bug.before, bug.after) for bug in bugs_in("m.py", "x = 1\ny = x > 0\n")]
        [(2, 'x > 0', '(x >= 0)')]
    """
    raw = source.encode()
    starts = [0]
    for text in raw.splitlines(keepends=True):
        starts.append(starts[-1] + len(text))

    bugs = []
    for node in _nodes(ast.parse(source)):
        after = _replacement(node)
        if after is None or not isinstance(node, ast.expr | ast.stmt):
            continue
        first = starts[node.lineno - 1] + node.col_offset
        last = starts[(node.end_lineno or node.lineno) - 1] + (node.end_col_offset or 0)
        changed = raw[:first] + after.encode() + raw[last:]
        bugs.append(Bug(module, node.lineno, raw[first:last].decode(), after, changed.decode()))
    return bugs


def all_bugs() -> list[Bug]:
    """Return every bug that can be planted in the modules of :data:`TESTS`.

    Returns:
        The bugs, by module.
    """
    package = ROOT / "src" / "pytest_rhiza"
    return [bug for module in TESTS for bug in bugs_in(module, (package / module).read_text(encoding="utf-8"))]


def suite_passes(module: str, source: str | None) -> bool:
    """Run the tests meant for a module in a copy of the checkout.

    Args:
        module: A key of :data:`TESTS`.
        source: What to put in the module first, or None to leave it as it is.

    Returns:
        Whether they all passed. Running out of time is not passing.
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        copy = Path(folder)
        for name in COPIED:
            if (ROOT / name).is_dir():
                shutil.copytree(ROOT / name, copy / name, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy(ROOT / name, copy / name)
        changed = copy / "src" / "pytest_rhiza" / module
        if source is not None:
            changed.write_text(source, encoding="utf-8")

        # Ahead of the installed package, so the copy is what the tests and their children
        # import. Without coverage's variables, which would have every child measured.
        env = {name: value for name, value in os.environ.items() if not name.startswith("COV")}
        env |= {"PYTHONPATH": str(copy / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
        argv = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "--doctest-modules"]
        argv += [str(copy / "tests" / name) for name in TESTS[module]]
        # The examples in a helper count too. Not those in a check: pytest would run the check
        # itself as well, on this repository, and the Cargo one fails on that whatever is planted.
        if not module.startswith("checks/"):
            argv.append(str(changed))
        try:
            finished = subprocess.run(  # noqa: S603 - fixed argument list, no shell  # nosec B603
                argv, cwd=copy, env=env, check=False, capture_output=True, timeout=TIMEOUT
            )
        except subprocess.TimeoutExpired:
            return False
        return finished.returncode == 0


def _build_parser() -> argparse.ArgumentParser:
    """Build the argument parser.

    Returns:
        The parser.
    """
    parser = argparse.ArgumentParser(prog="scripts/planted_bugs.py", description="Count the planted bugs tests notice.")
    parser.add_argument("--jobs", type=int, default=os.cpu_count(), help="runs at a time (default: %(default)s)")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Plant the bugs and report.

    Args:
        argv: Command-line arguments, defaulting to :data:`sys.argv`.

    Returns:
        0 when enough bugs were noticed, 1 when too few were, and 2 when nothing could be
        measured because tests already fail without one.
    """
    args = _build_parser().parse_args(argv)

    with ThreadPoolExecutor(args.jobs) as pool:
        # A test that fails anyway would count every bug as noticed.
        failing = [
            module
            for module, passed in zip(TESTS, pool.map(suite_passes, TESTS, [None] * len(TESTS)), strict=True)
            if not passed
        ]
        if failing:
            print(f"error: tests fail with no bug planted, for: {', '.join(failing)}", file=sys.stderr)
            return 2

        bugs = all_bugs()
        passed = list(pool.map(suite_passes, [bug.module for bug in bugs], [bug.source for bug in bugs]))

    missed = [bug for bug, unnoticed in zip(bugs, passed, strict=True) if unnoticed]
    share = 1 - len(missed) / len(bugs)
    print(f"{len(bugs) - len(missed)} of {len(bugs)} planted bugs noticed ({share:.0%})")
    for bug in missed:
        print(f"  missed  src/pytest_rhiza/{bug.module}:{bug.line}  {bug.before}  ->  {bug.after}")
    if share < REQUIRED:
        print(f"error: at least {REQUIRED:.0%} have to be noticed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised by running the script, not the suite
    sys.exit(main())
