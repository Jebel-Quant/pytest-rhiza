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

TOTAL_CHECKS = 28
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
    """Not a skip."""
    subject({"README.md": "# Demo\n"}).fails("test_pyproject", "pyproject.toml not found at project root")
    subject({"pyproject.toml": "[tool.other]\n"}).fails("test_pyproject", "missing a [project] table")


def test_everything_missing_is_reported(subject: Callable[..., Subject]) -> None:
    """Listing another field as dynamic excuses nothing (#227), and classifiers are optional (#204)."""
    files = {"pyproject.toml": '[project]\ndynamic = ["name", "keywords"]\n'}
    fields = ("name", "description", "readme", "requires-python", "license", "authors")

    subject(files, tag="v1.2.3").fails(
        "test_pyproject",
        "13 failed",
        *(f"missing required field '{field}'" for field in fields),
        "[project] declares no version",
        "missing a [project.urls] table",
        "missing a [dependency-groups] table",
    )


def test_a_missing_bumpversion_config_is_reported(subject: Callable[..., Subject]) -> None:
    """A leftover file is blamed only where there is one (#1453)."""
    said = subject({"pyproject.toml": '[project]\nname = "demo"\nversion = "1.2.3"\n'}).fails(
        "test_pyproject", "no bumpversion config was found"
    )
    assert "leftover" not in said


def test_every_wrong_value_is_reported(subject: Callable[..., Subject]) -> None:
    """A blank value looks configured, which is worse than none."""
    files = edited(
        ('name = "demo"', 'name = "   "'),
        ('version = "1.2.3"', 'version = "1.1.0"'),
        ("A demonstration project", "  "),
        (">=3.11", " "),
        ('{ name = "Demo Author" }', '{ email = "nobody@example.com" }'),
        (' :: 3.11"]', ' :: 3.11", "License :: OSI Approved :: MIT License"]'),
        ('Homepage = "https://example.com/demo"', 'Homepage = "  "'),
        ("pytest>=8.1", "coverage"),
        ("allow_dirty = false", 'current_version = "1.0.0"'),
        COMMITS_AND_TAGS,
    )

    subject(files, tag="v1.2.3").fails(
        "test_pyproject",
        "10 failed",
        "[project].name must be a non-empty string",
        "is behind the newest git tag",
        "[project].description must be a non-empty string",
        "[project].requires-python must be",
        "must have a non-empty 'name'",
        "must not include any deprecated 'License :: ' entry",
        "'Homepage' must be non-empty",
        "must list pytest as a dependency",
        "bumping from the stale value cannot match",
        "must be false: the release flow commits and tags",
    )


def test_fields_the_backend_supplies_count_as_declared(subject: Callable[..., Subject]) -> None:
    """PEP 621 lets a manifest list them in ``dynamic`` (#227). There is no value to judge then."""
    start, end = SOUND_PYPROJECT.index("version ="), SOUND_PYPROJECT.index("classifiers =")
    tables, groups = SOUND_PYPROJECT.index("[project.urls]"), SOUND_PYPROJECT.index("[dependency-groups]")
    listed = 'dynamic = ["version", "description", "readme", "requires-python", "license", "authors", "urls"]\n'
    manifest = SOUND_PYPROJECT[:start] + listed + SOUND_PYPROJECT[end:tables] + SOUND_PYPROJECT[groups:]
    subject({"pyproject.toml": manifest, **RHIZA_MANAGED}, tag="v1.2.3").passes(
        "test_pyproject",
        "no written version to compare against git",
        f"{TOTAL_CHECKS - 11} passed, 11 skipped",
        args=("--rhiza-strict",),
    )


def test_included_groups_are_followed(subject: Callable[..., Subject]) -> None:
    """PEP 735 lets a group include another, whose name may be spelled differently (#197)."""
    cases = [
        ('a = ["pytest"]\nB_c = [{include-group = "a"}]\ntest = ["ruff", {include-group = "b-c"}]', "1 passed"),
        ('base = ["ruff"]\ntest = [{include-group = "base"}]', "must list pytest as a dependency"),
        ('test = ["pytest", {include-group = "gone"}]', "'gone' is included but not declared"),
        ('a = [{include-group = "test"}]\ntest = ["pytest", {include-group = "a"}]', "test -> a -> test is a cycle"),
        ('test = "pytest"', "'test' is not a list"),
        ('test = [{other = "ruff"}]', "must list pytest as a dependency"),
    ]

    for groups, said in cases:
        repo = subject({"pyproject.toml": f'[project]\nname = "demo"\n\n[dependency-groups]\n{groups}\n'})
        judge = repo.passes if said == "1 passed" else repo.fails
        judge("test_pyproject", said, args=("-k", "test_group_includes_pytest"))


def test_the_version_has_one_place(subject: Callable[..., Subject]) -> None:
    """bump-my-version reads the first config it finds, and ``dynamic`` contradicts a written version."""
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

    both = edited(('version = "1.2.3"', 'version = "1.2.3"\ndynamic = ["version"]'))
    subject(both, tag="v1.2.3").fails("test_pyproject", "both writes `version` and lists it in `dynamic`")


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
