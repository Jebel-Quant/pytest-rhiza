"""Tests for what the checks share: the plugin, child processes, and running together."""

from __future__ import annotations

import os
import subprocess  # nosec B404
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import RHIZA_MANAGED, Subject
from test_check_pyproject import SOUND_PYPROJECT

from pytest_rhiza._process import (
    GIT,
    INSPECT_TIMEOUT,
    INSPECT_TIMEOUT_ENV,
    git_binary,
    inspect_timeout,
    run,
)

# The plugin.


@pytest.mark.parametrize("case", ["config-file", "no-config-file", "option"])
def test_the_root_is_the_project_under_test(
    pytester: pytest.Pytester, tmp_path_factory: pytest.TempPathFactory, case: str
) -> None:
    """Never the installed package: the option, else the config file's folder, else where pytest was started.

    Not ``config.rootpath``: with no config file pytest derives that from the arguments, and under
    ``--pyargs`` those are paths in site-packages.
    """
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    if case == "config-file":
        pytester.makeini("[pytest]\n")
    if case != "option":
        pytester.chdir()
    expected = elsewhere if case == "option" else pytester.path
    pytester.makepyfile(f"import pathlib\n\ndef test_root(root):\n    assert root == pathlib.Path({str(expected)!r})\n")

    pytester.runpytest(*(["--rhiza-root", str(elsewhere)] if case == "option" else [])).assert_outcomes(passed=1)


@pytest.mark.parametrize(
    ("tags", "said"),
    [
        # A project that was never released must not fail.
        ([], "unmeasured: No version tags found in repository"),
        # Not a pre-release, nor `vendor-sync`: git sorts both above it (#157).
        (["v0.9.0", "v0.10.0-rc1", "v0.10.0", "v0.2.0", "vendor-sync"], "AssertionError: v0.10.0\n"),
        # Without the `v` only where no version has it, and a year is none.
        (["1.9.0", "1.10.0", "2024", "vendor-sync"], "AssertionError: 1.10.0\n"),
        (["v0.9.0", "1.10.0"], "AssertionError: v0.9.0\n"),
        (["2024", "nightly"], "unmeasured: No version tags found in repository"),
        # Returned and not skipped, so the version checks can fail on it by name.
        (["v1.0.0.oops"], "AssertionError: v1.0.0.oops\n"),
        # This was reported as a repository with no tags (#187).
        (None, "unmeasured: git could not list the tags in "),
    ],
    ids=["none", "newest", "without-v", "both", "no-version", "malformed", "git-fails"],
)
def test_latest_tag(subject: Callable[..., Subject], tags: list[str] | None, said: str) -> None:
    """The fixture gives the newest version, or skips when there is nothing to read."""
    files = {"test_tag.py": "def test_tag(latest_tag):\n    raise AssertionError(latest_tag)\n"}
    repo = subject(files if tags is not None else {**files, ".git": "gitdir: nowhere\n"}, git=tags is not None)
    for tag in tags or []:
        repo.git("tag", tag)

    result = repo.run(args=("test_tag.py",))

    assert said in result.stdout, result.stdout
    assert ("fatal: " in result.stdout) is (tags is None), result.stdout


def test_strict_mode_fails_what_was_not_measured(subject: Callable[..., Subject]) -> None:
    """Only that mode, so that an upgrade alone fails nobody (#133). A skip reads as a pass (#34)."""
    repo, said = subject({"pyproject.toml": SOUND_PYPROJECT}), "unmeasured: No version tags found"
    repo.passes("test_pyproject", said)
    repo.fails("test_pyproject", f"--rhiza-strict: {said}", args=("--rhiza-strict",))
    repo.fails("test_pyproject", f"--rhiza-strict: {said}", env={"RHIZA_STRICT": "1"})


def test_a_projects_own_tests_get_the_logger(pytester: pytest.Pytester) -> None:
    """No check uses it any more, but it is a documented fixture."""
    pytester.makepyfile("def test_logger(logger):\n    assert logger.name == 'pytest_rhiza'\n")
    pytester.runpytest().assert_outcomes(passed=1)


# Child processes, and git.

ROOT = Path(__file__).resolve().parents[1]

# Long enough that no machine finishes it inside the one-second budget below, short enough
# that a leaked child cannot outlive the suite.
_SLEEP = "import time; time.sleep(30)"


def test_the_time_limit_can_be_changed_but_not_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A typo falls back to the default."""
    monkeypatch.setenv(INSPECT_TIMEOUT_ENV, "7")
    assert inspect_timeout() == 7

    for value in ("soon", "", "1.5", "0", "-5"):
        monkeypatch.setenv(INSPECT_TIMEOUT_ENV, value)
        assert inspect_timeout() == INSPECT_TIMEOUT, value


def test_what_a_child_prints_is_read_as_utf8() -> None:
    """Not the locale's encoding (#160). The exit status is returned, and what is not UTF-8 is replaced."""
    code = "import sys; sys.stdout.buffer.write('\\u2192'.encode()); sys.exit(3)"
    result = run([sys.executable, "-c", code])
    assert (result.returncode, result.stdout) == (3, "\u2192")

    result = run([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'caf\\xe9')"])
    assert result.stdout == "caf\ufffd"


@pytest.mark.parametrize(("given", "variable"), [(1, "30"), (None, "1")], ids=["argument", "variable"])
def test_a_child_that_outlives_its_budget_is_killed_and_reported(
    monkeypatch: pytest.MonkeyPatch, given: int | None, variable: str
) -> None:
    """A hang becomes a failure (#44), also where the caller names no budget."""
    monkeypatch.setenv(INSPECT_TIMEOUT_ENV, variable)

    with pytest.raises(pytest.fail.Exception, match=r"(?s)Killed after 1s.*the probe never came back"):
        run([sys.executable, "-c", _SLEEP], timeout=given, on_timeout="the probe never came back")


def test_a_check_judges_the_named_repository_inside_a_git_hook(subject: Callable[..., Subject]) -> None:
    """Git sets ``GIT_DIR`` for some hooks, and prefers it over the directory (#222)."""
    elsewhere = subject({"README.md": "# Tagged\n"}, tag="v1.2.3")
    subject({"pyproject.toml": SOUND_PYPROJECT}).passes(
        "test_pyproject", "No version tags found", env={"GIT_DIR": str(elsewhere.path / ".git")}
    )
    # Resolved once, at import, which the Windows jobs need.
    assert Path(GIT).is_absolute()


def test_git_binary_uses_path_or_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """PATH wins when present; an empty PATH falls back to ``/usr/bin/git``."""
    monkeypatch.setattr("shutil.which", lambda _name: "/custom/git")
    assert git_binary() == "/custom/git"
    monkeypatch.setattr("shutil.which", lambda _name: None)
    assert git_binary() == "/usr/bin/git"


def _this_suite(test: str, env: dict[str, str]) -> None:
    """Run one test of this suite, which has to pass in this environment."""
    result = subprocess.run(  # nosec B603
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", test],
        cwd=ROOT,
        env={**os.environ, **env},
        capture_output=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_this_suite_leaves_the_callers_repository_alone(subject: Callable[..., Subject]) -> None:
    """Run from a hook, the subjects' commits and tags used to land in that repository (#222)."""
    caller = subject({"README.md": "# Caller\n"})
    before = caller.git("for-each-ref").stdout

    test = "tests/test_releases.py::test_the_merge_starts_the_clock"
    _this_suite(test, {"GIT_DIR": str(caller.path / ".git")})

    assert caller.git("for-each-ref").stdout == before


def test_this_suite_ignores_the_contributors_own_settings(tmp_path: Path) -> None:
    """Signing that cannot work, a hook that refuses, and strict mode in the shell (#229)."""
    hook = tmp_path / "hooks" / "pre-commit"
    hook.parent.mkdir()
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    signing = "[commit]\ngpgsign = true\n[tag]\ngpgsign = true\n[gpg]\nprogram = no-such-program\n"
    config = tmp_path / "gitconfig"
    config.write_text(f"{signing}[core]\nhooksPath = {hook.parent.as_posix()}\n", encoding="utf-8")

    _this_suite(
        "tests/test_package.py::test_strict_mode_fails_what_was_not_measured",
        {"GIT_CONFIG_GLOBAL": str(config), "RHIZA_STRICT": "1"},
    )


# Valid projects pass, however unusual they or their surroundings are.
#
# A check that fails a correct project costs more trust than one that misses a defect: a
# Flit project did (#227), tags printed in columns (#228), a run from a git hook (#222), and warnings
# turned into errors (#224). So whole projects are judged here, in strict mode.
#
# The same surroundings also get a broken project, which must still fail in each of the ways it
# is broken. Otherwise a setting that switched the checks off would pass.

SOUND = {"pyproject.toml": SOUND_PYPROJECT, **RHIZA_MANAGED}
BROKEN = {**SOUND, "pyproject.toml": SOUND_PYPROJECT.replace("tag = false", "tag = true")}
BROKEN_WAYS = (
    "test_the_release_flow_owns_the_commit_and_the_tag",
    "test_pyproject_version_is_not_behind_the_latest_tag",
)


def test_an_unusual_project_passes(subject: Callable[..., Subject]) -> None:
    """In strict mode, so a check that could not measure anything fails here too."""
    written = 'version = "1.2.3"\ndescription = "A demonstration project"'
    assert written in SOUND_PYPROJECT
    dynamic = SOUND_PYPROJECT.replace(written, 'dynamic = ["version", "description"]')
    subject({**SOUND, "pyproject.toml": dynamic}, tag="v1.2.3").passes("test_pyproject", args=("--rhiza-strict",))

    # An annotated tag, a branch named like it, and no branch checked out.
    released = subject(SOUND)
    released.git("tag", "-a", "v1.2.3", "-m", "release")
    released.git("branch", "v1.2.3")
    released.git("checkout", "-q", "--detach")
    released.passes("test_pyproject", args=("--rhiza-strict",))


@pytest.mark.parametrize("warnings", [(), ("-W", "error")], ids=["as-usual", "warnings-are-errors"])
def test_the_surroundings_change_nothing(subject: Callable[..., Subject], warnings: tuple[str, ...]) -> None:
    """The sound project passes and the broken one fails in every way it is broken.

    With tags printed in columns, signatures in the log, and inside another repository's hook.
    """
    sound, broken = subject(SOUND, tag="v1.2.3"), subject(BROKEN, tag="v1.2.3")
    sound.git("tag", "v0.9.0")
    broken.git("tag", "v2.0.0")
    for project in (sound, broken):
        project.git("config", "column.ui", "always")
        project.git("config", "log.showSignature", "true")
    env = {"GIT_DIR": str(subject({"README.md": "# Caller\n"}).path / ".git")}

    sound.passes("test_pyproject", args=("--rhiza-strict", *warnings), env=env)
    output = broken.fails(
        "test_pyproject", f"{len(BROKEN_WAYS)} failed", args=("--rhiza-strict", "-rf", *warnings), env=env
    )
    summary = [line for line in output.splitlines() if line.startswith("FAILED")]
    assert [way for way in BROKEN_WAYS if not any(way in line for line in summary)] == [], output
