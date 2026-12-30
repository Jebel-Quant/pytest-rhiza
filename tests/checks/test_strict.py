"""Subject-repository tests for ``--rhiza-strict`` (#133).

Strict mode exists because a skipped check reads as a pass (#34), and this repository's
own ``grep "skipped"`` guard protected nobody but itself. Three properties are pinned:

* **An unmeasured skip fails under strict mode**, whether it was raised in a fixture
  (``latest_tag``, which surfaces in the setup phase) or in a test body
  (``test_doctests``), and whether strict mode came from the flag or from
  ``RHIZA_STRICT``.
* **A not-applicable skip never fails**, strict or not. A Cargo member inheriting its
  version from the workspace has nothing for the version checks to judge, and turning
  that red would make strict mode unusable on exactly the repos it is meant for.
* **Without strict mode nothing changes**, except that the reason now says
  ``unmeasured:`` — the label a reader of ``-rs`` needs to tell the two kinds apart.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from test_check_cargo_toml import SOUND_CARGO, _crate

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

# Asserted together with the reason in every strict test: pytest 8.x prints only the first
# 50 characters of a failure with no crash location under `--tb=line`, which the
# `lowest-deps` gate caught cutting the reason off mid-word.
STRICT_VERDICT = "--rhiza-strict: unmeasured:"


class TestUnmeasuredSkips:
    """Missing inputs: a skip by default, a failure under strict mode."""

    def test_no_tags_skips_by_default_and_says_it_measured_nothing(self, subject: Callable[..., Subject]) -> None:
        """The default is unchanged, so an upgrade alone cannot turn a consumer red."""
        repo = subject({"README.md": "# demo\n"})

        result = repo.run("test_release_tags")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "unmeasured: No version tags found in repository" in result.stdout, result.stdout

    def test_no_tags_fails_under_the_flag(self, subject: Callable[..., Subject]) -> None:
        """``latest_tag`` skips during setup, so this is the fixture path through the hook."""
        repo = subject({"README.md": "# demo\n"})

        result = repo.run("test_release_tags", args=("--rhiza-strict",))

        assert result.returncode != 0, result.stdout + result.stderr
        assert STRICT_VERDICT in result.stdout, result.stdout
        assert "No version tags found" in result.stdout, result.stdout

    def test_no_tags_fails_under_the_environment_variable(self, subject: Callable[..., Subject]) -> None:
        """``RHIZA_STRICT`` is the spelling for a runner that cannot add a flag."""
        repo = subject({"README.md": "# demo\n"})

        result = repo.run("test_release_tags", env={"RHIZA_STRICT": "1"})

        assert result.returncode != 0, result.stdout + result.stderr
        assert STRICT_VERDICT in result.stdout, result.stdout

    def test_no_doctest_folder_fails_under_the_flag(self, subject: Callable[..., Subject]) -> None:
        """A skip raised in a test body takes the call-phase path through the hook."""
        repo = subject({"README.md": "# demo\n"}, tag="v1.2.3")

        result = repo.run("test_docstrings", args=("--rhiza-strict",), env={"RHIZA_DOCTEST_FOLDERS": "nowhere"})

        assert result.returncode != 0, result.stdout + result.stderr
        assert STRICT_VERDICT in result.stdout, result.stdout
        assert "No doctest folder found" in result.stdout, result.stdout


class TestNotApplicableSkips:
    """No subject for the assertion: a skip, strict or not."""

    def test_a_workspace_inherited_version_still_passes_under_the_flag(self, subject: Callable[..., Subject]) -> None:
        """Strict mode must not punish a layout the checks deliberately support."""
        manifest = SOUND_CARGO.replace('version = "1.2.3"', "version.workspace = true").replace(
            'description = "A demonstration crate"', "description.workspace = true"
        )
        repo = subject(_crate(**{"Cargo.toml": manifest}), tag="v1.2.3")

        result = repo.run("test_cargo_toml", args=("--rhiza-strict",))

        assert result.returncode == 0, result.stdout + result.stderr
        assert "inherited from the workspace" in result.stdout, result.stdout
        assert STRICT_VERDICT not in result.stdout, result.stdout
