"""Tests for the size of a Python project's functions, classes and modules.

Code grows a few lines at a time, and no single change is the one that makes it hard to read.
A limit names the moment to split it. The defaults are generous, and a project can set its own
in ``[tool.pytest-rhiza]``: a lower one to keep what it has, or a higher one it can defend.

The limits come from ``moFinOpt``, which set them for its own code. Collected by name:
``pytest --pyargs pytest_rhiza.checks.test_code_size``.

It reads the project's source folders, the same as :mod:`pytest_rhiza.checks.test_docstrings`.
Documentation does not count.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest

from pytest_rhiza._code_size import Size, class_methods, function_lines, module_statements
from pytest_rhiza._findings import Places
from pytest_rhiza._settings import TABLE, read_settings
from pytest_rhiza._skips import strict_requested
from pytest_rhiza._sources import parsed_files, source_folders


@pytest.fixture(scope="module")
def source(root: Path, pytestconfig: pytest.Config) -> dict[str, ast.Module]:
    """Return the project's own source files, parsed, by their path."""
    strict = strict_requested(bool(pytestconfig.getoption("rhiza_strict")), os.environ)
    trees = parsed_files(root, source_folders(root, strict=strict), strict=strict)
    if not trees:
        pytest.skip("no Python files in the source folders")
    return {file.relative_to(root).as_posix(): tree for file, tree in trees.items()}


def _assert_within(root: Path, setting: str, sizes: list[tuple[str, Size]], unit: str) -> None:
    """Fail with everything above a limit.

    Args:
        root: Repository root.
        setting: The name of the limit.
        sizes: What was measured, each with its file.
        unit: What the sizes count.
    """
    limit = read_settings(root)[setting]
    found = [f"{file}:{size.line}: {size.name} has {size.size}" for file, size in sizes if size.size > limit]
    assert not found, Places(
        f"{len(found)} above the limit of {limit} {unit}, documentation not counted: ",
        found,
        f". Split it. {setting} in [{TABLE}] sets another limit.",
    )


def test_functions_stay_short(root: Path, source: dict[str, ast.Module]) -> None:
    """Up to ``max-function-lines``."""
    sizes = [(file, size) for file, tree in source.items() for size in function_lines(tree)]
    _assert_within(root, "max-function-lines", sizes, "lines in a function")


def test_classes_stay_small(root: Path, source: dict[str, ast.Module]) -> None:
    """Up to ``max-class-methods``."""
    sizes = [(file, size) for file, tree in source.items() for size in class_methods(tree)]
    _assert_within(root, "max-class-methods", sizes, "methods in a class")


def test_modules_stay_small(root: Path, source: dict[str, ast.Module]) -> None:
    """Up to ``max-module-statements``."""
    sizes = [(file, Size(1, "the module", module_statements(tree))) for file, tree in source.items()]
    _assert_within(root, "max-module-statements", sizes, "statements in a module")
