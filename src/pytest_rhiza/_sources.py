"""Finding and parsing a project's own Python files, for the checks that read them."""

from __future__ import annotations

import ast
from pathlib import Path

from pytest_rhiza._notices import notice
from pytest_rhiza._template import own_files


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
