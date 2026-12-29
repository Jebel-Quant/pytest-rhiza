"""Tests for module docstrings using doctest.

Ported from ``jebel-quant/rhiza`` at 89f9298, where bundle ``python-core`` synced it
to ``.rhiza/tests/test_docstrings.py``. It now arrives installed, and is collected by name:
``pytest --pyargs pytest_rhiza.checks.test_docstrings``.

Automatically discovers all packages and runs doctests for each.

**Scope lives next door.** Which folders are searched — ``RHIZA_DOCTEST_FOLDERS``, then
``SOURCE_FOLDER`` from a legacy ``.rhiza/.env``, then ``src`` — is resolved by
:mod:`pytest_rhiza._source_folder`, which also holds the reasons that ladder has three
rungs. It moved out in #60: it is a migration concern with an end date, while running
``doctest`` over what it returns is what this module *is*.

**So does the walk.** Finding the modules, importing them and sorting the import failures by
whose fault they are is :mod:`pytest_rhiza._discovery`. What remains here is running their
examples and reporting: the measurement, the tally and the verdict (#186).
"""

from __future__ import annotations

import doctest
import logging
import os
import warnings
from pathlib import Path
from types import ModuleType

import pytest

from pytest_rhiza._discovery import iter_doctest_modules
from pytest_rhiza._skips import strict_requested, unmeasured
from pytest_rhiza._source_folder import (
    DOCTEST_EXCLUDE_ENV,
    RHIZA_ENV_PATH,
    configured_label,
    doctest_folders,
    excluded_files,
    missing_folders,
    read_rhiza_env,
)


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


def _examples_run(results: doctest.TestResults) -> int:
    """Return how many examples were run, without the ones marked ``+SKIP``.

    Python 3.13 started to include those in ``attempted``, and to give their number as
    ``skipped``. Counting them let a module with nothing but skipped examples pass as
    measured there, and only there (#211).

    Args:
        results: What :func:`doctest.testmod` returned.

    Returns:
        The number of examples that were executed.
    """
    skipped: int = getattr(results, "skipped", 0)
    return results.attempted - skipped


def _measure_all(
    logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    folders: list[Path],
    excluded: frozenset[Path],
) -> _Tally:
    """Doctest every module the folders yield and return the totals.

    Args:
        logger: The test logger.
        capsys: The capture fixture, passed through to :func:`_measure`.
        monkeypatch: The test's monkeypatch fixture, passed through to the walk.
        folders: The configured folders that exist.
        excluded: The files to leave out.

    Returns:
        The tally, whose ``failures`` is what the gate asserts on.
    """
    tally = _Tally()
    for module in iter_doctest_modules(logger, monkeypatch, folders, tally.broken, tally.uninstalled, excluded):
        results = _measure(logger, capsys, module)
        attempted = _examples_run(results)
        tally.record(module.__name__, attempted, results.failed)
        if results.failed:
            logger.warning(
                "Doctests failed for %s: %d/%d failed",
                module.__name__,
                results.failed,
                attempted,
            )
        else:
            logger.debug("Doctests passed for %s (%d test(s))", module.__name__, attempted)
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


def _report_excluded(root: Path, excluded: frozenset[Path], unmatched: list[str]) -> None:
    """Say what ``RHIZA_DOCTEST_EXCLUDE`` left out, and which of its entries did nothing.

    Warnings, in strict mode too: the project asked for this, so it is no failure, but a
    pass must not look as if everything had been tested.

    Args:
        root: The repository root.
        excluded: The files left out.
        unmatched: The entries matching no file in the tested folders.
    """
    if excluded:
        names = ", ".join(sorted(path.relative_to(root).as_posix() for path in excluded))
        warnings.warn(f"Left out of the doctests by {DOCTEST_EXCLUDE_ENV}: {names}", stacklevel=2)
    if unmatched:
        entries = ", ".join(unmatched)
        warnings.warn(f"{DOCTEST_EXCLUDE_ENV} names no Python file in the tested folders: {entries}", stacklevel=2)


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

    excluded, unmatched = excluded_files(root, folders)
    _report_excluded(root, excluded, unmatched)
    tally = _measure_all(logger, capsys, monkeypatch, folders, excluded)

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
