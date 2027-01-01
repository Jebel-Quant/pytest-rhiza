"""Finding tests left out by a project's pytest settings, for ``checks/test_test_suite.py``.

The options in ``addopts`` count for every run, so a test that ``--deselect`` or ``--ignore``
names there never runs, and nothing in the test itself says so (#301).
"""

from __future__ import annotations

import configparser
import posixpath
import shlex
import tomllib
from collections.abc import Callable, Iterable, Iterator
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

import pytest

from pytest_rhiza._toml import TomlTable


def _ini(text: str, section: str) -> TomlTable | None:
    r"""Return a section of an ini file, or None without it.

    Examples:
        >>> _ini("[pytest]\naddopts = -ra\n  -q\n", "pytest")
        {'addopts': '-ra\n-q'}
        >>> _ini("[tox]\n", "pytest") is None
        True
    """
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.read_string(text)
    return dict(parser[section]) if section in parser else None


def _manifest(text: str) -> TomlTable | None:
    r"""Return pytest's table in a ``pyproject.toml``, or None without it. An empty ``[tool.pytest]`` is none.

    Examples:
        >>> _manifest("[tool.pytest.ini_options]\naddopts = '-q'"), _manifest("[tool.pytest]\naddopts = ['-q']")
        ({'addopts': '-q'}, {'addopts': ['-q']})
    """
    table = tomllib.loads(text).get("tool", {}).get("pytest", {})
    found: TomlTable | None = table.get("ini_options", table or None)
    return found


_FILES: dict[str, Callable[[str], TomlTable | None]] = {
    "pytest.toml": lambda text: tomllib.loads(text).get("pytest", {}),
    ".pytest.toml": lambda text: tomllib.loads(text).get("pytest", {}),
    "pytest.ini": lambda text: _ini(text, "pytest") or {},
    ".pytest.ini": lambda text: _ini(text, "pytest") or {},
    "pyproject.toml": _manifest,
    "tox.ini": lambda text: _ini(text, "pytest"),
    "setup.cfg": lambda text: _ini(text, "tool:pytest"),
}
"""Where pytest looks for its settings, in its order. It uses the first with any, and no other."""


def _addopts(root: Path) -> tuple[str, list[str]]:
    """Return the settings file pytest uses, and the options it adds to every run."""
    for name, read in _FILES.items():
        if not (root / name).is_file():
            continue
        try:
            table = read((root / name).read_text(encoding="utf-8"))
            if table is not None:
                options = table.get("addopts", [])
                return name, shlex.split(options) if isinstance(options, str) else options
        except (ValueError, configparser.Error) as error:
            pytest.fail(f"cannot read pytest's settings in {name}: {error}", pytrace=False)
    return "", []


def _values(options: list[str], wanted: str) -> Iterator[str]:
    """Yield each value of an option, without a slash at the end or ``./`` in front.

    Examples:
        >>> list(_values(["--ignore=a/", "-q", "--ignore", "./b", "--ignore-glob=c"], "--ignore"))
        ['a', 'b']
    """
    for option, following in zip(options, [*options[1:], ""], strict=False):
        name, equals, value = option.partition("=")
        if name == wanted:
            yield posixpath.normpath(value if equals else following)


def _outermost(file: str, patterns: list[str], matches: Callable[[str, str], bool]) -> Iterator[str]:
    """Yield the outermost folder around a file that a pattern matches, or the file itself.

    Examples:
        >>> list(_outermost("tests/a/b/test_c.py", ["tests/a*"], fnmatch))
        ['tests/a']
    """
    path = PurePosixPath(file)
    places = [place.as_posix() for place in (*reversed(path.parents), path)]
    yield from [place for place in places if any(matches(place, pattern) for pattern in patterns)][:1]


def left_out(root: Path, files: Iterable[str]) -> tuple[str, list[str]]:
    """Return what pytest's settings leave out of every run.

    Args:
        root: Repository root.
        files: The files with a test in them. Ignoring any other, such as test data, is fine.

    Returns:
        The settings file, and the names of the tests, files and folders.
    """
    name, options = _addopts(root)
    ignored = list(_values(options, "--ignore"))
    globs = list(_values(options, "--ignore-glob"))
    found = set(_values(options, "--deselect"))
    for file in files:
        found.update(_outermost(file, ignored, str.__eq__), _outermost(file, globs, fnmatch))
    return name, sorted(found)
