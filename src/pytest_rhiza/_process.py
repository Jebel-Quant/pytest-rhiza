"""The git executable, and child processes that cannot hang.

**Why every child has a time limit of its own (#44).** ``pytest-timeout`` cannot do this job. It takes
its limit from the *consumer's* settings, and a project that set none has none: a hung job then burns
the runner's whole budget and reports nothing.

The limit can be changed with ``RHIZA_INSPECT_TIMEOUT``, for a very large repository. The name is from
when the README's examples were run here, with a second limit.
"""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404
from pathlib import Path

import pytest


def git_binary() -> str:
    """Resolve the git executable through PATH, falling back to ``/usr/bin/git``."""
    return shutil.which("git") or "/usr/bin/git"


# Resolved once, through PATH rather than at a fixed location: the Windows leg of the
# matrix has git somewhere else entirely, and `shutil.which` is what makes the same code
# work there. The fallback is for the case where PATH has been emptied deliberately —
# some of this package's own tests do exactly that — and is expected to fail loudly rather
# than silently resolve something else.
GIT = git_binary()

# What tells git which repository to use, ahead of the directory it runs in. Git sets these
# for some hooks, and a check started there judged that repository instead of the one named
# by `--rhiza-root` (#222). `GIT_CONFIG_*` is not among them: CI passes `safe.directory` so.
GIT_LOCATION_ENV = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_DIR",
        "GIT_INDEX_FILE",
        "GIT_NAMESPACE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_PREFIX",
        "GIT_WORK_TREE",
    }
)

# Git answers such questions in well under a second.
INSPECT_TIMEOUT = 30
INSPECT_TIMEOUT_ENV = "RHIZA_INSPECT_TIMEOUT"


def budget(name: str, default: int) -> int:
    """Return the timeout named by an environment variable, or ``default``.

    A value that is not a positive integer falls back to the default rather than raising.
    The reason is what this number *is*: a safety net over a child process. A typo in an
    environment variable must not be able to remove the net, and must not be able to break
    every check in the repository either — both of which a propagating ``ValueError`` here
    would do, at the cost of a setting nobody needs to get right for the gate to work.

    Args:
        name: The environment variable to read.
        default: Seconds to use when it is unset or unusable.

    Returns:
        The budget in seconds.

    Examples:
        Unset means the default:

        >>> import os
        >>> budget("RHIZA_BUDGET_EXAMPLE", 30)
        30

        A positive integer wins:

        >>> os.environ["RHIZA_BUDGET_EXAMPLE"] = "5"
        >>> budget("RHIZA_BUDGET_EXAMPLE", 30)
        5

        Anything else falls back, rather than raising or disabling the bound — a typo and
        a deliberate zero are both refused:

        >>> os.environ["RHIZA_BUDGET_EXAMPLE"] = "soon"
        >>> budget("RHIZA_BUDGET_EXAMPLE", 30)
        30
        >>> os.environ["RHIZA_BUDGET_EXAMPLE"] = "0"
        >>> budget("RHIZA_BUDGET_EXAMPLE", 30)
        30
        >>> del os.environ["RHIZA_BUDGET_EXAMPLE"]
    """
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        seconds = int(raw)
    except ValueError:
        return default
    return seconds if seconds > 0 else default


def inspect_timeout() -> int:
    """Return the budget for a child that only inspects something.

    Returns:
        Seconds, from :data:`INSPECT_TIMEOUT_ENV` or :data:`INSPECT_TIMEOUT`.
    """
    return budget(INSPECT_TIMEOUT_ENV, INSPECT_TIMEOUT)


def run(
    argv: list[str],
    *,
    cwd: Path | None = None,
    timeout: int | None = None,
    on_timeout: str = "the child process did not terminate",
    without: frozenset[str] = frozenset(),
) -> subprocess.CompletedProcess[str]:
    """Run one child process to completion, failing the test if it outlives its budget.

    **The pipes are UTF-8, whatever the platform's locale says (#160).** ``text=True`` alone
    uses the locale encoding, which on Windows before Python 3.15 is a legacy code page. Bytes
    that are not UTF-8 are replaced rather than raised on.

    Args:
        argv: The argument list. Always a list, never a string — there is no shell here.
        cwd: Directory to run in, or None for the current one.
        timeout: Seconds to wait before killing it, or None for :func:`inspect_timeout`.
        on_timeout: What to tell the reader when it is killed. Callers supply this because
            only they know what a hang means.
        without: Environment variables to keep from the child.

    Returns:
        The completed process, with stdout and stderr captured as text.

    Raises:
        Failed: via :func:`pytest.fail`, when the child exceeds its budget. Reported as a
            failure rather than a skip: a process that had to be killed is a finding about
            the repository under test, and a skip here would read as a pass — the failure
            mode this package already fights elsewhere (#34).
    """
    budget = inspect_timeout() if timeout is None else timeout
    inherited = {name: value for name, value in os.environ.items() if name not in without}
    try:
        return subprocess.run(  # noqa: S603, TID251 - fixed argument list, and the time limit is here  # nosec B603
            argv,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=inherited,
            cwd=cwd,
            timeout=budget,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"Killed after {budget}s: {on_timeout}")


def git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run one read-only git query inside ``root``, whatever :data:`GIT_LOCATION_ENV` says.

    The return code is deliberately not checked. Every caller here distinguishes "git said
    no" from "git failed" itself, and several treat a non-zero exit as a skip rather than
    an error.

    Args:
        root: Repository to run in.
        args: Arguments after the git executable.

    Returns:
        The completed process, with stdout and stderr captured as text.
    """
    return run(
        [GIT, *args],
        cwd=root,
        on_timeout=(
            f"`git {args[0] if args else ''}` never answered in {root}. The repository may be "
            f"mid-operation (an index lock, an interrupted rebase) or very large; `git status` "
            f"there is the first thing to check."
        ),
        without=GIT_LOCATION_ENV,
    )
