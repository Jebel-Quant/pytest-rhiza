"""Where a project's Python lives, and which of its files are data.

Apart from :mod:`pytest_rhiza._sources`, which reads the files, because ``.rhiza/.env`` has an end
date: rhiza retired it at v1.4 in favour of ``[tool.rhiza-task] source-folder``. Once the last
project has migrated, that part can go.

**The precedence:** ``RHIZA_DOCTEST_FOLDERS``, then ``SOURCE_FOLDER`` from ``.rhiza/.env``, then
``src``. ``rhiza-task`` sets the variable to the project's ``source_folder``, so it is unset only when
pytest is called directly. The variables are named after the doctests, which pytest itself runs now.
The names stay, because projects and ``rhiza-task`` set them.
"""

from __future__ import annotations

import os
from pathlib import Path

from pytest_rhiza._toml import TomlTable

RHIZA_ENV_PATH = Path(".rhiza/.env")

# Separated by whitespace.
DOCTEST_FOLDERS_ENV = "RHIZA_DOCTEST_FOLDERS"

# Paths or patterns below the repository root, separated by whitespace (#212).
DOCTEST_EXCLUDE_ENV = "RHIZA_DOCTEST_EXCLUDE"


def read_rhiza_env(path: Path) -> dict[str, str]:
    r"""Parse the ``KEY=value`` lines of a legacy ``.rhiza/.env``, if it is there.

    Instead of python-dotenv, which was a dependency of every project for this one lookup (#53).
    A line that does not parse is passed over: nothing writes this file any more, and a stray line
    in it must not fail every check.

    Args:
        path: The ``.rhiza/.env`` to read.

    Returns:
        The parsed mapping, empty when the file is absent or unreadable.

    Examples:
        >>> import tempfile
        >>> env = Path(tempfile.mkdtemp()) / ".env"
        >>> read_rhiza_env(env)
        {}
        >>> _ = env.write_text("# a comment\n\nexport SOURCE_FOLDER='utils'\nBROKEN\n=novalue\n")
        >>> read_rhiza_env(env)
        {'SOURCE_FOLDER': 'utils'}
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}

    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.removeprefix("export ").lstrip().partition("=")
        if not separator or not key.strip():
            continue
        values[key.strip()] = value.strip().strip("\"'")
    return values


def configured_folders(root: Path, values: TomlTable) -> tuple[list[Path], list[str]]:
    """Return the source folders that exist, and the names of those that do not.

    Args:
        root: The repository root.
        values: The parsed ``.rhiza/.env`` mapping.

    Returns:
        The folders and the names, each in order and without duplicates.

    Examples:
        >>> import pytest, tempfile
        >>> root = Path(tempfile.mkdtemp())
        >>> (root / "src").mkdir()
        >>> with pytest.MonkeyPatch.context() as patch:
        ...     patch.setenv(DOCTEST_FOLDERS_ENV, "src typo src")
        ...     folders, missing = configured_folders(root, {"SOURCE_FOLDER": "lib"})
        ...     patch.delenv(DOCTEST_FOLDERS_ENV)
        ...     configured_folders(root, {"SOURCE_FOLDER": "lib"}), configured_folders(root, {})[1]
        (([], ['lib']), [])
        >>> [folder.name for folder in folders], missing
        (['src'], ['typo'])
    """
    named = os.environ.get(DOCTEST_FOLDERS_ENV, "").split() or [values.get("SOURCE_FOLDER") or "src"]
    names = list(dict.fromkeys(named))
    existing = [root / name for name in names if (root / name).is_dir()]
    return existing, [name for name in names if not (root / name).is_dir()]


def _matching_files(root: Path, entry: str) -> list[Path]:
    """Return the Python files one exclusion names: a file, a folder's content or a pattern.

    Args:
        root: The repository root.
        entry: A path or pattern relative to it.

    Returns:
        The files, or an empty list for an entry :meth:`~pathlib.Path.glob` does not accept,
        such as an absolute path.
    """
    try:
        matches = list(root.glob(entry))
    except (ValueError, IndexError, NotImplementedError):
        return []
    inside = [path for match in matches if match.is_dir() for path in match.rglob("*.py")]
    return inside + [match for match in matches if match.suffix == ".py" and match.is_file()]


def _as_walked(path: Path, folders: list[Path]) -> set[Path]:
    """Return a file as the walk of each folder holding it spells it.

    Files are left out by comparing paths, and ``src/../src/a.py`` equals none the walk finds (#231).

    Args:
        path: The file, which may be spelled with ``..``.
        folders: The folders being read, which may be too.

    Returns:
        One path for each of those folders the file is in.

    Examples:
        >>> [path.as_posix() for path in _as_walked(Path("src/../src/a.py"), [Path("src")])]
        ['src/a.py']
        >>> _as_walked(Path("src/../docs/conf.py"), [Path("src")])
        set()
    """
    plain = Path(os.path.normpath(path))
    bases = [(folder, Path(os.path.normpath(folder))) for folder in folders]
    return {folder / plain.relative_to(base) for folder, base in bases if plain.is_relative_to(base)}


def excluded_files(root: Path, folders: list[Path]) -> set[Path]:
    """Return the files in some folders that ``RHIZA_DOCTEST_EXCLUDE`` names.

    A package may ship Python files that are data, such as templates. The project names them:
    guessing from a syntax error would also leave out a module that is really broken (#212).

    Args:
        root: The repository root.
        folders: The folders being read.

    Returns:
        The files.
    """
    entries = os.environ.get(DOCTEST_EXCLUDE_ENV, "").split()
    return {
        walked for entry in entries for path in _matching_files(root, entry) for walked in _as_walked(path, folders)
    }
