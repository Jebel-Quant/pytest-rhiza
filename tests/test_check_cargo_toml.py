"""Tests for ``checks/test_cargo_toml.py``, which can only ever fail in somebody else's repository.

The rules on the release config are shared with Go (#14), and tested here for both.
"""

from __future__ import annotations

import re
from collections.abc import Callable

import pytest
from conftest import RHIZA_MANAGED, Subject

SOUND_CARGO = """
[package]
name = "demo"
version = "1.2.3"
edition = "2021"
description = "A demonstration crate"
license = "MIT"

[dependencies]
serde = "1.2.3"
"""

SEARCH = "search = '\\[package\\]([\\s\\S]*?)version = \"{current_version}\"'"
UNANCHORED = "search = 'version = \"{current_version}\"'"
SOUND_BUMPVERSION = f"""
[tool.bumpversion]
allow_dirty = false
commit = false
tag = false

[[tool.bumpversion.files]]
filename = "Cargo.toml"
regex = true
{SEARCH}
replace = '[package]\\1version = "{{new_version}}"'
"""

TOTAL_CHECKS = 18
"""Every test in the module, so that one lost to a collection change shows up."""


def crate(**changed: str) -> dict[str, str]:
    """Return a sound crate, with some files replaced or added."""
    return {"Cargo.toml": SOUND_CARGO, ".bumpversion.toml": SOUND_BUMPVERSION, **RHIZA_MANAGED, **changed}


def test_a_complete_crate_passes_every_check(subject: Callable[..., Subject]) -> None:
    """Nothing skipped, nothing failed."""
    subject(crate(), tag="v1.2.3").passes("test_cargo_toml", f"{TOTAL_CHECKS} passed")


@pytest.mark.parametrize(
    ("files", "said"),
    [
        (
            # A config that cannot be parsed counts as none.
            {".bumpversion.toml": "not = = toml\n"},
            ["Cargo.toml not found at project root", "No bumpversion config was found"],
        ),
        (
            {"Cargo.toml": "[package]\npublish = false\n", ".rhiza/.cfg.toml": "[tool.bumpversion]\n"},
            [
                *(f"missing required field '{field}'" for field in ("name", "version", "edition", "description")),
                "declares neither 'license' nor 'license-file'",
                ".bumpversion.toml not found",
                "A leftover .rhiza/.cfg.toml is present",
            ],
        ),
        (
            {"Cargo.toml": "[dependencies]\n", ".bumpversion.toml": "[tool.bumpversion]\n"},
            [
                "Cargo.toml is missing a [package] table",
                "no [[tool.bumpversion.files]] entry targets Cargo.toml",
                "no Cargo.toml entry",
            ],
        ),
        (
            crate(**{".bumpversion.toml": SOUND_BUMPVERSION.replace("regex = true\n", "").replace(SEARCH, UNANCHORED)}),
            ["is not a regex"],
        ),
    ],
    ids=["no-manifest", "no-fields", "no-tables", "no-regex"],
)
def test_what_is_missing_is_reported(subject: Callable[..., Subject], files: dict[str, str], said: list[str]) -> None:
    """All of it at once."""
    subject(files, tag="v1.2.3").fails("test_cargo_toml", *said)


def test_every_wrong_value_is_reported(subject: Callable[..., Subject]) -> None:
    """The number of failures shows that each has its own."""
    manifest = SOUND_CARGO.replace('"demo"', '" "').replace("A demonstration crate", "  ").replace("1.2.3", "1.1.0", 1)
    config = (
        SOUND_BUMPVERSION.replace("allow_dirty = false", 'current_version = "1.2.3"')
        .replace("commit = false\ntag = false", "commit = true\ntag = true")
        .replace(SEARCH, UNANCHORED)
    )
    others = {"pyproject.toml": "[tool.bumpversion]\n", "setup.cfg": "[bumpversion]\ncurrent_version = 1.2.3\n"}
    subject(crate(**{"Cargo.toml": manifest, ".bumpversion.toml": config}, **others), tag="v1.2.3").fails(
        "test_cargo_toml",
        "7 failed",
        "[package].name must be a non-empty string",
        "[package].description must be a non-empty string",
        "bump-my-version derives the current version from the tag",
        "current_version is set in a file rhiza syncs",
        "must be false: the release flow commits and tags",
        "does not mention the [package] table",
        "also declares a bumpversion section",
        "'setup.cfg'",
    )


def test_what_does_not_apply_is_skipped(subject: Callable[..., Subject]) -> None:
    """With the reason, and without a failure."""
    inheriting = re.sub('"(1.2.3|A demonstration crate)"', "{ workspace = true }", SOUND_CARGO, count=2)
    said = ("inherited from the workspace", "No version tags found")
    subject(crate(**{"Cargo.toml": inheriting})).passes("test_cargo_toml", *said)
    # The members of this one have the versions.
    virtual = crate(**{"Cargo.toml": '[workspace]\nmembers = ["crates/*"]\n'})
    subject(virtual, tag="v1.2.3").passes("test_cargo_toml", "virtual workspace manifest")
    # A release in flight (#62), and nothing that declares the rhiza release workflow (#144).
    files = {
        "Cargo.toml": SOUND_CARGO.replace('"1.2.3"', '"9.9.9"', 1).replace("license", "license-file"),
        ".bumpversion.toml": SOUND_BUMPVERSION.replace("commit = false\ntag = false", "commit = true"),
    }
    said = ("cannot name the default branch", "the rhiza release workflow is not declared")
    subject(files, tag="v1.2.3").passes("test_cargo_toml", *said, env={"RHIZA_RELEASE_FLOW": ""})


def test_a_version_is_judged_whole(subject: Callable[..., Subject]) -> None:
    """By Rust's rules, not only its start (#205)."""
    manifest = '[package]\nname = "demo"\nversion = "{}"\n'
    for version in ("1.2.3-canary.1", "1.2.3-rc.1+build.5", "1.2.3-1"):
        repo = subject({"Cargo.toml": manifest.format(version)}, tag="v1.2.2")
        repo.passes("test_cargo_toml", args=("-k", "semver or behind"))
    for version in ("1.2.3garbage", "1.2.3.4", "1.2"):
        repo = subject({"Cargo.toml": manifest.format(version)}, tag="v1.2.2")
        repo.fails("test_cargo_toml", "does not follow semver", args=("-k", "semver or behind"))


# A version may be in ``[workspace.package]``, which is in this file too.
SHARED = '[workspace]\nmembers = []\n\n[workspace.package]\nversion = "1.2.3"\n'
INHERITING = SHARED + '\n[package]\nname = "demo"\nversion.workspace = true\n'
OWN = SHARED + '\n[package]\nname = "demo"\nversion = "1.2.3"\n'


def test_a_shared_version_is_judged(subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch) -> None:
    """It is no reason to skip (#184)."""
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00+00:00")
    judged = ("-k", "semver or behind or was_tagged")
    for manifest, version, said in (
        (SHARED, "1.0.0", "is behind the newest git tag 'v1.2.3'"),
        (INHERITING, "2.0.0", "never tagged and never published"),
        (SHARED, "2.0", "does not follow semver"),
    ):
        repo = subject({"Cargo.toml": manifest.replace("1.2.3", version)}, tag="v1.2.3")
        repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
        repo.fails("test_cargo_toml", said, args=judged)
    subject({"Cargo.toml": INHERITING}, tag="v1.2.3").passes("test_cargo_toml", "3 passed", args=judged)


def test_the_config_has_to_name_the_table_with_the_version(subject: Callable[..., Subject]) -> None:
    """The other table is rejected (#203)."""
    package, workspace = (
        SOUND_BUMPVERSION.replace("\\[package\\]", table) for table in ("\\[package\\]", "\\[workspace\\.package\\]")
    )
    for manifest, right, wrong, table in (
        (SHARED, workspace, package, "workspace.package"),
        (INHERITING, workspace, package, "workspace.package"),
        (OWN, package, workspace, "package"),
    ):
        repo = subject({"Cargo.toml": manifest, ".bumpversion.toml": right})
        repo.passes("test_cargo_toml", args=("-k", "anchored"))
        repo.write({".bumpversion.toml": wrong})
        repo.fails("test_cargo_toml", f"does not mention the [{table}] table", args=("-k", "anchored"))
