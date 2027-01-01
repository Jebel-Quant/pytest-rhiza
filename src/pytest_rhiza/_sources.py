"""Finding and parsing a project's own Python files, for the checks that read them."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

from pytest_rhiza._notices import notice
from pytest_rhiza._skips import unmeasured
from pytest_rhiza._source_folder import (
    DOCTEST_EXCLUDE_ENV,
    RHIZA_ENV_PATH,
    doctest_folders,
    excluded_files,
    missing_folders,
    read_rhiza_env,
)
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


def parsed_files(root: Path, folders: list[Path], *, strict: bool) -> dict[Path, ast.Module]:
    """Return the project's own Python files in some folders, parsed, and warn about the others.

    Left out are files the rhiza template owns, and those that are not valid Python. Code for a
    newer Python than this one is not valid either, and would go unread under a passing check.
    So strict mode accepts only the files the project itself calls data (#287).

    Args:
        root: Repository root.
        folders: Folders below it. One named twice is read once.
        strict: Whether strict mode is on.

    Returns:
        The syntax tree of each file, in order.
    """
    parsed: dict[Path, ast.Module] = {}
    unread: list[Path] = []
    invalid = f"not valid for Python {sys.version_info.major}.{sys.version_info.minor}"
    for file in own_files(root, dict.fromkeys(python_files(folders))):
        try:
            parsed[file] = ast.parse(file.read_bytes())
        except (SyntaxError, ValueError):
            unread.append(file)
    data = excluded_files(root, folders)[0]
    if strict and not data.issuperset(unread):
        unmeasured(
            f"{invalid}: {_names(root, [file for file in unread if file not in data])}. "
            f"Name files that are data, such as templates, in {DOCTEST_EXCLUDE_ENV}"
        )
    if unread:
        notice(f"not checked, because they are {invalid}: {_names(root, unread)}")
    return parsed


def _names(root: Path, files: list[Path]) -> str:
    """Return the files as a list to print, relative to the root."""
    return ", ".join(file.relative_to(root).as_posix() for file in files)
