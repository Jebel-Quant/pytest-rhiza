"""Tests for ``_process``, through which every check starts its children, with a time limit (#44)."""

from __future__ import annotations

import os
import subprocess  # nosec B404
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from pytest_rhiza import _process
from pytest_rhiza._process import (
    EXECUTE_TIMEOUT,
    EXECUTE_TIMEOUT_ENV,
    GIT,
    INSPECT_TIMEOUT,
    INSPECT_TIMEOUT_ENV,
    execute_timeout,
    git,
    inspect_timeout,
    run,
)

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

# Long enough that no machine finishes it inside the one-second budget below, short enough
# that a leaked child cannot outlive the suite.
_SLEEP = "import time; time.sleep(30)"


def test_each_budget_can_be_changed_but_not_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A typo falls back to the default. Running code gets longer than asking git."""
    assert EXECUTE_TIMEOUT > INSPECT_TIMEOUT
    monkeypatch.setenv(INSPECT_TIMEOUT_ENV, "7")
    monkeypatch.setenv(EXECUTE_TIMEOUT_ENV, "11")
    assert (inspect_timeout(), execute_timeout()) == (7, 11)

    for value in ("soon", "", "1.5", "0", "-5"):
        monkeypatch.setenv(INSPECT_TIMEOUT_ENV, value)
        monkeypatch.setenv(EXECUTE_TIMEOUT_ENV, value)
        assert (inspect_timeout(), execute_timeout()) == (INSPECT_TIMEOUT, EXECUTE_TIMEOUT), value


class TestRun:
    """Running one child to completion, and killing one that will not finish."""

    def test_the_pipes_are_utf8_in_both_directions(self) -> None:
        """Not the locale's encoding (#160). The exit status is returned, not raised."""
        code = "import sys; print(ascii(sys.stdin.read()), '\\u2192'); sys.exit(3)"

        result = run([sys.executable, "-c", code], stdin="\u2192")

        assert (result.returncode, result.stdout.strip()) == (3, "'\\u2192' \u2192")

    def test_output_that_is_not_utf8_is_replaced_rather_than_raised_on(self) -> None:
        """A child other than Python may write anything."""
        result = run([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'caf\\xe9')"])

        assert result.stdout == "caf\ufffd"

    @pytest.mark.parametrize(("given", "variable"), [(1, "30"), (None, "1")], ids=["argument", "variable"])
    def test_a_child_that_outlives_its_budget_is_killed_and_reported(
        self, monkeypatch: pytest.MonkeyPatch, given: int | None, variable: str
    ) -> None:
        """A hang becomes a failure (#44), also where the caller names no budget."""
        monkeypatch.setenv(INSPECT_TIMEOUT_ENV, variable)

        with pytest.raises(pytest.fail.Exception, match=r"(?s)Killed after 1s.*the probe never came back"):
            run([sys.executable, "-c", _SLEEP], timeout=given, on_timeout="the probe never came back")


class TestGit:
    """The shared git entry point."""

    def test_a_query_answers_from_the_given_root(self, subject: Callable[..., Subject]) -> None:
        """And a failing one is returned, not raised."""
        repo = subject({"README.md": "# Demo\n"}, tag="v1.2.3")

        assert git(repo.path, "tag", "--list", "v*").stdout.strip() == "v1.2.3"
        assert git(repo.path, "rev-parse", "v9.9.9^{commit}").returncode != 0

    def test_a_check_judges_the_named_repository_inside_a_git_hook(self, subject: Callable[..., Subject]) -> None:
        """Git sets ``GIT_DIR`` for some hooks, and prefers it over the directory (#222)."""
        elsewhere = subject({"README.md": "# Tagged\n"}, tag="v1.2.3")
        repo = subject({"README.md": "# Untagged\n"})

        result = repo.run("test_release_tags", env={"GIT_DIR": str(elsewhere.path / ".git")})

        assert "No version tags found" in result.stdout, result.stdout

    def test_this_suite_leaves_the_callers_repository_alone(self, subject: Callable[..., Subject]) -> None:
        """Run from a hook, the subjects' commits and tags used to land in that repository (#222)."""
        caller = subject({"README.md": "# Caller\n"})
        before = caller.git("for-each-ref").stdout

        result = subprocess.run(  # nosec B603
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "tests/package/test_release_state.py::TestReachability",
            ],
            cwd=Path(__file__).parents[2],
            env={**os.environ, "GIT_DIR": str(caller.path / ".git")},
            capture_output=True,
            text=True,
        )

        assert result.returncode == 0, result.stdout + result.stderr
        assert caller.git("for-each-ref").stdout == before

    def test_this_suite_ignores_the_contributors_own_settings(self, tmp_path: Path) -> None:
        """Signing that cannot work, a hook that refuses, and strict mode in the shell (#229)."""
        hook = tmp_path / "hooks" / "pre-commit"
        hook.parent.mkdir()
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
        hook.chmod(0o755)
        config = tmp_path / "gitconfig"
        config.write_text(
            f"[commit]\ngpgsign = true\n[tag]\ngpgsign = true\n[gpg]\nprogram = no-such-program\n"
            f"[core]\nhooksPath = {hook.parent.as_posix()}\n",
            encoding="utf-8",
        )

        result = subprocess.run(  # nosec B603
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "tests/package/test_plugin.py",
            ],
            cwd=Path(__file__).parents[2],
            env={**os.environ, "GIT_CONFIG_GLOBAL": str(config), "RHIZA_STRICT": "1", "RHIZA_DOCTEST_FOLDERS": "nope"},
            capture_output=True,
            text=True,
        )

        assert result.returncode == 0, result.stdout + result.stderr

    def test_the_executable_is_resolved_through_path(self) -> None:
        """Once, at import, which the Windows jobs need."""
        assert Path(GIT).stem == "git", GIT
        assert Path(GIT).is_absolute(), GIT


def test_no_check_shells_out_unbounded() -> None:
    """Every check goes through :func:`run`, which has the time limit (#44)."""
    folder = Path(_process.__file__).parent / "checks"
    texts = {path.name: path.read_text(encoding="utf-8") for path in folder.glob("*.py")}

    assert texts
    assert not [name for name, text in texts.items() if "subprocess.run" in text]
