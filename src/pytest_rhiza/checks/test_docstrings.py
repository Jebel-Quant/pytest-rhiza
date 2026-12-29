"""Tests for module docstrings using doctest.

Ported from ``jebel-quant/rhiza`` at 89f9298, where bundle ``python-core`` synced it
to ``.rhiza/tests/test_docstrings.py``. It now arrives installed, and is collected by name:
``pytest --pyargs pytest_rhiza.checks.test_docstrings``.

Automatically discovers all packages and runs doctests for each.

**Scope lives next door.** Which folders are searched — ``RHIZA_DOCTEST_FOLDERS``, then
``SOURCE_FOLDER`` from a legacy ``.rhiza/.env``, then ``src`` — is resolved by
:mod:`pytest_rhiza._source_folder`, which also holds the reasons that ladder has three
rungs. It moved out in #60: it is a migration concern with an end date, while running
``doctest`` over what it returns is what this module *is*. What remains here is the walk,
the measurement and the tally.

**Two layouts, deliberately.** A folder may hold packages (``src/mypkg/__init__.py``) or
loose files (``utils/link_dogfood.py``), at its top level or in subfolders with no
``__init__.py`` (``scripts/release/notes.py``, ``src/namespace/module.py``). All carry
docstrings worth checking, so all are discovered (#174).

**What an import failure means depends on whose fault it is.** A module whose import
stops at a *third-party* module that is not installed is warned about and skipped — an
optional extra absent from the gate's environment is not a defect in the code under test.
Its examples did not run either, though, so ``--rhiza-strict`` fails naming it (#159).
Any other failure **fails the gate**: a missing sibling, a name that no longer exists, an
incompatible dependency, or anything else a module or script raises on import,
``SystemExit`` included. Skipping those meant every doctest in that module left the run
while the gate stayed green (#116 for packages, #129 for loose scripts). Each is recorded
and the walk goes on, so one bad module does not hide what the others have to say (#166).
"""

from __future__ import annotations

import doctest
import importlib
import importlib.util
import logging
import os
import sys
import warnings
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from pytest_rhiza._skips import strict_requested, unmeasured
from pytest_rhiza._source_folder import (
    RHIZA_ENV_PATH,
    configured_label,
    doctest_folders,
    missing_folders,
    read_rhiza_env,
)


def _is_local(module_name: str, roots: list[Path]) -> bool:
    """Return whether ``module_name`` belongs to a package or module under one of ``roots``.

    A directory without ``__init__.py`` does not count by itself: a namespace such as
    ``google`` may be shared with an installed distribution, so its presence does not say
    whose the missing part is.

    Args:
        module_name: The dotted name of the module that could not be found.
        roots: The directories the tested folders' modules are importable from.

    Returns:
        True when the name, or anything it is nested in, is a package or a module there.

    Examples:
        >>> import tempfile
        >>> root = Path(tempfile.mkdtemp())
        >>> for name in ("pkg/__init__.py", "ns/inner/__init__.py", "single.py"):
        ...     (root / name).parent.mkdir(parents=True, exist_ok=True)
        ...     (root / name).touch()
        >>> [_is_local(name, [root]) for name in ("pkg.gone", "ns.inner.gone", "single.gone")]
        [True, True, True]
        >>> [_is_local(name, [root]) for name in ("ns.gone", "plotly.express")]
        [False, False]
    """
    parts = module_name.split(".")
    prefixes = [Path(*parts[: depth + 1]) for depth in range(len(parts))]
    return any(
        (root / prefix / "__init__.py").is_file() or (root / prefix.parent / f"{prefix.name}.py").is_file()
        for root in roots
        for prefix in prefixes
    )


def _is_missing_third_party(error: ImportError, module_name: str, roots: list[Path]) -> bool:
    """Return whether ``error`` is only an uninstalled module outside the package under test.

    That is the one import failure the walk tolerates in a package: an optional extra
    (``plotly``, ``kaleido``) that the gate's environment does not install. Anything else —
    a ``ModuleNotFoundError`` naming the package's own submodule or one of another package
    in the tested folders (#176), or a plain ``ImportError`` such as ``cannot import name`` —
    is a defect in the code under test.

    Args:
        error: The exception ``import_module`` raised.
        module_name: The dotted name being imported.
        roots: The directories the tested folders' modules are importable from.

    Returns:
        True only for a ``ModuleNotFoundError`` whose missing module has a different
        top-level name than ``module_name`` and is not :func:`_is_local`.

    Examples:
        >>> _is_missing_third_party(ModuleNotFoundError("x", name="plotly.express"), "pkg.plots", [])
        True
        >>> _is_missing_third_party(ModuleNotFoundError("x", name="pkg.gone"), "pkg.plots", [])
        False
        >>> _is_missing_third_party(ImportError("cannot import name 'f'", name="pkg.core"), "pkg.plots", [])
        False
        >>> _is_missing_third_party(ModuleNotFoundError("x"), "pkg.plots", [])
        False
    """
    if not isinstance(error, ModuleNotFoundError) or not error.name:
        return False
    return error.name.split(".")[0] != module_name.split(".")[0] and not _is_local(error.name, roots)


def _is_hidden(path: Path, folder: Path) -> bool:
    """Return whether ``path`` lies in a hidden directory somewhere below ``folder``.

    Such directories (``.venv``, ``.tox``) hold tools' files rather than the project's, and
    a name starting with a dot cannot be imported at all (#185).

    Args:
        path: A file below ``folder``.
        folder: The directory being searched. Its own name does not count.

    Returns:
        True when any directory between the two starts with a dot.

    Examples:
        >>> _is_hidden(Path("src/.venv/lib/dep/__init__.py"), Path("src"))
        True
        >>> _is_hidden(Path(".work/src/pkg/__init__.py"), Path(".work/src"))
        False
    """
    return any(part.startswith(".") for part in path.relative_to(folder).parts[:-1])


def _iter_modules_from_path(
    logger: logging.Logger,
    package_path: Path,
    src_path: Path,
    broken: list[tuple[str, str]],
    uninstalled: list[tuple[str, str]],
    roots: list[Path],
) -> Iterator[ModuleType]:
    """Recursively find all Python modules in a directory, in sorted order.

    Args:
        logger: The test logger.
        package_path: The package directory to walk.
        src_path: The directory module names are derived relative to.
        broken: Receives ``(module, error)`` for every import failure that is the code's
            own fault (see :func:`_is_missing_third_party`); the caller fails on it.
        uninstalled: Receives ``(module, error)`` for every module stopped only by an
            uninstalled third-party one; the caller fails on it in strict mode alone.
        roots: Passed to :func:`_is_missing_third_party`.

    Yields:
        Each module that imported.
    """
    for path in sorted(package_path.rglob("*.py")):
        if _is_hidden(path, package_path):
            continue
        if path.name == "__init__.py":
            module_path = path.parent.relative_to(src_path)
        else:
            module_path = path.relative_to(src_path).with_suffix("")

        # Convert path to module name in an OS-independent way
        module_name = ".".join(module_path.parts)

        try:
            yield importlib.import_module(module_name)
        except (Exception, SystemExit) as e:  # a module may raise anything, or exit, on import
            if isinstance(e, ImportError) and _is_missing_third_party(e, module_name, roots):
                warnings.warn(f"Could not import {module_name}: {e}", stacklevel=2)
                logger.warning("Could not import module %s (optional dependency?): %s", module_name, e)
                uninstalled.append((module_name, str(e)))
            else:
                logger.exception("Could not import module %s", module_name)
                broken.append((module_name, f"{type(e).__name__}: {e}"))
            continue


def _find_packages(src_path: Path) -> Iterator[Path]:
    """Find all packages in the source path, including those nested under namespace packages.

    Sorted, like :func:`_iter_loose_modules` already sorts its files: ``rglob`` yields in
    filesystem order, so without this the packages are doctested in an order that varies
    between machines — and one package importing another makes that order observable.
    Hidden directories are left out; see :func:`_is_hidden`.
    """
    for init_file in sorted(src_path.rglob("__init__.py")):
        if _is_hidden(init_file, src_path):
            continue
        package_dir = init_file.parent
        # Only yield top-level packages (those whose parent doesn't have __init__.py or is src_path)
        parent = package_dir.parent
        if parent == src_path or not (parent / "__init__.py").exists():
            yield package_dir


def _import_locations(module: ModuleType) -> list[Path]:
    """Return the resolved directories ``module`` was imported from.

    A package carries ``__path__``; a plain module does not, and ``getattr`` returning
    ``[]`` for it is deliberate. A same-named *module* shadowing a package cannot be the
    folder under test, so an empty list correctly falls through to eviction.

    Args:
        module: An entry from ``sys.modules``.

    Returns:
        Its ``__path__`` entries, resolved, or an empty list when it has none.
    """
    return [Path(entry).resolve() for entry in getattr(module, "__path__", [])]


def _describe(located: list[Path]) -> list[str] | str:
    """Render import locations for the eviction log line.

    Args:
        located: The paths from :func:`_import_locations`.

    Returns:
        The paths as strings, or a stand-in phrase when there are none — a namespace
        package or a C extension can be in ``sys.modules`` with nothing to point at, and
        an empty list in the log reads as a bug rather than as an answer.
    """
    return [str(path) for path in located] or "an unknown location"


def _cached_names(top_level: str) -> list[str]:
    """Return every ``sys.modules`` key belonging to one top-level package.

    Materialised into a list before the caller deletes anything, because deleting from
    ``sys.modules`` while iterating it raises.

    Args:
        top_level: The package name, without dots.

    Returns:
        The package itself and each of its imported submodules.
    """
    return [name for name in list(sys.modules) if name == top_level or name.startswith(f"{top_level}.")]


def _evict_shadowing_package(
    monkeypatch: pytest.MonkeyPatch, logger: logging.Logger, import_root: Path, package_dir: Path
) -> None:
    """Drop a same-named package already imported from somewhere other than this folder.

    Without this the gate can report a pass having measured code that is not in the tree.
    ``importlib.import_module`` resolves a submodule against the *already-imported*
    parent's ``__path__``, and prepending a folder to ``sys.path`` does not change a
    parent that is in ``sys.modules`` already. So where a package under the configured
    folder shares its top-level name with an installed distribution, the installed copy is
    what gets doctested — silently, and reported as a skip when it happens to carry no
    examples.

    That is not hypothetical for pytest-rhiza itself, which is always installed (it is the
    plugin running this check), so for three releases its own new modules were invisible
    here. Any project whose source package name collides with something in its environment
    inherits the same hole.

    Args:
        monkeypatch: The test's monkeypatch fixture, so ``sys.modules`` is restored at
            teardown rather than left mutated for the rest of the session.
        logger: The test logger.
        import_root: The directory prepended to ``sys.path`` for this folder.
        package_dir: The package about to be walked.
    """
    top_level = package_dir.relative_to(import_root).parts[0]
    existing = sys.modules.get(top_level)
    if existing is None:
        return
    located = _import_locations(existing)
    if (import_root / top_level).resolve() in located:
        return  # already the folder under test; nothing is being shadowed
    logger.info(
        "Evicting cached package %s (imported from %s) so %s is what gets measured",
        top_level,
        _describe(located),
        import_root / top_level,
    )
    for cached in _cached_names(top_level):
        monkeypatch.delitem(sys.modules, cached, raising=False)


def _loose_files(folder: Path) -> Iterator[Path]:
    """Yield the Python files under ``folder`` that belong to no package, in sorted order.

    A file belongs to a package when any directory from ``folder`` down to its own holds an
    ``__init__.py``; the package walk reaches those. Hidden directories (``.venv``) are left
    out, since they hold tools' files rather than the project's.

    Args:
        folder: The configured folder.

    Yields:
        Each loose file, at the top level or in a subfolder.

    Examples:
        >>> import tempfile
        >>> root = Path(tempfile.mkdtemp())
        >>> for name in ("top.py", "sub/tool.py", "pkg/__init__.py", "pkg/data/x.py", ".venv/y.py"):
        ...     (root / name).parent.mkdir(parents=True, exist_ok=True)
        ...     (root / name).touch()
        >>> [path.relative_to(root).as_posix() for path in _loose_files(root)]
        ['sub/tool.py', 'top.py']
    """
    for path in sorted(folder.rglob("*.py")):
        inner = path.relative_to(folder).parts[:-1]
        directories = [folder, *(folder.joinpath(*inner[: depth + 1]) for depth in range(len(inner)))]
        if _is_hidden(path, folder):
            continue
        if not any((directory / "__init__.py").exists() for directory in directories):
            yield path


def _already_loaded(name: str, path: Path) -> ModuleType | None:
    """Return the module ``name`` when it was already imported from ``path``.

    One loose file importing another loads it before the walk gets there. Loading it a
    second time would need a second name, under which its relative imports do not resolve.

    Args:
        name: The dotted name the file is importable as.
        path: The file about to be loaded.

    Returns:
        The loaded module, or None when there is none or it came from somewhere else.
    """
    module = sys.modules.get(name)
    origin = getattr(module, "__file__", None)
    return module if origin and Path(origin).resolve() == path.resolve() else None


def _loose_module_name(stem: str) -> str:
    """Return the ``sys.modules`` key to register a loose script under.

    The script's own stem, dotted below a subfolder (``release.notes``), unless a module of
    that name is already loaded: a ``utils/json.py`` registered as ``json`` would hand every
    later ``import json`` the script instead of the standard library for the rest of the
    session. A taken name gets a private prefix instead.

    Args:
        stem: The script's path below the folder, dotted and without ``.py``.

    Returns:
        A name not currently in ``sys.modules``.

    Examples:
        >>> _loose_module_name("surely_no_module_is_called_this")
        'surely_no_module_is_called_this'
        >>> _loose_module_name("sys")
        '_rhiza_loose_sys'
    """
    return stem if stem not in sys.modules else f"_rhiza_loose_{stem}"


def _iter_loose_modules(
    logger: logging.Logger,
    monkeypatch: pytest.MonkeyPatch,
    folder: Path,
    broken: list[tuple[str, str]],
    uninstalled: list[tuple[str, str]],
    roots: list[Path],
) -> Iterator[ModuleType]:
    """Import the ``*.py`` files under ``folder`` that are not part of a package.

    A folder of standalone scripts (``utils/``, ``scripts/``, ``tools/``) has no
    ``__init__.py``, so :func:`_find_packages` never reaches it even though its docstrings
    may carry examples. Nor does it reach a file in a subfolder without one, whether that
    is a namespace package or just a directory of scripts (#174). Each file is loaded from
    its path rather than by module name, so two folders may hold same-named scripts.

    A subfolder is also *appended* to ``sys.path``: a script run from there finds its
    neighbours, and appended rather than prepended it cannot shadow anything installed.

    Each script is registered in ``sys.modules`` before it executes, as a normal import
    would be. ``dataclasses`` looks the defining module up there while it builds a class
    whose annotations are strings, so an unregistered script defining one raised on import
    and was skipped unmeasured (rhiza#1879). ``monkeypatch`` removes the entries at teardown.

    Args:
        logger: The test logger.
        monkeypatch: The test's monkeypatch fixture, so each ``sys.modules`` entry is undone.
        folder: The directory to scan. A package below it is the other discovery path's
            job.
        broken: Receives ``(path, error)`` for every script whose import failed through its
            own fault; the caller fails on it.
        uninstalled: Receives ``(path, error)`` for every script stopped only by an
            uninstalled third-party module.
        roots: Passed to :func:`_is_missing_third_party`.

    Yields:
        Each imported module. A script stopped only by an uninstalled third-party module
        is warned about and set aside, as a package module would be. Anything else it raises
        on import — ``SystemExit`` from an unguarded ``main()`` included — is recorded in
        ``broken``: its examples went unrun, and a green gate must not hide that (#129).
        ``KeyboardInterrupt`` is left to propagate.
    """
    if (folder / "__init__.py").exists():
        return  # a package; _find_packages handles it

    for path in _loose_files(folder):
        dotted = ".".join(path.relative_to(folder).with_suffix("").parts)
        loaded = _already_loaded(dotted, path)
        if loaded is not None:
            yield loaded
            continue
        if str(path.parent) not in sys.path:
            monkeypatch.setattr(sys, "path", [*sys.path, str(path.parent)])
        name = _loose_module_name(dotted)
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:  # pragma: no cover - defensive
            continue
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        try:
            spec.loader.exec_module(module)
        except (Exception, SystemExit) as e:  # a script may raise anything, or exit, on import
            monkeypatch.delitem(sys.modules, name, raising=False)
            label = path.relative_to(folder.parent).as_posix()
            if isinstance(e, ImportError) and _is_missing_third_party(e, name, roots):
                warnings.warn(f"Could not import {path}: {e}", stacklevel=2)
                logger.warning("Could not import loose module %s (optional dependency?): %s", path, e)
                uninstalled.append((label, str(e)))
            else:
                logger.exception("Could not import loose module %s", path)
                broken.append((label, f"{type(e).__name__}: {e}"))
            continue
        yield module


def _iter_package_modules(
    logger: logging.Logger,
    monkeypatch: pytest.MonkeyPatch,
    src_path: Path,
    import_root: Path,
    broken: list[tuple[str, str]],
    uninstalled: list[tuple[str, str]],
    roots: list[Path],
) -> Iterator[ModuleType]:
    """Yield the modules of every package under one configured folder.

    Args:
        logger: The test logger.
        monkeypatch: The test's monkeypatch fixture, for :func:`_evict_shadowing_package`.
        src_path: The configured folder being walked.
        import_root: The directory prepended to ``sys.path`` for that folder.
        broken: Passed through to :func:`_iter_modules_from_path`.
        uninstalled: Passed through likewise.
        roots: Passed through likewise.

    Yields:
        Each imported module. A module that cannot be imported is set aside by
        :func:`_iter_modules_from_path`, one module at a time — recorded in ``broken`` when
        the failure is the code's own, warned about when it is a missing optional extra.
    """
    # No `is_dir() and (package_dir / "__init__.py").exists()` guard: the inline version
    # had one, and inverting it to a `continue` made visible that it can never fire.
    # `_find_packages` globs `__init__.py` and yields each match's parent, so both halves
    # are true by construction — the guard was an uncoverable branch asserting the
    # postcondition of the generator two lines above it.
    #
    # And no `except ImportError` around the `list()` either, for the same reason (#45).
    # `_iter_modules_from_path` catches any exception around its own `import_module` call and
    # continues, so no ImportError can escape the generator for a handler here to see —
    # the walk raising one would mean that handler had stopped working. It was 4 of the 6
    # uncovered lines in the package and could not be tested, because there is no repo
    # state that reaches it. Per-module is also the better granularity: one unimportable
    # module no longer costs the measurement of its siblings — and when that module's
    # failure is its own fault, the gate still fails on it through ``broken``.
    for package_dir in _find_packages(src_path):
        package_name = package_dir.name
        logger.info("Discovered package: %s", package_name)
        _evict_shadowing_package(monkeypatch, logger, import_root, package_dir)
        modules = list(_iter_modules_from_path(logger, package_dir, import_root, broken, uninstalled, roots))
        logger.debug("%d module(s) found in package %s", len(modules), package_name)
        yield from modules


def _import_root(folder: Path) -> Path:
    """Return the directory a configured folder's modules are importable from.

    A configured folder may *be* a package rather than contain them: a flat-layout project
    names its package directly, so ``SOURCE_FOLDER=mypackage``. Its modules are then
    importable relative to the folder's parent, and resolving them against the folder itself
    derives an empty module name for ``__init__.py`` — which is a ValueError from importlib
    rather than the ImportError the walk expects, so the whole gate crashed instead of
    reporting anything.

    Args:
        folder: A configured folder that exists.

    Returns:
        The folder's parent when it is itself a package, else the folder.
    """
    return folder.parent if (folder / "__init__.py").exists() else folder


def _iter_doctest_modules(
    logger: logging.Logger,
    monkeypatch: pytest.MonkeyPatch,
    folders: list[Path],
    broken: list[tuple[str, str]],
    uninstalled: list[tuple[str, str]],
) -> Iterator[ModuleType]:
    """Yield every module to doctest, across folders, packages and loose scripts.

    The three-deep walk that used to sit inline in :func:`test_doctests`. Pulling it out
    is what lets that test read as "measure each module, then report", because the
    discovery rules — which folder is its own package, which packages a folder holds,
    which scripts no package walk reaches — are all answered here.

    Args:
        logger: The test logger.
        monkeypatch: The test's monkeypatch fixture, so both the ``sys.path`` prepend and
            any ``sys.modules`` eviction are undone at teardown.
        folders: The configured folders that exist, from :func:`doctest_folders`.
        broken: Receives every module or loose script whose import failed through its own
            fault.
        uninstalled: Receives every one stopped only by an uninstalled third-party module.

    Yields:
        Every importable module found, packages first and then loose scripts, in folder
        order.
    """
    roots = [_import_root(folder) for folder in folders]
    for src_path, import_root in zip(folders, roots, strict=True):
        # Add the folder to sys.path with automatic cleanup
        monkeypatch.syspath_prepend(str(import_root))
        logger.debug("Prepended to sys.path: %s", import_root)

        yield from _iter_package_modules(logger, monkeypatch, src_path, import_root, broken, uninstalled, roots)

        # And the loose scripts, which no package walk reaches
        yield from _iter_loose_modules(logger, monkeypatch, src_path, broken, uninstalled, roots)


class _Tally:
    """Running doctest totals across every module measured.

    Replaces three locals and a ``nonlocal`` closure. The closure worked, but it meant
    the accumulation could only be read inside :func:`test_doctests` — and the failure
    message had to be assembled there too, which is most of why that function ranked
    C (19).

    Attributes:
        attempted: Examples run across all modules.
        failed: Examples that failed across all modules.
        failures: One ``(module name, failed, attempted)`` triple per failing module.
        broken: One ``(module, error)`` pair per package module that could not be
            imported through its own fault, filled in by the walk. Its doctests never ran,
            so it fails the gate just as a wrong example does.
        uninstalled: One ``(module, error)`` pair per module stopped only by an
            uninstalled third-party one. Its doctests never ran either, which strict mode
            fails and lenient mode only warns about.
    """

    def __init__(self) -> None:
        """Start empty."""
        self.attempted = 0
        self.failed = 0
        self.failures: list[tuple[str, int, int]] = []
        self.broken: list[tuple[str, str]] = []
        self.uninstalled: list[tuple[str, str]] = []

    def record(self, name: str, attempted: int, failed: int) -> None:
        """Fold one module's result into the totals.

        Args:
            name: The module's dotted name, as it should appear in the summary.
            attempted: Examples run in that module.
            failed: Examples that failed in that module.
        """
        self.attempted += attempted
        self.failed += failed
        if failed:
            self.failures.append((name, failed, attempted))

    @property
    def message(self) -> str:
        """Return the assertion message naming every failing module.

        Returns:
            The summary, in the inline version's shape — ``tests/`` asserts on the
            ``"Doctest summary"`` prefix, and a reader who has seen a red run before
            should not have to learn a new shape. Unimportable modules are named on that
            **first line**, not only in the section below it: ``--tb=line`` and the ``-ra``
            short summary show the first line alone on pytest 8, so a name kept to the
            later lines would be invisible exactly where a terse report is all there is.
        """
        headline = f"Doctest summary: {self.attempted} tests across {len(self.failures)} module(s)"
        if self.broken:
            names = ", ".join(name for name, _ in self.broken)
            headline += f"; {len(self.broken)} unimportable module(s): {names}"
        formatted = "\n".join(f"  {name}: {failed}/{attempted} failed" for name, failed, attempted in self.failures)
        message = f"{headline}\nFailures: {self.failed}\nFailed modules:\n{formatted}"
        if self.broken:
            unimportable = "\n".join(f"  {name}: {error}" for name, error in self.broken)
            message += f"\nUnimportable modules (their doctests did not run):\n{unimportable}"
        return message


def _measure(logger: logging.Logger, capsys: pytest.CaptureFixture[str], module: ModuleType) -> doctest.TestResults:
    """Run one module's doctests.

    Args:
        logger: The test logger.
        capsys: The capture fixture, disabled around the run so doctest's own comparison
            of stdout is not competing with pytest's.
        module: The imported module to measure.

    Returns:
        doctest's attempted/failed counts for that module.
    """
    logger.debug("Running doctests for module: %s", module.__name__)
    with capsys.disabled():
        return doctest.testmod(
            module,
            verbose=False,
            optionflags=(doctest.ELLIPSIS | doctest.NORMALIZE_WHITESPACE),
        )


def _measure_all(
    logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    folders: list[Path],
) -> _Tally:
    """Doctest every module the folders yield and return the totals.

    Args:
        logger: The test logger.
        capsys: The capture fixture, passed through to :func:`_measure`.
        monkeypatch: The test's monkeypatch fixture, passed through to the walk.
        folders: The configured folders that exist.

    Returns:
        The tally, whose ``failures`` is what the gate asserts on.
    """
    tally = _Tally()
    for module in _iter_doctest_modules(logger, monkeypatch, folders, tally.broken, tally.uninstalled):
        results = _measure(logger, capsys, module)
        tally.record(module.__name__, results.attempted, results.failed)
        if results.failed:
            logger.warning(
                "Doctests failed for %s: %d/%d failed",
                module.__name__,
                results.failed,
                results.attempted,
            )
        else:
            logger.debug("Doctests passed for %s (%d test(s))", module.__name__, results.attempted)
    return tally


def _report_unmeasured(missing: list[str], uninstalled: list[tuple[str, str]], *, strict: bool) -> None:
    """Report what was left out of a run that measured something else.

    Two gaps: configured folders that do not exist beside ones that do (#158), and modules
    stopped by an uninstalled third-party import (#159). Strict mode names both at once.
    Lenient mode warns; the import warnings were already given during the walk.

    Strict mode is asked here, rather than left to the plugin's report hook, because
    everything else *was* measured: skipping in lenient mode would turn a consumer's pass
    into a skip on upgrade, which a no-skip guard rejects.

    Args:
        missing: The names from :func:`missing_folders`.
        uninstalled: The ``(module, error)`` pairs from the tally.
        strict: Whether strict mode is on.
    """
    reasons = []
    if missing:
        reasons.append(f"Doctest folder(s) not found: {', '.join(missing)}")
        if not strict:
            warnings.warn(reasons[0], stacklevel=2)
    if uninstalled:
        named = ", ".join(f"{name} ({error})" for name, error in uninstalled)
        reasons.append(f"Doctests not run, third-party import missing: {named}")
    if strict and reasons:
        unmeasured("; ".join(reasons))


def test_doctests(
    logger: logging.Logger,
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    pytestconfig: pytest.Config,
) -> None:
    """Run doctests for every module in the configured folders."""
    values = read_rhiza_env(root / RHIZA_ENV_PATH)
    folders = doctest_folders(root, values)

    logger.info("Starting doctest discovery in: %s", [str(f) for f in folders] or "(nothing configured)")
    if not folders:
        configured = configured_label(values)
        logger.info("No doctest folder exists (looked for: %s) — skipping doctests", configured)
        unmeasured(f"No doctest folder found (looked for: {configured})")

    tally = _measure_all(logger, capsys, monkeypatch, folders)

    if tally.failures or tally.broken:
        logger.error("%s", tally.message)
        pytest.fail(tally.message)

    logger.info("Doctest summary: %d tests, 0 failures", tally.attempted)

    # After the failures, so a wrong example is never hidden behind something unmeasured.
    strict = strict_requested(bool(pytestconfig.getoption("rhiza_strict")), os.environ)
    _report_unmeasured(missing_folders(root, values), tally.uninstalled, strict=strict)

    if tally.attempted == 0:
        logger.info("No doctests were found in any module — skipping")
        unmeasured("No doctests were found in any module")
