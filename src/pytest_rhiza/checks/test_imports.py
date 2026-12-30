"""Tests for what the modules of a Python project import from each other.

A leading underscore says that nothing outside the module uses a name, so it can be changed
without looking further. An import from another module makes that untrue.

The rule comes from ``rhiza-task``, which wrote it for its own modules. Collected by name:
``pytest --pyargs pytest_rhiza.checks.test_imports``.

It reads the project's source folders, the same as :mod:`pytest_rhiza.checks.test_docstrings`,
and ``tests``. Files the rhiza template owns are left out, since a project cannot fix those.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from pytest_rhiza._imports import private_imports, python_files
from pytest_rhiza._notices import notice
from pytest_rhiza._source_folder import RHIZA_ENV_PATH, doctest_folders, read_rhiza_env
from pytest_rhiza._template import own_files


def test_no_private_name_is_imported_from_another_module(root: Path) -> None:
    """A name that two modules use is not private, whatever it is called."""
    sources = doctest_folders(root, read_rhiza_env(root / RHIZA_ENV_PATH))
    files = own_files(root, python_files(list(dict.fromkeys([*sources, root / "tests"]))))
    if not files:
        pytest.skip("no Python files in the source folders or in tests")

    found: list[str] = []
    unread: list[str] = []
    for file in files:
        name = file.relative_to(root).as_posix()
        try:
            tree = ast.parse(file.read_bytes())
        except (SyntaxError, ValueError):
            unread.append(name)
            continue
        found += [f"{name}:{line}: {what}" for line, what in private_imports(tree, file, [*sources, root])]

    if unread:
        notice(f"not checked, because they are not valid Python: {', '.join(unread)}")
    listed = "\n  ".join(found)
    assert not found, (
        f"{len(found)} private name(s) imported from another module:\n  {listed}\n"
        f"Remove the underscore. In a public module, move the name to a private one first, "
        f"so that it does not become part of the public API."
    )
