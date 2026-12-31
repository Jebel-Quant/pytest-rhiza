"""Tests for the plugin's fixtures and strict mode, and for the settings in ``[tool.pytest-rhiza]``.

The ``root`` fixture is the one thing this port genuinely changed — the synced conftest
counted directories up from ``__file__``, which stops being the repository once the code
is installed — so its three resolution branches are pinned here individually.
"""

from __future__ import annotations

import shutil
import subprocess  # nosec B404
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from pytest_rhiza._settings import KNOWN, read_settings

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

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
    readme = (Path(__file__).resolve().parents[2] / "README.md").read_text(encoding="utf-8")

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
