"""Finding and parsing a project's own Python files, for the checks that read them."""

from __future__ import annotations

import ast
from pathlib import Path

from pytest_rhiza._notices import notice
from pytest_rhiza._skips import unmeasured
from pytest_rhiza._source_folder import RHIZA_ENV_PATH, doctest_folders, missing_folders, read_rhiza_env
from pytest_rhiza._template import own_files


def source_folders(root: Path, *, strict: bool) -> list[Path]:
    """Return the project's source folders that exist, and say which do not.

    A misspelt one would leave its code unread under a passing check (#257). Strict mode is asked
    here because in lenient mode the rest is still judged, with a warning.

    Args:
        root: Repository root.
        strict: Whether strict mode is on.

    Returns:
        The folders, the same as :mod:`pytest_rhiza.checks.test_docstrings` reads.
    """
    values = read_rhiza_env(root / RHIZA_ENV_PATH)
    missing = missing_folders(root, values)
    if missing:
        said = f"source folder(s) not found: {', '.join(missing)}"
        if strict:
            unmeasured(said)
        notice(said)
    return doctest_folders(root, values)


def python_files(folders: list[Path]) -> list[Path]:
    """Return the Python files in some folders, without those below a hidden one.

    Args:
        folders: The folders to search.

    Returns:
        The files, each folder's in order.
    """
    return [
        path
        for folder in folders
        for path in sorted(folder.rglob("*.py"))
        if not any(part.startswith(".") for part in path.relative_to(folder).parts)
    ]


def parsed_files(root: Path, folders: list[Path]) -> dict[Path, ast.Module]:
    """Return the project's own Python files in some folders, parsed, and warn about the others.

    Left out are files the rhiza template owns, and those that are not valid Python.

    Args:
        root: Repository root.
        folders: Folders below it. One named twice is read once.

    Returns:
        The syntax tree of each file, in order.
    """
    parsed: dict[Path, ast.Module] = {}
    unread: list[str] = []
    for file in own_files(root, dict.fromkeys(python_files(folders))):
        try:
            parsed[file] = ast.parse(file.read_bytes())
        except (SyntaxError, ValueError):
            unread.append(file.relative_to(root).as_posix())
    if unread:
        notice(f"not checked, because they are not valid Python: {', '.join(unread)}")
    return parsed
