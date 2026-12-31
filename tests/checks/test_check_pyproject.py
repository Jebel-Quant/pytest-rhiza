"""Tests for ``checks/test_pyproject.py``.

A project may hold several defects at once: the number of failures is compared too, so one
that is no longer found shows up, and so does one that is found twice.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest
from conftest import RHIZA_MANAGED

from pytest_rhiza._versions import is_python_semver

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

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
    repo = subject({**edited(), ".bumpversion.toml": "this is not = = toml\n"}, tag="v1.2.3")

    result = repo.run("test_pyproject")

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"{TOTAL_CHECKS} passed" in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("files", "said"),
    [
        ({"README.md": "# Demo\n"}, "pyproject.toml not found at project root"),
        ({"pyproject.toml": '[tool.other]\nkey = "value"\n'}, "missing a [project] table"),
    ],
    ids=["no-manifest", "no-project-table"],
)
def test_nothing_to_read_is_a_failure(subject: Callable[..., Subject], files: dict[str, str], said: str) -> None:
    """Not a skip."""
    result = subject(files, tag="v1.2.3").run("test_pyproject")

    assert result.returncode != 0
    assert said in result.stdout, result.stdout


def test_everything_missing_is_reported(subject: Callable[..., Subject]) -> None:
    """Listing another field as dynamic excuses nothing (#227), and classifiers are optional (#204)."""
    manifest = '[project]\ndynamic = ["name", "keywords"]\n'

    result = subject({"pyproject.toml": manifest}, tag="v1.2.3").run("test_pyproject")

    assert result.returncode != 0
    for field in ("name", "description", "readme", "requires-python", "license", "authors"):
        assert f"missing required field '{field}'" in result.stdout, result.stdout
    for said in (
        "[project] declares no version",
        "missing a [project.urls] table",
        "missing a [dependency-groups] table",
    ):
        assert said in result.stdout, result.stdout
    assert "13 failed" in result.stdout, result.stdout


def test_a_missing_bumpversion_config_is_reported(subject: Callable[..., Subject]) -> None:
    """With the files that are searched, and a hint on one that never is (rhiza#1453)."""
    files = edited(("[tool.bumpversion]", "[tool.other]"))

    result = subject({**files, ".rhiza/.cfg.toml": "[tool.bumpversion]\n"}, tag="v1.2.3").run("test_pyproject")

    assert result.returncode != 0
    assert "no bumpversion config was found" in result.stdout, result.stdout
    assert ".bumpversion.toml, .bumpversion.cfg, setup.cfg, pyproject.toml" in result.stdout, result.stdout
    assert "A leftover .rhiza/.cfg.toml is present" in result.stdout, result.stdout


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

    result = subject(files, tag="v1.2.3").run("test_pyproject")

    assert result.returncode != 0
    assert "10 failed" in result.stdout, result.stdout
    for said in (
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
    ):
        assert said in result.stdout, result.stdout


def test_fields_the_backend_supplies_count_as_declared(subject: Callable[..., Subject]) -> None:
    """PEP 621 lets a manifest list them in ``dynamic`` (#227). There is no value to judge then."""
    start, end = SOUND_PYPROJECT.index("version ="), SOUND_PYPROJECT.index("classifiers =")
    tables, groups = SOUND_PYPROJECT.index("[project.urls]"), SOUND_PYPROJECT.index("[dependency-groups]")
    listed = 'dynamic = ["version", "description", "readme", "requires-python", "license", "authors", "urls"]\n'
    manifest = SOUND_PYPROJECT[:start] + listed + SOUND_PYPROJECT[end:tables] + SOUND_PYPROJECT[groups:]
    repo = subject({"pyproject.toml": manifest, **RHIZA_MANAGED}, tag="v1.2.3")

    result = repo.run("test_pyproject", args=("--rhiza-strict",))

    assert result.returncode == 0, result.stdout + result.stderr
    assert "no written version to compare against git" in result.stdout, result.stdout
    # Six about the version, two about the URLs, and three about the other values.
    assert f"{TOTAL_CHECKS - 11} passed, 11 skipped" in result.stdout, result.stdout


def test_a_version_both_written_and_dynamic_is_reported(subject: Callable[..., Subject]) -> None:
    """The two would disagree silently."""
    files = edited(('version = "1.2.3"', 'version = "1.2.3"\ndynamic = ["version"]'))

    result = subject(files, tag="v1.2.3").run("test_pyproject")

    assert result.returncode != 0
    assert "both writes `version` and lists it in `dynamic`" in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("groups", "said"),
    [
        ('a = ["pytest"]\nB_c = [{include-group = "a"}]\ntest = ["ruff", {include-group = "b-c"}]', "1 passed"),
        ('base = ["ruff"]\ntest = [{include-group = "base"}]', "must list pytest as a dependency"),
        ('test = ["pytest", {include-group = "gone"}]', "'gone' is included but not declared"),
        ('a = [{include-group = "test"}]\ntest = ["pytest", {include-group = "a"}]', "test -> a -> test is a cycle"),
        ('test = "pytest"', "'test' is not a list"),
        ('test = [{other = "ruff"}]', "must list pytest as a dependency"),
    ],
    ids=["nested", "no-pytest", "unknown", "cycle", "not-a-list", "unknown-table"],
)
def test_included_groups_are_followed(subject: Callable[..., Subject], groups: str, said: str) -> None:
    """PEP 735 lets a group include another, whose name may be spelled differently (#197)."""
    repo = subject({"pyproject.toml": f'[project]\nname = "demo"\n\n[dependency-groups]\n{groups}\n'})

    result = repo.run("test_pyproject", args=("-k", "test_group_includes_pytest"))

    assert (result.returncode == 0) is (said == "1 passed"), result.stdout + result.stderr
    assert said in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("name", "config"),
    [(".bumpversion.toml", "[tool.bumpversion]\n"), (".bumpversion.cfg", "[bumpversion]\ncurrent_version = 1.2.3\n")],
)
def test_a_config_that_wins_over_the_manifest_is_reported(
    subject: Callable[..., Subject], name: str, config: str
) -> None:
    """bump-my-version reads the first one it finds."""
    result = subject({**edited(), name: config}, tag="v1.2.3").run("test_pyproject")

    assert result.returncode != 0
    assert f"'{name}'" in result.stdout, result.stdout
    assert "searched before pyproject.toml" in result.stdout, result.stdout


@pytest.mark.parametrize(("declared", "judged"), [("", False), ("0", False), ("yes", True)])
def test_committing_and_tagging_is_judged_for_the_rhiza_release_flow_only(
    subject: Callable[..., Subject], declared: str, judged: bool
) -> None:
    """Elsewhere it is bump-my-version's own default, and fine in strict mode too (#144)."""
    repo = subject({"pyproject.toml": edited(COMMITS_AND_TAGS)["pyproject.toml"]}, tag="v1.2.3")

    result = repo.run("test_pyproject", args=("--rhiza-strict",), env={"RHIZA_RELEASE_FLOW": declared})

    assert (result.returncode != 0) is judged, result.stdout + result.stderr
    said = "must be false: the release flow" if judged else "the rhiza release workflow is not declared"
    assert said in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("tag", "merged", "said"),
    [
        (None, None, "No version tags found"),
        # A release in flight (#62), and one that was forgotten (#85).
        ("v1.2.2", "", f"{TOTAL_CHECKS} passed"),
        ("v1.2.2", "2020-01-01T00:00:00+0000", "never tagged and never published"),
    ],
    ids=["never-released", "in-flight", "forgotten"],
)
def test_a_version_ahead_of_the_tags(
    subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch, tag: str | None, merged: str | None, said: str
) -> None:
    """Fine, unless the bump merged long ago."""
    if merged:
        monkeypatch.setenv("GIT_COMMITTER_DATE", merged)
    repo = subject(edited(), tag=tag)
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")

    result = repo.run("test_pyproject")

    assert (result.returncode != 0) is bool(merged), result.stdout + result.stderr
    assert said in result.stdout, result.stdout


def test_a_version_is_judged_whole(subject: Callable[..., Subject]) -> None:
    """Only its start used to be looked at (#205)."""
    assert all(is_python_semver(version) for version in ("1.2.3", "1.2.3rc1", "1.2.3.dev1", "1.2.3.post1"))
    assert not any(is_python_semver(version) for version in ("1.2", "1.2.3garbage", "1.2.3.4"))

    result = subject(edited(("1.2.3", "1.2.3garbage"))).run("test_pyproject", args=("-k", "semver"))

    assert result.returncode != 0
    assert "does not follow semver" in result.stdout, result.stdout
