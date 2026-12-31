"""Tests for what the checks share: the plugin, the settings, child processes, and running together."""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from conftest import RHIZA_MANAGED
from test_check_docs import SOUND as SOUND_DOCS
from test_check_pyproject import SOUND_PYPROJECT
from test_check_workflows import SOUND as SOUND_WORKFLOW

from pytest_rhiza import _process
from pytest_rhiza._fences import bash_usable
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
from pytest_rhiza._settings import KNOWN, read_settings

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject


# The plugin and the settings.

_GIT = shutil.which("git") or "/usr/bin/git"


def _git(cwd: Path, *args: str) -> None:
    """Run a git command in ``cwd``, failing the test if it errors.

    Args:
        cwd: Directory to run in.
        args: Arguments after the ``git`` executable.
    """
    subprocess.run([_GIT, *args], cwd=cwd, check=True, capture_output=True)  # nosec B603


def _assert_latest_tag(
    pytester: pytest.Pytester, tags: tuple[str, ...], expected: str, *, config: tuple[str, ...] = ()
) -> None:
    """Tag a throwaway repository and assert which tag ``latest_tag`` reports.

    Args:
        pytester: The inner pytest run, whose directory becomes the repository.
        tags: Tags to place on its only commit.
        expected: The tag the fixture must return.
        config: A git setting for that repository, as a name and a value.
    """
    repo = pytester.path
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "test")
    (repo / "seed.txt").write_text("seed\n", encoding="utf-8")
    _git(repo, "add", "seed.txt")
    _git(repo, "commit", "-q", "-m", "seed")
    for tag in tags:
        _git(repo, "tag", tag)
    if config:
        _git(repo, "config", *config)

    pytester.makeini("[pytest]\n")
    pytester.makepyfile(
        test_tag=f"""
        def test_newest(latest_tag):
            assert latest_tag == {expected!r}
        """
    )
    pytester.runpytest().assert_outcomes(passed=1)


class TestRootResolution:
    """``root`` must name the project under test, never the installed package."""

    def test_root_is_the_directory_holding_the_config_file(self, pytester: pytest.Pytester) -> None:
        """With an ini file present, the root is its directory."""
        pytester.makeini("[pytest]\n")
        pytester.makepyfile(
            test_root="""
            def test_root_matches_inipath(root, request):
                assert request.config.inipath is not None
                assert root == request.config.inipath.parent
            """
        )
        pytester.runpytest().assert_outcomes(passed=1)

    def test_root_falls_back_to_the_invocation_directory(self, pytester: pytest.Pytester) -> None:
        """With no ini file, the root is where pytest was invoked.

        Not ``config.rootpath``: with no ini file pytest derives the rootdir from the
        arguments, and under ``--pyargs`` those are site-packages paths.
        """
        pytester.makepyfile(
            test_root="""
            from pathlib import Path

            def test_root_matches_invocation_dir(root, request):
                assert request.config.inipath is None
                assert root == Path(request.config.invocation_params.dir)
            """
        )
        pytester.runpytest().assert_outcomes(passed=1)

    def test_rhiza_root_option_wins(self, pytester: pytest.Pytester, tmp_path: Path) -> None:
        """``--rhiza-root`` overrides detection, which is how a repo elsewhere is checked."""
        elsewhere = tmp_path / "some-other-repo"
        elsewhere.mkdir()
        pytester.makeini("[pytest]\n")
        pytester.makepyfile(
            test_root=f"""
            from pathlib import Path

            def test_root_is_the_override(root):
                assert root == Path({str(elsewhere)!r})
            """
        )
        pytester.runpytest("--rhiza-root", str(elsewhere)).assert_outcomes(passed=1)


class TestLatestTag:
    """``latest_tag`` reads git, and skips rather than fails where there is nothing to read."""

    def test_skips_when_the_repository_has_no_tags(self, pytester: pytest.Pytester) -> None:
        """A project that has never released must not fail the version checks."""
        _git(pytester.path, "init", "-q")
        pytester.makeini("[pytest]\n")
        pytester.makepyfile(
            test_tag="""
            def test_needs_a_tag(latest_tag):
                raise AssertionError("should not run")
            """
        )
        result = pytester.runpytest("-rs")
        result.assert_outcomes(skipped=1)
        result.stdout.fnmatch_lines(["*No version tags found in repository*"])

    def test_a_git_failure_is_reported_as_one(self, pytester: pytest.Pytester) -> None:
        """An unreadable repository was reported as one with no tags (#187)."""
        (pytester.path / ".git").write_text("gitdir: nowhere\n", encoding="utf-8")
        pytester.makeini("[pytest]\n")
        pytester.makepyfile(
            test_tag="""
            def test_needs_a_tag(latest_tag):
                raise AssertionError("should not run")
            """
        )

        result = pytester.runpytest("-rs")

        result.assert_outcomes(skipped=1)
        result.stdout.fnmatch_lines(["*unmeasured: git could not list the tags in *fatal: *"])
        result.stdout.no_fnmatch_line("*No version tags found*")

    def test_reports_the_newest_tag_by_version_order(self, pytester: pytest.Pytester) -> None:
        """Not a pre-release of it, nor ``vendor-sync``: git sorts both above it (#157).

        ``column.ui = always`` applies without a terminal, and made one tag of them all (#228).
        """
        tags = ("v0.9.0", "v0.10.0-rc1", "v0.10.0", "v0.2.0", "vendor-sync")
        _assert_latest_tag(pytester, tags, "v0.10.0", config=("column.ui", "always"))

    def test_a_malformed_tag_is_still_reported_when_it_is_the_only_one(self, pytester: pytest.Pytester) -> None:
        """Returned rather than skipped, so the version checks can fail on it by name."""
        _assert_latest_tag(pytester, ("v1.0.0.oops",), "v1.0.0.oops")


class TestStrictMode:
    """``--rhiza-strict`` fails a check that could not measure anything (#133), since a skip reads as a pass (#34)."""

    @pytest.mark.parametrize(
        ("check", "args", "env", "said"),
        [
            # Skipped in a fixture, and then in the test itself.
            ("test_release_tags", (), {}, "unmeasured: No version tags found in repository"),
            ("test_release_tags", ("--rhiza-strict",), {}, "--rhiza-strict: unmeasured: No version tags found"),
            ("test_release_tags", (), {"RHIZA_STRICT": "1"}, "--rhiza-strict: unmeasured: No version tags found"),
            ("test_docstrings", ("--rhiza-strict",), {}, "--rhiza-strict: unmeasured: No doctest folder found"),
        ],
        ids=["off", "flag", "variable", "in-the-test"],
    )
    def test_an_unmeasured_skip_fails(
        self, subject: Callable[..., Subject], check: str, args: tuple[str, ...], env: dict[str, str], said: str
    ) -> None:
        """Only in strict mode, so that an upgrade alone fails nobody."""
        result = subject({"README.md": "# demo\n"}).run(check, args=args, env=env)

        assert (result.returncode != 0) is said.startswith("--rhiza-strict"), result.stdout + result.stderr
        assert said in result.stdout, result.stdout

    def test_a_skip_for_what_does_not_apply_never_fails(self, subject: Callable[..., Subject]) -> None:
        """A crate that inherits its version has nothing to compare."""
        repo = subject({"Cargo.toml": '[package]\nname = "demo"\nversion.workspace = true\n'}, tag="v1.2.3")

        result = repo.run("test_cargo_toml", args=("--rhiza-strict", "-k", "semver"))

        assert result.returncode == 0, result.stdout + result.stderr
        assert "inherited from the workspace" in result.stdout, result.stdout


DEFAULTS = {name: setting.default for name, setting in KNOWN.items()}


def _read(root: Path, text: str) -> object:
    """Return the settings of a project with this ``pyproject.toml``."""
    (root / "pyproject.toml").write_text(text, encoding="utf-8")
    return read_settings(root)


def test_without_settings_the_defaults_count(tmp_path: Path) -> None:
    """However little is there. A Rust or Go project has no manifest at all."""
    assert read_settings(tmp_path) == DEFAULTS
    for text in ("", "[tool.other]\nx = 1\n", "tool = 1\n", "[tool.pytest-rhiza]\n"):
        assert _read(tmp_path, text) == DEFAULTS, text


def test_a_setting_is_returned_as_written(tmp_path: Path) -> None:
    """The order of the layers is their meaning."""
    text = '[tool.pytest-rhiza]\nimport-layers = [["b", "a"], ["c"]]\nmax-function-lines = 5\n'

    assert _read(tmp_path, text) == {**DEFAULTS, "import-layers": [["b", "a"], ["c"]], "max-function-lines": 5}


def test_the_defaults_are_valid_settings() -> None:
    """And documented with the same values."""
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")

    assert all(setting.accepts(setting.default) for setting in KNOWN.values())
    for name, setting in KNOWN.items():
        assert f"| `{name}` | {setting.default or 'nothing'} |" in readme


def test_a_wrong_setting_fails_by_name(tmp_path: Path) -> None:
    """Ignored, a typo would switch the rule off under a green run."""
    cases = [
        ("[tool.pytest-rhiza]\nimport-layer = []\n", "'import-layer' is not a setting. Known: import-layers"),
        ('[tool.pytest-rhiza]\nimport-layers = ["a"]\n', "'import-layers' has to be a list of layers, lowest first"),
        ("[tool.pytest-rhiza]\nimport-layers = [[1]]\n", "'import-layers' has to be a list of layers, lowest first"),
        ("[tool.pytest-rhiza]\nmax-function-lines = 0\n", "'max-function-lines' has to be a whole number above zero"),
        ('[tool.pytest-rhiza]\npublic-api = "../a.txt"\n', "'public-api' has to be a file, relative to the repository"),
        ('[tool.pytest-rhiza]\ntests-may-skip = "a"\n', "'tests-may-skip' has to be a list of tests, files or folders"),
        ("[tool.pytest-rhiza]\nx = 1\ny = 2\n", "'x' is not a setting; 'y' is not a setting"),
        ("[tool]\npytest-rhiza = 1\n", "tool.pytest-rhiza in pyproject.toml has to be a table"),
        ("[tool.pytest-rhiza\n", "pyproject.toml is not valid TOML"),
    ]

    for text, said in cases:
        with pytest.raises(pytest.fail.Exception) as failure:
            _read(tmp_path, text)
        assert said in str(failure.value)


# Child processes, and git.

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
                "tests/test_check_release_tags.py::test_a_tag_no_branch_contains_is_reported",
            ],
            cwd=Path(__file__).parents[1],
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
                "tests/test_package.py::TestLatestTag",
                "tests/test_package.py::TestStrictMode",
            ],
            cwd=Path(__file__).parents[1],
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


# Valid projects pass every check, however unusual they or their surroundings are.
#
# A check that fails a correct project costs more trust than one that misses a defect, and
# nearly every such case found so far was a combination no single check's tests had tried: a
# Flit project (#227), tags printed in columns (#228), a run from a git hook (#222), warnings
# turned into errors (#224). So all the Python checks run together here, in strict mode, over
# whole projects.
#
# Every setting has a twin: the same surroundings with a broken project, which must still fail
# in each of the ways it is broken. Otherwise a setting that switched the checks off would pass.

ALL = (
    "test_readme",
    "test_readme_validation",
    "test_pyproject",
    "test_docstrings",
    "test_release_tags",
    "test_workflows",
    "test_docs",
    "test_imports",
    "test_test_suite",
    "test_code_size",
    "test_public_api",
)

EXAMPLE = '"""A package.\n\n>>> 1 + 1\n2\n"""\n'
FUNCTION = '\n\ndef scale(value: int, by: int = 2) -> int:\n    """Scale a value."""\n    return value * by\n'
SHELL = "```bash\nls\n```\n\n" if bash_usable() else ""

SOUND = {
    **SOUND_DOCS,
    ".github/workflows/ci.yml": SOUND_WORKFLOW,
    "pyproject.toml": SOUND_PYPROJECT,
    "README.md": f"# Demo\n\n{SHELL}```pycon\n>>> 1 + 1\n2\n```\n",
    "src/demo/__init__.py": EXAMPLE + FUNCTION,
    "src/demo/template.py": "import {{ name }}\n",
    "tests/test_demo.py": "def test_demo():\n    assert True\n",
    "tests/public_api.txt": "demo.scale(value, by=2)\n",
    **RHIZA_MANAGED,
}

EXCLUDE = {"RHIZA_DOCTEST_EXCLUDE": "src/demo/template.py"}
"""The project ships a template and says so, which makes the doctest check give a warning."""


def _written(line: str, instead: str) -> dict[str, str]:
    """Return the sound project with one line of its manifest replaced."""
    assert line in SOUND_PYPROJECT
    return {**SOUND, "pyproject.toml": SOUND_PYPROJECT.replace(line, instead)}


PROJECTS: dict[str, tuple[dict[str, str], tuple[tuple[str, ...], ...]]] = {
    "version-and-description-from-the-backend": (
        _written('version = "1.2.3"\ndescription = "A demonstration project"', 'dynamic = ["version", "description"]'),
        (),
    ),
    "two-packages": (
        {**SOUND, "src/other/__init__.py": EXAMPLE, "src/other/part.py": "from demo import __doc__\n"},
        (),
    ),
    "annotated-tag-and-detached-head": (
        SOUND,
        (("tag", "-d", "v1.2.3"), ("tag", "-a", "v1.2.3", "-m", "release"), ("checkout", "-q", "--detach")),
    ),
    "branch-named-like-the-tag": (SOUND, (("branch", "v1.2.3"),)),
}
"""Files, and the git commands to run once they are committed and tagged ``v1.2.3``."""

SURROUNDINGS = ("tags-in-columns", "signatures-in-the-log", "inside-another-repositorys-hook", "warnings-are-errors")

BROKEN = {
    **SOUND,
    "pyproject.toml": SOUND_PYPROJECT.replace('license = "MIT"\n', "")
    + '\n[tool.pytest-rhiza]\nimport-layers = [["low", "part"], ["high"]]\nmax-module-statements = 1\n',
    "README.md": SOUND["README.md"].replace("2\n", "3\n"),
    "src/demo/__init__.py": EXAMPLE.replace("2\n", "3\n"),
    ".github/workflows/ci.yml": SOUND_WORKFLOW.replace("    timeout-minutes: 10\n", ""),
    "docs/lost.md": "[a](#gone)\n",
    "src/demo/part.py": "from demo import _hidden\n",
    "src/demo/low.py": "from demo import high\nx = 1\n",
    "tests/test_demo.py": "import pytest\n\n\ndef test_demo():\n    pytest.skip()\n",
    "src/demo/high.py": "from demo import low\n",
}

BROKEN_WAYS = (
    "test_required_field_present[license]",
    "test_pyproject_version_is_not_behind_the_latest_tag",
    "test_readme_pycon_transcripts_hold",
    "test_doctests",
    "test_every_job_has_a_time_limit",
    "test_every_page_is_in_the_menu",
    "test_every_link_to_a_heading_finds_it",
    "test_no_private_name_is_imported_from_another_module",
    "test_no_import_cycles",
    "test_imports_point_to_lower_layers",
    "test_every_test_checks_something",
    "test_no_test_is_switched_off",
    "test_modules_stay_small",
    "test_the_public_api_is_as_recorded",
)


def _surround(
    setting: str, project: Subject, subject: Callable[..., Subject]
) -> tuple[tuple[str, ...], dict[str, str]]:
    """Apply one setting.

    Args:
        setting: A name from :data:`SURROUNDINGS`.
        project: The project about to be checked.
        subject: Builds the other repository, for the setting that needs one.

    Returns:
        Arguments and environment variables for the run.
    """
    if setting == "tags-in-columns":
        project.git("config", "column.ui", "always")
    if setting == "signatures-in-the-log":
        project.git("config", "log.showSignature", "true")
    if setting == "inside-another-repositorys-hook":
        return (), {"GIT_DIR": str(subject({"README.md": "# Caller\n"}).path / ".git")}
    return (("-W", "error") if setting == "warnings-are-errors" else ()), {}


@pytest.mark.parametrize("name", PROJECTS)
def test_an_unusual_project_passes(subject: Callable[..., Subject], name: str) -> None:
    """In strict mode, so a check that could not measure anything fails here too."""
    files, commands = PROJECTS[name]
    project = subject(files, tag="v1.2.3")
    for command in commands:
        project.git(*command)

    result = project.run(*ALL, args=("--rhiza-strict",), env=EXCLUDE)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("setting", SURROUNDINGS)
def test_a_setting_changes_nothing(subject: Callable[..., Subject], setting: str) -> None:
    """The sound project passes and the broken one fails in every way it is broken."""
    sound, broken = subject(SOUND, tag="v1.2.3"), subject(BROKEN, tag="v1.2.3")
    sound.git("tag", "v0.9.0")
    broken.git("tag", "v2.0.0")

    args, env = _surround(setting, sound, subject)
    passing = sound.run(*ALL, args=("--rhiza-strict", *args), env={**EXCLUDE, **env})
    args, env = _surround(setting, broken, subject)
    failing = broken.run(*ALL, args=("--rhiza-strict", "-rf", *args), env={**EXCLUDE, **env})

    assert passing.returncode == 0, passing.stdout + passing.stderr
    summary = [line for line in failing.stdout.splitlines() if line.startswith("FAILED")]
    assert [way for way in BROKEN_WAYS if not any(way in line for line in summary)] == [], failing.stdout
    assert f"{len(BROKEN_WAYS)} failed" in failing.stdout, failing.stdout
