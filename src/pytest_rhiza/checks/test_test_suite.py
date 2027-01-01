"""Tests for a Python project's own tests: each one checks something, and none is switched off.

Coverage counts a line as tested once a test has run it. A test without an assertion runs just
as many lines, and notices nothing. A skipped test does not even run, under a green result.

The rules come from ``moFinOpt``, which wrote them for its own tests. Collected by name:
``pytest --pyargs pytest_rhiza.checks.test_test_suite``.

It reads the files in ``tests`` without running them. Those the rhiza template owns are left
out, since a project cannot fix them. Exceptions are listed by name in ``[tool.pytest-rhiza]``,
and one that nothing needs any more has to go.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest

from pytest_rhiza._settings import TABLE, read_settings
from pytest_rhiza._skips import strict_requested, unmeasured
from pytest_rhiza._sources import parsed_files
from pytest_rhiza._test_suite import Found, idle_tests, switched_off, without_allowed


@pytest.fixture(scope="module")
def suite(root: Path, pytestconfig: pytest.Config) -> dict[str, ast.Module]:
    """Return the project's own test files, parsed, by their path."""
    strict = strict_requested(bool(pytestconfig.getoption("rhiza_strict")), os.environ)
    trees = parsed_files(root, [root / "tests"], strict=strict)
    if not trees:
        unmeasured("no Python files of the project's own in tests")
    return {file.relative_to(root).as_posix(): tree for file, tree in trees.items()}


def _assert_none(root: Path, found: list[Found], setting: str, advice: str) -> None:
    """Fail with every place that is not allowed, and every allowed name that covers none.

    Args:
        root: Repository root.
        found: The places that break the rule.
        setting: The name of the list of exceptions.
        advice: What is wrong with those places, and what to do instead.
    """
    left, unused = without_allowed(found, read_settings(root)[setting])
    assert not left, (
        f"{len(left)} {advice}: {', '.join(f'{place.name} (line {place.line})' for place in left)}. "
        f"To keep one on purpose, add its name, its file or its folder to {setting} in [{TABLE}]."
    )
    assert not unused, f"remove from {setting} in [{TABLE}], since nothing there needs it: {', '.join(unused)}."


def test_every_test_checks_something(root: Path, suite: dict[str, ast.Module]) -> None:
    """Itself, or through a helper or a fixture."""
    _assert_none(root, idle_tests(suite), "tests-without-assertion", "test(s) that check nothing; add an assertion")


def test_no_test_is_switched_off(root: Path, suite: dict[str, ast.Module]) -> None:
    """Neither skipped, nor expected to fail, nor left out when pytest collects the tests."""
    _assert_none(root, switched_off(suite), "tests-may-skip", "place(s) that switch a test off; fix or delete it")
