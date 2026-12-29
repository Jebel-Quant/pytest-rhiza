"""Where a project's Python lives, and the retired file that used to say so.

Two questions, one answer, and they were tangled into the doctest runner until #60:
:func:`doctest_folders` resolves which folders a repository's examples live in, and
:func:`read_rhiza_env` is the compatibility rung that resolution still has to consult.

**Why this is its own module.** ``checks/test_docstrings.py`` had grown to 511 lines — the
largest in the tree, the lowest maintainability index in it (radon A 40.70 against a median
above 60), and the home of the only B-ranked block in ``src``. The cause was two unrelated
jobs in one file: running ``doctest`` over discovered modules, which is what the check *is*,
and parsing a legacy ``.rhiza/.env``, which is a migration concern that happens to feed it.

That second job is also the one with an end date, which is the stronger argument for the
boundary. rhiza retired ``.rhiza/.env`` at v1.4 in favour of ``[tool.rhiza-task]
source-folder``; this rung exists only for repositories that have not migrated. When the
last of them has, closing that out should be deleting a file, not unpicking a parser from a
doctest runner.

**Why it is not under ``checks/``.** A module there is one a consumer can name on a
``pytest --pyargs`` command line, whether or not it holds tests — the same reason
:mod:`pytest_rhiza._bumpversion` sits beside the package rather than inside it. Private
module, public names, as in :mod:`pytest_rhiza._process` and :mod:`pytest_rhiza._fences`.

**The precedence, in one place.** ``RHIZA_DOCTEST_FOLDERS``, then ``SOURCE_FOLDER`` from
``.rhiza/.env``, then ``src``. Nothing sets the variable for you: ``rhiza-task``
deliberately does not export it, so a consumer whose Python lives outside its source root
wraps the gate to pass its own ``source_folder``. That indirection exists because the gate
once resolved ``src`` and nothing else, so a project keeping Python elsewhere had its
examples silently skipped — rhiza's own repo being the extreme case, with no ``src/`` at all
and 23 unchecked examples in ``utils/`` (#1517).
"""

from __future__ import annotations

import os
from pathlib import Path

from pytest_rhiza._toml import TomlTable

# Read .rhiza/.env at collection time (no environment side-effects).
RHIZA_ENV_PATH = Path(".rhiza/.env")

# Whitespace-separated. Exported by whatever wraps the gate — `rhiza-task` does not set
# it, so an unset variable means "fall back", not "misconfigured".
DOCTEST_FOLDERS_ENV = "RHIZA_DOCTEST_FOLDERS"

# Whitespace-separated paths or patterns below the repository root (#212).
DOCTEST_EXCLUDE_ENV = "RHIZA_DOCTEST_EXCLUDE"


def read_rhiza_env(path: Path) -> dict[str, str]:
    r"""Parse the ``KEY=value`` lines of a legacy ``.rhiza/.env``, if it is there.

    This replaces ``dotenv_values`` from python-dotenv, which was a runtime dependency of
    every rhiza-managed repo for the sake of one lookup — ``SOURCE_FOLDER``, on the
    compatibility rung described in this module's docstring (#53). The file is written by
    rhiza v1.3 and earlier, so its shape is known: ``KEY=value`` lines, comments, and
    occasionally an ``export`` prefix. That is a much smaller grammar than dotenv
    implements, and it is the whole grammar this rung has ever needed.

    A line that does not parse is skipped rather than raised on, for the same reason
    ``budget`` in :mod:`pytest_rhiza._process` falls back instead of raising: this is a
    compatibility path into a file the current toolchain no longer writes, and a stray
    line in it must not be able to fail every check in the repository.

    Args:
        path: The ``.rhiza/.env`` to read.

    Returns:
        The parsed mapping, empty when the file is absent or unreadable.

    Examples:
        A missing file is the common case rather than an error — every repo on v1.4 or
        later is this case:

        >>> import tempfile
        >>> root = Path(tempfile.mkdtemp())
        >>> read_rhiza_env(root / ".rhiza" / ".env")
        {}

        Blank lines and comments are ignored, ``export`` is tolerated, and quotes around
        the value are stripped:

        >>> env = root / ".env"
        >>> _ = env.write_text(
        ...     "# where the python lives\n"
        ...     "\n"
        ...     'export SOURCE_FOLDER="utils"\n'
        ...     "OTHER = 'spaced'\n"
        ... )
        >>> read_rhiza_env(env) == {"SOURCE_FOLDER": "utils", "OTHER": "spaced"}
        True

        A line with no ``=``, and one with no name, are both skipped rather than raised
        on — and skipping them does not stop the lines around them being read:

        >>> _ = env.write_text("BROKEN\n=novalue\nSOURCE_FOLDER=src\n")
        >>> read_rhiza_env(env)
        {'SOURCE_FOLDER': 'src'}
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


def _configured_names(values: TomlTable) -> list[str]:
    """Return the folder names the precedence settles on, whether or not they exist.

    Args:
        values: The parsed ``.rhiza/.env`` mapping.

    Returns:
        The names in ``RHIZA_DOCTEST_FOLDERS``, else ``SOURCE_FOLDER``, else ``src``.
    """
    return os.environ.get(DOCTEST_FOLDERS_ENV, "").split() or [values.get("SOURCE_FOLDER") or "src"]


def doctest_folders(root: Path, values: TomlTable) -> list[Path]:
    """Return the existing folders whose docstrings should be doctested.

    Args:
        root: The repository root.
        values: The parsed ``.rhiza/.env`` mapping.

    Returns:
        Each configured folder that exists, in order, without duplicates.

    Examples:
        The precedence is the whole point of this function, so it is worth one runnable
        example per rung. The environment is saved and restored because these lines
        execute in whatever process is running the doctests.

        >>> import os, tempfile
        >>> root = Path(tempfile.mkdtemp())
        >>> _ = (root / "src").mkdir()
        >>> _ = (root / "utils").mkdir()
        >>> saved = os.environ.pop(DOCTEST_FOLDERS_ENV, None)

        The variable wins, is whitespace-separated, and leaves out what does not exist —
        :func:`missing_folders` is what names those:

        >>> os.environ[DOCTEST_FOLDERS_ENV] = "src utils nope"
        >>> [p.name for p in doctest_folders(root, {})]
        ['src', 'utils']

        Unset, it falls back to ``SOURCE_FOLDER`` from ``.rhiza/.env``:

        >>> del os.environ[DOCTEST_FOLDERS_ENV]
        >>> [p.name for p in doctest_folders(root, {"SOURCE_FOLDER": "utils"})]
        ['utils']

        …and to ``src`` when that is absent too:

        >>> [p.name for p in doctest_folders(root, {})]
        ['src']

        Duplicates collapse, so a folder named twice is walked once:

        >>> os.environ[DOCTEST_FOLDERS_ENV] = "src src"
        >>> [p.name for p in doctest_folders(root, {})]
        ['src']

        Nothing configured that exists yields an empty list, which is what makes
        :func:`test_doctests` skip rather than pass vacuously:

        >>> os.environ[DOCTEST_FOLDERS_ENV] = "nope"
        >>> doctest_folders(root, {})
        []

        >>> _ = os.environ.pop(DOCTEST_FOLDERS_ENV, None)
        >>> if saved is not None:
        ...     os.environ[DOCTEST_FOLDERS_ENV] = saved
    """
    folders: list[Path] = []
    for name in _configured_names(values):
        path = root / name
        if path.is_dir() and path not in folders:
            folders.append(path)
    return folders


def missing_folders(root: Path, values: TomlTable) -> list[str]:
    """Return the configured folders that do not exist, as they were spelled.

    The complement of :func:`doctest_folders`. A misspelt name among several used to leave
    the run without a trace, so its examples went unchecked under a green gate (#158).

    Args:
        root: The repository root.
        values: The parsed ``.rhiza/.env`` mapping.

    Returns:
        Each configured name that is not a directory, in order, without duplicates.

    Examples:
        >>> import os, tempfile
        >>> root = Path(tempfile.mkdtemp())
        >>> _ = (root / "src").mkdir()
        >>> saved = os.environ.pop(DOCTEST_FOLDERS_ENV, None)

        >>> os.environ[DOCTEST_FOLDERS_ENV] = "src scirpts scirpts"
        >>> missing_folders(root, {})
        ['scirpts']

        >>> _ = os.environ.pop(DOCTEST_FOLDERS_ENV, None)
        >>> if saved is not None:
        ...     os.environ[DOCTEST_FOLDERS_ENV] = saved
    """
    return [name for name in dict.fromkeys(_configured_names(values)) if not (root / name).is_dir()]


def configured_label(values: TomlTable) -> str:
    """Return the folder spec as it was configured, for the skip message.

    The skip has to name what was *asked for* rather than what was found — "no doctest
    folder found (looked for: utils)" is actionable and "no doctest folder found" is not.
    That means re-reading the same precedence :func:`doctest_folders` applied, which is
    why this is a function rather than a local.

    Args:
        values: The parsed ``.rhiza/.env`` mapping.

    Returns:
        The environment variable, else ``SOURCE_FOLDER``, else ``src``.
    """
    return os.environ.get(DOCTEST_FOLDERS_ENV) or values.get("SOURCE_FOLDER") or "src"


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
    """Return a file as the walk of each tested folder holding it spells it.

    The walk leaves files out by comparing paths, and ``src/../src/a.py`` equals none it
    finds: the file was reported as left out and tested all the same (#231).

    Args:
        path: The file, which may be spelled with ``..``.
        folders: The folders being tested, which may be too.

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


def excluded_files(root: Path, folders: list[Path]) -> tuple[frozenset[Path], list[str]]:
    """Return the files ``RHIZA_DOCTEST_EXCLUDE`` leaves out, and its entries that match none.

    A package may ship Python files that are data, such as templates, which cannot be
    imported. The project names them; guessing from a syntax error would also leave out a
    module that is really broken (#212).

    Args:
        root: The repository root.
        folders: The folders being tested, from :func:`doctest_folders`.

    Returns:
        The files left out of those folders, and each entry matching no file in them, as it
        was spelled.

    Examples:
        >>> import os, tempfile
        >>> root = Path(tempfile.mkdtemp())
        >>> for name in ("src/pkg/a.py", "src/pkg/templates/job.py", "docs/conf.py"):
        ...     (root / name).parent.mkdir(parents=True, exist_ok=True)
        ...     (root / name).touch()
        >>> saved = os.environ.pop(DOCTEST_EXCLUDE_ENV, None)
        >>> excluded_files(root, [root / "src"])
        (frozenset(), [])
        >>> os.environ[DOCTEST_EXCLUDE_ENV] = "src/*/templates docs /nope"
        >>> files, unmatched = excluded_files(root, [root / "src"])
        >>> [path.name for path in files], unmatched
        (['job.py'], ['docs', '/nope'])
        >>> _ = os.environ.pop(DOCTEST_EXCLUDE_ENV, None)
        >>> if saved is not None:
        ...     os.environ[DOCTEST_EXCLUDE_ENV] = saved
    """
    files: set[Path] = set()
    unmatched: list[str] = []
    for entry in dict.fromkeys(os.environ.get(DOCTEST_EXCLUDE_ENV, "").split()):
        found = {walked for path in _matching_files(root, entry) for walked in _as_walked(path, folders)}
        files |= found
        if not found:
            unmatched.append(entry)
    return frozenset(files), unmatched
