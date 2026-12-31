"""Finding imports of private names, for :mod:`pytest_rhiza.checks.test_imports`.

Ruff has a rule with this purpose, ``PLC2701``, but it leaves out imports within one package,
which is where nearly all of them are.

Two things look alike in an import and are not. ``from ._http import _get`` reaches for a name
its module keeps to itself. ``from . import _http`` uses a private module inside the package it
is private to, which is what such a module is for. Only the files tell them apart.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path


def _is_module(path: Path) -> bool:
    """Return whether a path without its suffix is a module or a package.

    Examples:
        >>> import pytest_rhiza
        >>> here = Path(pytest_rhiza.__file__).parent
        >>> _is_module(here / "_imports"), _is_module(here / "checks"), _is_module(here / "nothing")
        (True, True, False)
    """
    return path.is_dir() or path.with_name(f"{path.name}.py").is_file()


def origins(node: ast.ImportFrom, file: Path, roots: list[Path]) -> list[Path]:
    """Return where the project keeps the module an import reads from.

    Args:
        node: The ``from ... import ...`` statement.
        file: The file it is in.
        roots: The folders absolute imports start from, in order.

    Returns:
        Its paths without the suffix; none if it is not the project's own.
    """
    parts = node.module.split(".") if node.module else []
    if node.level:
        return [file.parents[node.level - 1].joinpath(*parts)]
    starts = (root.joinpath(*parts) for root in roots)
    return [path for path in starts if _is_module(path)]


def _is_private(name: str) -> bool:
    """Return whether a name is private. One such as ``__version__`` is not.

    Examples:
        >>> [_is_private(name) for name in ("_get", "get", "__version__")]
        [True, False, False]
    """
    return name.startswith("_") and not name.startswith("__")


def private_imports(tree: ast.Module, file: Path, roots: list[Path]) -> Iterator[tuple[int, str]]:
    """Yield each private name a file imports from another module of the project.

    Args:
        tree: The parsed file.
        file: Its path.
        roots: The folders absolute imports start from, besides the file's own.

    Yields:
        The line, and the name with the module it comes from.
    """
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        found = origins(node, file, [*roots, file.parent])
        for alias in node.names:
            if found and _is_private(alias.name) and not any(_is_module(path / alias.name) for path in found):
                yield alias.lineno, f"{alias.name} from {'.' * node.level}{node.module or ''}"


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
