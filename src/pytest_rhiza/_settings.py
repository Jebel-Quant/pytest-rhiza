"""The checks' own settings, from ``[tool.pytest-rhiza]`` in ``pyproject.toml``.

The other settings are environment variables, which hold neither lists nor tables well. These
belong to the project and are reviewed with it, so they stand in its manifest (rhiza#2098).

A wrong setting fails the check that reads it. Ignored instead, a misspelt name would switch
a rule off, and the run would stay green.
"""

from __future__ import annotations

import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import pytest

from pytest_rhiza._toml import TomlTable

TABLE = "tool.pytest-rhiza"


class Setting(NamedTuple):
    """What a setting may hold, and what counts without it."""

    accepts: Callable[[object], bool]
    expected: str
    default: object


def _is_layers(value: object) -> bool:
    """Return whether a value is a list of lists of names.

    Examples:
        >>> _is_layers([["errors", "_logging"], ["risk"]])
        True
        >>> _is_layers(["errors", "risk"]), _is_layers([[1]]), _is_layers("risk")
        (False, False, False)
    """
    return isinstance(value, list) and all(
        isinstance(layer, list) and all(isinstance(name, str) for name in layer) for layer in value
    )


def _is_names(value: object) -> bool:
    """Return whether a value is a list of names.

    Examples:
        >>> _is_names(["tests/a.py"]), _is_names([]), _is_names("tests/a.py"), _is_names([1])
        (True, True, False, False)
    """
    return isinstance(value, list) and all(isinstance(name, str) for name in value)


def _is_limit(value: object) -> bool:
    """Return whether a value is a whole number above zero. TOML's ``true`` is none.

    Examples:
        >>> _is_limit(70), _is_limit(0), _is_limit(True), _is_limit("70")
        (True, False, False, False)
    """
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _is_file(value: object) -> bool:
    """Return whether a value names a file in the project.

    Examples:
        >>> [_is_file(value) for value in ("tests/public_api.txt", "../api.txt", "/api.txt", "", 1)]
        [True, False, False, False, False]
    """
    text = value if isinstance(value, str) else ""
    return bool(text) and not text.startswith("/") and not Path(text).is_absolute() and ".." not in Path(text).parts


_LIMIT = "a whole number above zero"
_NAMES = "a list of tests, files or folders, such as 'tests/test_a.py::test_b'"

KNOWN = {
    "import-layers": Setting(_is_layers, "a list of layers, lowest first, each a list of module names", []),
    "max-class-methods": Setting(_is_limit, _LIMIT, 35),
    "max-function-lines": Setting(_is_limit, _LIMIT, 70),
    "max-module-statements": Setting(_is_limit, _LIMIT, 350),
    "public-api": Setting(_is_file, "a file, relative to the repository", "tests/public_api.txt"),
    "tests-may-skip": Setting(_is_names, _NAMES, []),
    "tests-without-assertion": Setting(_is_names, _NAMES, []),
}
"""Every setting, by its name in the table."""


def _table(root: Path) -> object:
    """Return ``[tool.pytest-rhiza]`` as it is written, or an empty table without one."""
    manifest = root / "pyproject.toml"
    if not manifest.is_file():
        return {}
    try:
        data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        pytest.fail(f"cannot read the settings: pyproject.toml is not valid TOML: {error}", pytrace=False)
    tool = data.get("tool", {})
    return tool.get("pytest-rhiza", {}) if isinstance(tool, dict) else {}


def read_settings(root: Path) -> TomlTable:
    """Return the project's settings, and fail the check if one is unknown or malformed.

    Args:
        root: Repository root.

    Returns:
        Every setting by name, with its default where the project wrote none.
    """
    table = _table(root)
    if not isinstance(table, dict):
        pytest.fail(f"{TABLE} in pyproject.toml has to be a table", pytrace=False)
    wrong = [
        f"{name!r} has to be {KNOWN[name].expected}" if name in KNOWN else f"{name!r} is not a setting"
        for name, value in table.items()
        if name not in KNOWN or not KNOWN[name].accepts(value)
    ]
    if wrong:
        pytest.fail(f"[{TABLE}] in pyproject.toml: {'; '.join(wrong)}. Known: {', '.join(KNOWN)}", pytrace=False)
    return {name: setting.default for name, setting in KNOWN.items()} | table
