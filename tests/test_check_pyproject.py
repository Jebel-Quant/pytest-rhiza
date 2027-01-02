"""Tests for ``checks/test_pyproject.py``.

A project may hold several defects at once: the number of failures is compared too, so one
that is no longer found shows up, and so does one that is found twice.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from conftest import RHIZA_MANAGED, Subject

from pytest_rhiza._versions import is_python_semver

SOUND_PYPROJECT = """
[project]
name = "demo"
version = "1.2.3"
description = "A demonstration project"
readme = "README.md"
requires-python = ">=3.11"
license = "MIT"
authors = [{ name = "Demo Author" }]
classifiers = ["Programming Language :: Python :: 3.11"]

[project.urls]
Homepage = "https://example.com/demo"
Repository = "https://example.com/demo"

[dependency-groups]
test = ["pytest>=8.1"]

[tool.bumpversion]
allow_dirty = false
commit = false
tag = false
"""

TOTAL_CHECKS = 7
"""Every test in the module, so that one lost to a collection change shows up."""

COMMITS_AND_TAGS = ("commit = false\ntag = false", "commit = true\ntag = true")


def edited(*edits: tuple[str, str]) -> dict[str, str]:
    """Return the sound project with some of its lines replaced."""
    manifest = SOUND_PYPROJECT
    for old, new in edits:
        assert old in manifest
        manifest = manifest.replace(old, new, 1)
    return {"pyproject.toml": manifest, **RHIZA_MANAGED}


def test_a_complete_manifest_passes_every_check(subject: Callable[..., Subject]) -> None:
    """A config that cannot be parsed is not one that would win over it."""
    subject({**edited(), ".bumpversion.toml": "this is not = = toml\n"}, tag="v1.2.3").passes(
        "test_pyproject", f"{TOTAL_CHECKS} passed"
    )


def test_nothing_to_read_is_a_failure(subject: Callable[..., Subject]) -> None:
    """Not a skip, which would read as a pass. Listing another field as dynamic excuses nothing."""
    for files, said in (
        ({"README.md": "# Demo\n"}, "pyproject.toml not found at project root"),
        ({"pyproject.toml": "[tool.other]\n"}, "missing a [project] table"),
        ({"pyproject.toml": '[project]\nname = "demo"\n'}, "[project] declares no version"),
        ({"pyproject.toml": '[project]\nversion = 1\ndynamic = ["urls"]\n'}, "[project] declares no version"),
    ):
        subject(files, tag="v1.2.3").fails("test_pyproject", said)


def test_a_missing_bumpversion_config_is_reported(subject: Callable[..., Subject]) -> None:
    """A leftover file is blamed only where there is one (#1453)."""
    said = subject({"pyproject.toml": '[project]\nname = "demo"\nversion = "1.2.3"\n'}).fails(
        "test_pyproject", "no bumpversion config was found"
    )
    assert "leftover" not in said


def test_every_wrong_value_is_reported(subject: Callable[..., Subject]) -> None:
    """All of them in one run."""
    files = edited(
        ('version = "1.2.3"', 'version = "1.1"'),
        ("allow_dirty = false", 'current_version = "1.0.0"'),
        COMMITS_AND_TAGS,
    )

    subject(files, tag="v1.2.3").fails(
        "test_pyproject",
        "4 failed",
        "does not follow semver",
        "is behind the newest git tag",
        "bumping from the stale value cannot match",
        "must be false: the release flow commits and tags",
    )


def test_a_version_derived_from_git_is_not_judged(subject: Callable[..., Subject]) -> None:
    """It cannot disagree with git, and strict mode leaves it alone. The release flow is still judged."""
    subject(edited(('version = "1.2.3"', 'dynamic = ["version"]')), tag="v1.2.3").passes(
        "test_pyproject",
        "no written version to compare against git",
        f"1 passed, {TOTAL_CHECKS - 1} skipped",
        args=("--rhiza-strict",),
    )


def test_the_version_has_one_place(subject: Callable[..., Subject]) -> None:
    """bump-my-version reads the first config it finds."""
    others = {".bumpversion.toml": "[tool.bumpversion]\n", ".bumpversion.cfg": "[bumpversion]\ncurrent_version = 1\n"}
    subject({**edited(), **others}, tag="v1.2.3").fails(
        "test_pyproject", "['.bumpversion.toml', '.bumpversion.cfg'] is searched before pyproject.toml"
    )

    # With the files that are searched, and a hint on one that never is (rhiza#1453).
    none = {**edited(("[tool.bumpversion]", "[tool.other]")), ".rhiza/.cfg.toml": "[tool.bumpversion]\n"}
    subject(none, tag="v1.2.3").fails(
        "test_pyproject",
        ".bumpversion.toml, .bumpversion.cfg, setup.cfg, pyproject.toml",
        "A leftover .rhiza/.cfg.toml is present",
    )


def test_committing_and_tagging_is_judged_for_the_rhiza_release_flow_only(subject: Callable[..., Subject]) -> None:
    """Elsewhere it is bump-my-version's own default, and fine in strict mode too (#144)."""
    repo = subject({"pyproject.toml": edited(COMMITS_AND_TAGS)["pyproject.toml"]}, tag="v1.2.3")
    said = "the rhiza release workflow is not declared"

    repo.passes("test_pyproject", said, args=("--rhiza-strict",), env={"RHIZA_RELEASE_FLOW": "0"})
    repo.fails("test_pyproject", "must be false: the release flow", env={"RHIZA_RELEASE_FLOW": "yes"})


def test_a_version_ahead_of_the_tags(subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch) -> None:
    """Fine without any tag, and while a release is in flight (#62), but not when it was forgotten (#85)."""
    subject(edited()).passes("test_pyproject", "No version tags found")
    in_flight = subject(edited(), tag="v1.2.2")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2020-01-01T00:00:00+0000")
    forgotten = subject(edited(), tag="v1.2.2")
    for repo in (in_flight, forgotten):
        repo.git("update-ref", "refs/remotes/origin/main", "HEAD")

    in_flight.passes("test_pyproject", f"{TOTAL_CHECKS} passed")
    forgotten.fails("test_pyproject", "never tagged and never published")


def test_a_version_is_judged_whole(subject: Callable[..., Subject]) -> None:
    """Only its start used to be looked at (#205)."""
    assert all(is_python_semver(version) for version in ("1.2.3", "1.2.3rc1", "1.2.3.dev1", "1.2.3.post1"))
    assert not any(is_python_semver(version) for version in ("1.2", "1.2.3garbage", "1.2.3.4"))

    subject(edited(("1.2.3", "1.2.3garbage"))).fails("test_pyproject", "does not follow semver", args=("-k", "semver"))
