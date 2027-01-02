"""Tests for the version in pyproject.toml, its bump-my-version config and its release tags.

``pytest --pyargs pytest_rhiza.checks.test_pyproject``. Ported from ``jebel-quant/rhiza``, whose
``python-core`` bundle synced it as ``.rhiza/tests/test_pyproject.py``.

**Whether the file is valid is not asked here.** ``validate-pyproject`` does that better, and rhiza's
template runs it as a pre-commit hook. The rules about a project's metadata, such as its authors,
URLs and ``test`` group, are gone as well: nothing breaks without them. What is left no standard tool
checks, and a release goes wrong without it.

**Dynamic versions.** A project may derive its version from git: ``dynamic = ["version"]`` and a
backend plugin such as hatch-vcs. The tests about a *written* version then skip, since a number
derived from git cannot disagree with git.

One defect remains there, and it is silent: a clone without tags gives ``0.1.dev1+g1234567``, so a
release built from a shallow checkout has a version nobody asked for. It cannot be seen from here.
Fetch the full history (``fetch-depth: 0``) in any job that builds a distribution.
"""

from __future__ import annotations

import tomllib
from functools import partial
from pathlib import Path

import pytest

from pytest_rhiza._bumpversion import (
    DISCOVERABLE_CONFIGS,
    assert_release_flow_owns_the_commit_and_the_tag,
    discovered_configs,
    legacy_config_hint,
    require_rhiza_release_flow,
    shadowing_configs,
)
from pytest_rhiza._release_state import assert_release_not_stalled
from pytest_rhiza._toml import TomlTable
from pytest_rhiza._versions import assert_declared_version_not_behind_tag, is_python_semver, toml_version


@pytest.fixture(scope="module")
def pyproject(root: Path) -> TomlTable:
    """Load pyproject.toml. Without one this is a failure: a skip would read as a pass (#34)."""
    path = root / "pyproject.toml"
    if not path.is_file():
        pytest.fail("pyproject.toml not found at project root")
    with path.open("rb") as f:
        return tomllib.load(f)


@pytest.fixture(scope="module")
def static_version(pyproject: TomlTable) -> str:
    """Return the version as written, or skip when the project leaves it to its build backend.

    Neither is a failure, or a manifest without any version would pass.
    """
    project = pyproject.get("project")
    if not isinstance(project, dict):
        pytest.fail("pyproject.toml is missing a [project] table")
    version = project.get("version")
    if isinstance(version, str):
        return version
    if "version" in project.get("dynamic", []):
        pytest.skip("[project].version is dynamic — no written version to compare against git")
    pytest.fail('[project] declares no version: write one, or list it in `dynamic` (`dynamic = ["version"]`)')


class TestVersion:
    """The version as it is written."""

    def test_version_follows_semver(self, static_version: str) -> None:
        """It has to be MAJOR.MINOR.PATCH, which the release tags and the bump rely on."""
        assert is_python_semver(static_version), (
            f"[project].version {static_version!r} does not follow semver (expected MAJOR.MINOR.PATCH)"
        )


class TestBumpversionConfigIsDiscoverable:
    """The release flow must find a version config, not silently invent one (#1453).

    bump-my-version searches four filenames and stops. When it finds none it does
    **not** fail — it falls back to ``git describe`` and reports the last reachable
    tag as the current version. Release tooling then computes bump candidates from
    that number rather than the project's, which is how a repo at 0.7.0 with a
    newest reachable tag of v0.6.4 gets offered "minor → v0.7.0", a version it has
    already published.

    Once a ``[tool.bumpversion]`` table exists in pyproject.toml, bump-my-version
    reads and rewrites PEP 621 ``[project].version`` natively, so the minimum
    workable config is three lines and duplicates the version string nowhere::

        [tool.bumpversion]
        allow_dirty = false
        # /rhiza:release commits and tags itself so the changelog lands in the
        # bump commit.
        commit = false
        tag = false

    Add a ``[[tool.bumpversion.files]]`` entry per *additional* location (a plugin
    manifest, a self-referencing CI stub pin) — never for ``[project].version``
    itself.
    """

    def test_a_discoverable_config_exists(self, root: Path, pyproject: TomlTable, static_version: str) -> None:
        """A bumpversion section must live in a file bump-my-version actually reads."""
        assert discovered_configs(root), (
            f"pyproject.toml declares version {static_version!r} but no bumpversion config "
            f"was found in any file bump-my-version searches ({', '.join(DISCOVERABLE_CONFIGS)}). "
            f"It will silently fall back to `git describe`, so a release can be cut at a version "
            f"that already exists. Add a [tool.bumpversion] table to pyproject.toml."
            f"{legacy_config_hint(root)}"
        )

    def test_pyproject_is_the_config_that_wins(self, root: Path, static_version: str) -> None:
        """No earlier-searched file may shadow pyproject.toml's table.

        Search order is significant: a ``.bumpversion.toml`` beats pyproject.toml and
        takes ``[project].version`` out of the picture, so the two version numbers can
        then drift apart unnoticed. A Python project keeps its version in one place.
        """
        shadowing = shadowing_configs(root, "pyproject.toml")
        assert not shadowing, (
            f"{shadowing} is searched before pyproject.toml and would shadow its "
            f"[tool.bumpversion] table, detaching the bump from [project].version "
            f"({static_version!r})"
        )

    def test_config_does_not_duplicate_the_version(self, pyproject: TomlTable, static_version: str) -> None:
        """``current_version`` is redundant in pyproject.toml, and drifts once stale."""
        section = pyproject.get("tool", {}).get("bumpversion")
        if not isinstance(section, dict):
            pytest.skip("no [tool.bumpversion] table — reported by test_a_discoverable_config_exists")
        declared_in_config = section.get("current_version")
        assert declared_in_config in (None, static_version), (
            f"[tool.bumpversion].current_version is {declared_in_config!r} but "
            f"[project].version is {static_version!r}; bumping from the stale value cannot "
            f"match the version in the file. Drop current_version — bump-my-version reads "
            f"[project].version natively."
        )

    def test_the_release_flow_owns_the_commit_and_the_tag(self, pyproject: TomlTable, root: Path) -> None:
        """``/rhiza:release`` folds the changelog into the bump commit and tags it itself.

        Only where that workflow is declared (#144) — by ``.rhiza/template.yml`` or
        ``RHIZA_RELEASE_FLOW`` — because bump-my-version's own default is to commit and tag.
        """
        section = pyproject.get("tool", {}).get("bumpversion")
        if not isinstance(section, dict):
            pytest.skip("no [tool.bumpversion] table — reported by test_a_discoverable_config_exists")
        require_rhiza_release_flow(root)
        assert_release_flow_owns_the_commit_and_the_tag(section)


class TestGitTagVersion:
    """Tests for harmony between the latest git tag and pyproject.toml version."""

    def test_pyproject_version_is_not_behind_the_latest_tag(self, latest_tag: str, static_version: str) -> None:
        """[project].version must be the newest vX.Y.Z tag, or ahead of it.

        Ahead is a release in flight; behind is drift. See
        :mod:`pytest_rhiza._versions` for why this is not an equality check.

        Skipped on a dynamic version, where the two cannot disagree: the number *is*
        derived from the tag, so there is no second copy to drift.
        """
        assert_declared_version_not_behind_tag(
            latest_tag,
            static_version,
            location="[project].version in pyproject.toml",
            consequence=(
                "bump-my-version reads [project].version natively, so the next release would "
                "bump from a number older than what is already published."
            ),
        )

    def test_the_bump_that_produced_this_version_was_tagged(
        self, latest_tag: str, static_version: str, root: Path
    ) -> None:
        """The bump that produced this version must have been tagged (#85).

        ``assert_declared_version_not_behind_tag`` permits the manifest to lead the newest
        tag, because that is what a release in flight looks like. Nothing bounded how long
        it may lead for, so a release whose phase B never ran stayed green indefinitely
        while declaring a version that was never tagged and never published. See
        :mod:`pytest_rhiza._release_state`.

        Skipped on a dynamic version, and this is the assertion that dynamic versioning
        makes unnecessary rather than merely unassertable: there is no bump to leave
        untagged. The version does not move until the tag does.
        """
        assert_release_not_stalled(
            root,
            latest_tag,
            static_version,
            manifest="pyproject.toml",
            read_version=partial(toml_version, "project"),
        )
