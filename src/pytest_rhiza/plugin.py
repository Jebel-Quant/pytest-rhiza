"""The ``pytest11`` entry point: shared fixtures for the rhiza checks.

This is ``.rhiza/tests/conftest.py`` from the template, with one necessary change. The
synced file resolved the repository root by counting directories up from ``__file__``,
which worked because it *was* in the repository. Installed into site-packages it no
longer is, so the root is taken from pytest instead — see :func:`root`.

Everything here is language-neutral (paths and git), which is why the template made
``core`` rather than a language layer own it. That property is what lets one
distribution serve Python, Rust and Go projects alike.

Security Notes:
- S101 (assert usage): Asserts are appropriate in test code for validating conditions
"""

from __future__ import annotations

import logging
import os
import pathlib
from collections.abc import Generator

import pytest

from pytest_rhiza._process import git
from pytest_rhiza._skips import is_unmeasured, strict_requested, unmeasured
from pytest_rhiza._versions import as_version


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register ``--rhiza-root`` and ``--rhiza-strict``.

    ``--rhiza-root`` is the manual override for root detection, needed for two cases: a
    repository whose layout defeats the inference in :func:`root`, and this package's own
    test suite, which points the checks at throwaway repositories under ``tmp_path``.

    ``--rhiza-strict`` fails a check that skipped as *unmeasured* — see
    :mod:`pytest_rhiza._skips` for which skips those are (#133).

    Args:
        parser: The pytest option parser.
    """
    group = parser.getgroup("rhiza", "rhiza repository checks")
    group.addoption(
        "--rhiza-root",
        action="store",
        default=None,
        metavar="DIR",
        help="Repository to check, overriding automatic detection (default: the rootdir).",
    )
    group.addoption(
        "--rhiza-strict",
        action="store_true",
        default=False,
        help=(
            "Fail a check that skipped because it could not measure anything (no tags, "
            "shallow clone, no doctests, ...). Also enabled by RHIZA_STRICT=1."
        ),
    )


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Turn an *unmeasured* skip into a failure when strict mode is on (#133).

    Done on the report rather than at the raise, because the raise sites — fixtures and
    helpers such as :func:`latest_tag` — have no ``config`` to ask. Which skips count is
    :func:`pytest_rhiza._skips.is_unmeasured`'s answer. A skip in a
    fixture surfaces in the *setup* report, so it reads as an error rather than a failure;
    either way the run exits non-zero.

    The failure is rendered from a real ``pytest.fail`` — see :func:`_strict_failure` for
    why a plain string is not enough.

    Args:
        item: The test item being reported.
        call: The phase's call info, whose ``excinfo`` holds the skip.

    Returns:
        The report, rewritten as failed when an unmeasured skip met strict mode.
    """
    report: pytest.TestReport = yield
    excinfo = call.excinfo
    if (
        report.skipped
        and excinfo is not None
        and is_unmeasured(excinfo.value)
        and strict_requested(bool(item.config.getoption("rhiza_strict")), os.environ)
    ):
        report.outcome = "failed"
        report.longrepr = item.repr_failure(_strict_failure(str(excinfo.value)))
    return report


def _strict_failure(reason: str) -> pytest.ExceptionInfo[BaseException]:
    """Return a real ``pytest.fail`` for ``reason``, ready for ``Item.repr_failure``.

    Raised and caught rather than built, because a representation needs a traceback to
    take its crash location from — and the crash location is what ``--tb=line`` and the
    ``-ra`` summary print. A plain-string ``longrepr`` has none, and pytest 8.x falls back
    to its first 50 characters, which cut the reason off mid-word on the ``lowest-deps``
    gate. ``pytrace=False`` keeps the rendering to the message alone.

    Args:
        reason: The unmeasured skip's own reason.

    Returns:
        The failure's exception info.
    """
    try:
        pytest.fail(f"--rhiza-strict: {reason}", pytrace=False)
    except pytest.fail.Exception:
        return pytest.ExceptionInfo.from_current()


def _resolve_root(
    override: str | None,
    inipath: pathlib.Path | None,
    invocation_dir: pathlib.Path,
) -> pathlib.Path:
    """Pick the repository root from the three things that can name it.

    Split out of the :func:`root` fixture so the resolution order is documented by
    something that runs. A fixture needs a live pytest session to exercise, which is why
    this ladder went undocumented-by-example for so long.

    Args:
        override: The ``--rhiza-root`` value, or None.
        inipath: Path to the config file pytest found, or None when there is none.
        invocation_dir: The directory pytest was invoked from.

    Returns:
        The repository root.

    Examples:
        These read results back through ``.as_posix()`` and ``.name`` rather than
        repr'ing the ``Path``. ``repr`` would print ``PosixPath`` here and
        ``WindowsPath`` on the Windows leg of the matrix, so a doctest asserting it
        would measure the platform instead of the ladder.

        ``--rhiza-root`` wins outright, over both of the other two:

        >>> _resolve_root("/repo", pathlib.Path("/ini/pytest.ini"), pathlib.Path("/cwd")).name
        'repo'

        With no override, the directory holding the config file:

        >>> _resolve_root(None, pathlib.Path("/repo/pytest.ini"), pathlib.Path("/cwd")).as_posix()
        '/repo'

        With neither, the invocation directory — *not* ``rootpath``, which under
        ``--pyargs`` can point into site-packages:

        >>> _resolve_root(None, None, pathlib.Path("/repo")).as_posix()
        '/repo'

        An empty ``--rhiza-root`` is treated as absent rather than as the current
        directory, so a shell expanding an unset variable falls through to the ladder
        instead of silently checking the wrong tree:

        >>> _resolve_root("", pathlib.Path("/repo/pytest.ini"), pathlib.Path("/cwd")).as_posix()
        '/repo'
    """
    if override:
        return pathlib.Path(override).absolute()
    if inipath is not None:
        return inipath.parent
    return pathlib.Path(invocation_dir)


@pytest.fixture(scope="session")
def root(pytestconfig: pytest.Config) -> pathlib.Path:
    """Return the repository under test as a :class:`pathlib.Path`.

    Resolution order, and the reason it is not simply ``config.rootpath``:

    1. ``--rhiza-root``, when given.
    2. The directory holding the config file (``pytest.ini``, ``pyproject.toml``, …).
    3. The directory pytest was invoked from.

    Step 3 is the one that matters. With no config file present, pytest computes its
    rootdir from the *arguments*, and ``--pyargs pytest_rhiza.checks...`` resolves to
    paths inside site-packages — so ``rootpath`` can point at the installed package
    rather than at the project. The invocation directory cannot: ``make rhiza-test``
    runs at the repository root.

    The ladder itself lives in :func:`_resolve_root`, where it is doctested.

    Args:
        pytestconfig: The session's pytest config.

    Returns:
        The repository root.
    """
    return _resolve_root(
        pytestconfig.getoption("rhiza_root"),
        pytestconfig.inipath,
        pathlib.Path(pytestconfig.invocation_params.dir),
    )


@pytest.fixture(scope="session")
def logger() -> logging.Logger:
    """Provide a session-scoped logger for the checks.

    Returns:
        logging.Logger: Logger configured for the test session.
    """
    return logging.getLogger("pytest_rhiza")


@pytest.fixture(scope="session")
def latest_tag(root: pathlib.Path) -> str:
    """Return the newest ``vX.Y.Z`` git tag, skipping when the repo has none.

    Shared rather than per-module because each language layer asserts the same thing
    against a different file — ``[project].version``, ``[package].version``, or Go's
    ``Version`` constant — and because every layer's release config derives its current
    version from this tag.

    Ordered by :mod:`packaging`, not by git (#157). ``--sort=-version:refname`` puts
    ``v1.0.0-rc1`` above ``v1.0.0``, which made a completed release look like a stalled
    one, and the ``v*`` pattern also matches tags that are not versions at all. Those are
    ignored while any valid version tag exists. When none does, git's first answer is
    returned as it is, so a malformed release tag still fails the version checks instead
    of being skipped.

    A git that fails has not said there are no tags, so its own error is the reason given (#187).

    Args:
        root: Repository root, from the :func:`root` fixture.

    Returns:
        str: The highest version tag, e.g. ``v1.3.1``.
    """
    result = git(root, "tag", "--list", "v*", "--sort=-version:refname")
    if result.returncode != 0:
        detail = result.stderr.strip() or f"exit status {result.returncode}"
        unmeasured(f"git could not list the tags in {root}: {detail}")
    tags = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if not tags:
        unmeasured("No version tags found in repository")
    versions = [(version, tag) for tag in tags if (version := as_version(tag.removeprefix("v"))) is not None]
    if not versions:
        return tags[0]
    return max(versions, key=lambda pair: pair[0])[1]
