"""Tests for what the checks share: the plugin, the settings, child processes, and running together."""

from __future__ import annotations

import os
import re
import subprocess  # nosec B404
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import RHIZA_MANAGED, Subject
from test_check_docs import SOUND as SOUND_DOCS
from test_check_pyproject import SOUND_PYPROJECT
from test_check_workflows import SOUND as SOUND_WORKFLOW

from pytest_rhiza._fences import bash_usable
from pytest_rhiza._process import (
    EXECUTE_TIMEOUT,
    EXECUTE_TIMEOUT_ENV,
    GIT,
    INSPECT_TIMEOUT,
    INSPECT_TIMEOUT_ENV,
    execute_timeout,
    git_binary,
    inspect_timeout,
    run,
)
from pytest_rhiza._settings import KNOWN, read_settings

# The plugin and the settings.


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
    repo, said = subject({"README.md": "# demo\n"}), "unmeasured: No version tags found"
    repo.passes("test_release_tags", said)
    repo.fails("test_release_tags", f"--rhiza-strict: {said}", args=("--rhiza-strict",))
    repo.fails("test_release_tags", f"--rhiza-strict: {said}", env={"RHIZA_STRICT": "1"})

    # A crate that inherits its version has nothing to compare, and never fails for that.
    subject({"Cargo.toml": '[package]\nname = "demo"\nversion.workspace = true\n'}, tag="v1.2.3").passes(
        "test_cargo_toml", "inherited from the workspace", args=("--rhiza-strict", "-k", "semver")
    )


def test_a_project_with_nothing_to_judge_skips(subject: Callable[..., Subject]) -> None:
    """Not applicable, so strict mode leaves it alone. The source folder exists, or that would be reported (#257)."""
    modules = "test_code_size test_imports test_public_api test_workflows"
    files = {"src/notes.txt": "", "tests/public_api.txt": ""}
    subject(files).passes(modules, "1 passed, 10 skipped", args=("--rhiza-strict",))


DEFAULTS = {name: setting.default for name, setting in KNOWN.items()}


def _read(root: Path, text: str) -> object:
    """Return the settings of a project with this ``pyproject.toml``."""
    (root / "pyproject.toml").write_text(text, encoding="utf-8")
    return read_settings(root)


def test_settings_are_read_as_written(tmp_path: Path) -> None:
    """The order of the layers is their meaning. Without any, or without a manifest, the defaults count."""
    assert read_settings(tmp_path) == DEFAULTS
    for text in ("", "[tool.other]\nx = 1\n", "tool = 1\n", "[tool.pytest-rhiza]\n"):
        assert _read(tmp_path, text) == DEFAULTS, text

    text = '[tool.pytest-rhiza]\nimport-layers = [["b", "a"], ["c"]]\nmax-function-lines = 5\n'
    assert _read(tmp_path, text) == {**DEFAULTS, "import-layers": [["b", "a"], ["c"]], "max-function-lines": 5}


def test_the_defaults_are_valid_settings() -> None:
    """And documented with the same values."""
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")

    assert all(setting.accepts(setting.default) for setting in KNOWN.values())
    for name, setting in KNOWN.items():
        assert f"| `{name}` | {setting.default or 'nothing'} |" in readme


def test_a_wrong_setting_fails_by_name(tmp_path: Path) -> None:
    """Ignored, a typo would switch the rule off under a green run."""
    table = "[tool.pytest-rhiza]\n"
    cases = {
        f"{table}import-layer = []": "'import-layer' is not a setting. Known: import-layers",
        f'{table}import-layers = ["a"]': "'import-layers' has to be a list of layers, lowest first",
        f"{table}import-layers = [[1]]": "'import-layers' has to be a list of layers, lowest first",
        f"{table}max-function-lines = 0": "'max-function-lines' has to be a whole number above zero",
        f'{table}public-api = "../a.txt"': "'public-api' has to be a file, relative to the repository",
        f'{table}tests-may-skip = "a"': "'tests-may-skip' has to be a list of tests, files or folders",
        f"{table}x = 1\ny = 2": "'x' is not a setting; 'y' is not a setting",
        "[tool]\npytest-rhiza = 1": "tool.pytest-rhiza in pyproject.toml has to be a table",
        "[tool.pytest-rhiza": "pyproject.toml is not valid TOML",
    }
    for text, said in cases.items():
        with pytest.raises(pytest.fail.Exception, match=re.escape(said)):
            _read(tmp_path, text)


# Child processes, and git.

ROOT = Path(__file__).resolve().parents[1]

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


def test_the_pipes_are_utf8_in_both_directions() -> None:
    """Not the locale's encoding (#160). The exit status is returned, and what is not UTF-8 is replaced."""
    code = "import sys; print(ascii(sys.stdin.read()), '\\u2192'); sys.exit(3)"
    result = run([sys.executable, "-c", code], stdin="\u2192")
    assert (result.returncode, result.stdout.strip()) == (3, "'\\u2192' \u2192")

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
    subject({"README.md": "# Untagged\n"}).passes(
        "test_release_tags", "No version tags found", env={"GIT_DIR": str(elsewhere.path / ".git")}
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

    test = "tests/test_check_release_tags.py::test_a_tag_no_branch_contains_is_reported"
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


# Valid projects pass every check, however unusual they or their surroundings are.
#
# A check that fails a correct project costs more trust than one that misses a defect, and
# nearly every such case found so far was a combination no single check's tests had tried: a
# Flit project (#227), tags printed in columns (#228), a run from a git hook (#222), warnings
# turned into errors (#224). So all the Python checks run together here, in strict mode, over
# whole projects.
#
# The same surroundings also get a broken project, which must still fail in each of the ways it
# is broken. Otherwise a setting that switched the checks off would pass.

ALL = (
    "test_readme test_readme_validation test_pyproject test_docstrings test_release_tags test_workflows test_docs "
    "test_imports test_test_suite test_code_size test_public_api"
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


def test_an_unusual_project_passes(subject: Callable[..., Subject]) -> None:
    """In strict mode, so a check that could not measure anything fails here too."""
    written = _written(
        'version = "1.2.3"\ndescription = "A demonstration project"', 'dynamic = ["version", "description"]'
    )
    two = {"src/other/__init__.py": EXAMPLE, "src/other/part.py": "from demo import __doc__\n"}
    subject({**written, **two}, tag="v1.2.3").passes(ALL, args=("--rhiza-strict",), env=EXCLUDE)

    # An annotated tag, a branch named like it, and no branch checked out.
    released = subject(SOUND)
    released.git("tag", "-a", "v1.2.3", "-m", "release")
    released.git("branch", "v1.2.3")
    released.git("checkout", "-q", "--detach")
    released.passes(ALL, args=("--rhiza-strict",), env=EXCLUDE)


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
    env = {**EXCLUDE, "GIT_DIR": str(subject({"README.md": "# Caller\n"}).path / ".git")}

    sound.passes(ALL, args=("--rhiza-strict", *warnings), env=env)
    output = broken.fails(ALL, f"{len(BROKEN_WAYS)} failed", args=("--rhiza-strict", "-rf", *warnings), env=env)
    summary = [line for line in output.splitlines() if line.startswith("FAILED")]
    assert [way for way in BROKEN_WAYS if not any(way in line for line in summary)] == [], output
