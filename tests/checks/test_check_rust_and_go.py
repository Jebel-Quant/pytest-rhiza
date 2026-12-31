"""Tests for the Rust and Go checks, which can only ever fail in somebody else's repository.

The rules on the release config are shared (#14), so Go has tests for its own part of them only.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest
from conftest import RHIZA_MANAGED

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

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
    result = subject(crate(), tag="v1.2.3").run("test_cargo_toml")

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"{TOTAL_CHECKS} passed" in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("files", "said"),
    [
        (
            # A config that cannot be parsed counts as none.
            {".bumpversion.toml": "not = = toml\n"},
            ["Cargo.toml not found at project root", "No bumpversion config was found"],
        ),
        (crate(**{"Cargo.toml": '[dependencies]\nserde = "1"\n'}), ["Cargo.toml is missing a [package] table"]),
        (
            {"Cargo.toml": "[package]\npublish = false\n", ".rhiza/.cfg.toml": "[tool.bumpversion]\n"},
            [
                *(f"missing required field '{field}'" for field in ("name", "version", "edition", "description")),
                "declares neither 'license' nor 'license-file'",
                "No bumpversion config was found",
                ".bumpversion.toml not found",
                "A leftover .rhiza/.cfg.toml is present",
            ],
        ),
        (
            crate(**{".bumpversion.toml": "[tool.bumpversion]\ncommit = false\ntag = false\n"}),
            ["no [[tool.bumpversion.files]] entry targets Cargo.toml", "no Cargo.toml entry"],
        ),
        (
            crate(**{".bumpversion.toml": SOUND_BUMPVERSION.replace("regex = true\n", "").replace(SEARCH, UNANCHORED)}),
            ["is not a regex"],
        ),
    ],
    ids=["no-manifest", "no-package", "no-fields", "no-files-entry", "no-regex"],
)
def test_what_is_missing_is_reported(subject: Callable[..., Subject], files: dict[str, str], said: list[str]) -> None:
    """All of it at once."""
    result = subject(files, tag="v1.2.3").run("test_cargo_toml")

    assert result.returncode != 0
    assert all(text in result.stdout for text in said), result.stdout


def test_every_wrong_value_is_reported(subject: Callable[..., Subject]) -> None:
    """The number of failures shows that each has its own."""
    manifest = SOUND_CARGO.replace('"demo"', '" "').replace("A demonstration crate", "  ").replace("1.2.3", "1.1.0", 1)
    config = (
        SOUND_BUMPVERSION.replace("allow_dirty = false", 'current_version = "1.2.3"')
        .replace("commit = false\ntag = false", "commit = true\ntag = true")
        .replace(SEARCH, UNANCHORED)
    )
    others = {"pyproject.toml": "[tool.bumpversion]\n", "setup.cfg": "[bumpversion]\ncurrent_version = 1.2.3\n"}
    repo = subject(crate(**{"Cargo.toml": manifest, ".bumpversion.toml": config}, **others), tag="v1.2.3")

    result = repo.run("test_cargo_toml")

    assert result.returncode != 0
    assert "7 failed" in result.stdout, result.stdout
    for said in (
        "[package].name must be a non-empty string",
        "[package].description must be a non-empty string",
        "bump-my-version derives the current version from the tag",
        "current_version is set in a file rhiza syncs",
        "must be false: the release flow commits and tags",
        "does not mention the [package] table",
        "also declares a bumpversion section",
        "'setup.cfg'",
    ):
        assert said in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("files", "tag", "said"),
    [
        # Its members have the versions.
        (crate(**{"Cargo.toml": '[workspace]\nmembers = ["crates/*"]\n'}), "v1.2.3", "virtual workspace manifest"),
        (
            crate(
                **{
                    "Cargo.toml": SOUND_CARGO.replace('version = "1.2.3"', "version.workspace = true", 1).replace(
                        'description = "A demonstration crate"', "description.workspace = true"
                    )
                }
            ),
            "v1.2.3",
            "inherited from the workspace",
        ),
        (crate(), None, "No version tags found"),
        # A release in flight (#62).
        (
            crate(**{"Cargo.toml": SOUND_CARGO.replace('"1.2.3"', '"9.9.9"', 1).replace("license", "license-file")}),
            "v1.2.3",
            "cannot name the default branch",
        ),
        # Nothing declares the rhiza release workflow (#144).
        (
            {
                "Cargo.toml": SOUND_CARGO,
                ".bumpversion.toml": SOUND_BUMPVERSION.replace("commit = false\ntag = false", "commit = true"),
            },
            "v1.2.3",
            "the rhiza release workflow is not declared",
        ),
    ],
    ids=["virtual-workspace", "inherited", "never-released", "in-flight-and-licence-file", "without-rhiza"],
)
def test_what_does_not_apply_is_skipped(
    subject: Callable[..., Subject], files: dict[str, str], tag: str | None, said: str
) -> None:
    """With the reason, and without a failure."""
    result = subject(files, tag=tag).run("test_cargo_toml", env={"RHIZA_RELEASE_FLOW": ""})

    assert result.returncode == 0, result.stdout + result.stderr
    assert said in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("version", "valid"),
    [
        ("1.2.3-canary.1", True),
        ("1.2.3-rc.1+build.5", True),
        ("1.2.3-1", True),
        ("1.2.3garbage", False),
        ("1.2.3.4", False),
        ("1.2", False),
    ],
)
def test_a_version_is_judged_whole(subject: Callable[..., Subject], version: str, valid: bool) -> None:
    """By Rust's rules, not only its start (#205)."""
    repo = subject({"Cargo.toml": f'[package]\nname = "demo"\nversion = "{version}"\n'}, tag="v1.2.2")

    result = repo.run("test_cargo_toml", args=("-k", "semver or behind"))

    assert (result.returncode == 0) is valid, result.stdout + result.stderr
    assert ("does not follow semver" in result.stdout) is not valid, result.stdout


class TestWorkspaces:
    """A version may be in ``[workspace.package]``, which is in this file too."""

    SHARED = '[workspace]\nmembers = []\n\n[workspace.package]\nversion = "1.2.3"\n'
    INHERITING = SHARED + '\n[package]\nname = "demo"\nversion.workspace = true\n'
    OWN = SHARED + '\n[package]\nname = "demo"\nversion = "1.2.3"\n'

    @pytest.mark.parametrize(
        ("manifest", "version", "said"),
        [
            (SHARED, "1.2.3", "3 passed"),
            (INHERITING, "1.2.3", "3 passed"),
            (SHARED, "1.0.0", "is behind the newest git tag 'v1.2.3'"),
            (INHERITING, "2.0.0", "never tagged and never published"),
            (SHARED, "2.0", "does not follow semver"),
        ],
    )
    def test_a_shared_version_is_judged(
        self, subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch, manifest: str, version: str, said: str
    ) -> None:
        """It is no reason to skip (#184)."""
        monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00+00:00")
        repo = subject({"Cargo.toml": manifest.replace("1.2.3", version)}, tag="v1.2.3")
        repo.git("update-ref", "refs/remotes/origin/main", "HEAD")

        result = repo.run("test_cargo_toml", args=("-k", "semver or behind or was_tagged"))

        assert (result.returncode == 0) is (said == "3 passed"), result.stdout + result.stderr
        assert said in result.stdout, result.stdout

    @pytest.mark.parametrize(
        ("manifest", "table"),
        [(SHARED, "workspace.package"), (INHERITING, "workspace.package"), (OWN, "package")],
        ids=["virtual", "inheriting", "own-version"],
    )
    def test_the_config_has_to_name_the_table_with_the_version(
        self, subject: Callable[..., Subject], manifest: str, table: str
    ) -> None:
        """The other table is rejected (#203)."""
        for anchored in ("package", "workspace.package"):
            config = SOUND_BUMPVERSION.replace("\\[package\\]", f"\\[{anchored.replace('.', chr(92) + '.')}\\]")
            repo = subject(crate(**{"Cargo.toml": manifest, ".bumpversion.toml": config}), tag="v1.2.3")

            result = repo.run("test_cargo_toml", args=("-k", "anchored"))

            assert (result.returncode == 0) is (anchored == table), result.stdout + result.stderr
            assert (f"does not mention the [{table}] table" in result.stdout) is (anchored != table), result.stdout


GO_CONFIG = """
[tool.bumpversion]
commit = false
tag = false

[[tool.bumpversion.files]]
filename = "internal/version/version.go"
search = 'const Version = "{current_version}"'
replace = 'const Version = "{new_version}"'
"""
VERSION_GO = "internal/version/version.go"


def go_module(version: str = "1.2.3", **changed: str) -> dict[str, str]:
    """Return a sound Go module with this version, and some files replaced or added."""
    return {
        "go.mod": "module example.com/demo\n\ngo 1.23\n",
        VERSION_GO: f'// Package version is at 1.2.3.\npackage version\n\nconst Version = "{version}"\n',
        ".bumpversion.toml": GO_CONFIG,
        **RHIZA_MANAGED,
        **changed,
    }


class TestGo:
    """``checks/test_go_module.py``: a Go module has no manifest, so its version is a constant."""

    @pytest.mark.parametrize(
        ("version", "tag", "said"),
        [
            ("1.2.3", "v1.2.3", "13 passed"),
            ("1.2.3-rc.1", "v1.2.3-rc.1", "13 passed"),
            ("9.9.9", "v1.2.3", "cannot name the default branch"),
            ("1.2.3", None, "No version tags found"),
        ],
        ids=["sound", "prerelease", "in-flight", "never-released"],
    )
    def test_a_sound_module_passes(
        self, subject: Callable[..., Subject], version: str, tag: str | None, said: str
    ) -> None:
        """Also while a release is in flight (#62)."""
        result = subject(go_module(version), tag=tag).run("test_go_module")

        assert result.returncode == 0, result.stdout + result.stderr
        assert said in result.stdout, result.stdout

    @pytest.mark.parametrize(
        ("files", "said"),
        [
            (
                {"README.md": "# Demo\n"},
                [
                    "go.mod not found at project root",
                    "is the only version location in a Go",
                    "No bumpversion config was found",
                    ".bumpversion.toml not found",
                ],
            ),
            (
                go_module(**{"go.mod": "", VERSION_GO: 'package version\n\nvar Version = "1.2.3"\n'}),
                ["declares no `module` directive", "declares no `go` directive", "declares no `const Version"],
            ),
            (
                go_module("1.2", **{"go.mod": "module example.com/demo\n\ngo 1.22\n"}),
                ["which requires 1.23 or newer", "does not match the shape .bumpversion.toml parses"],
            ),
            (
                go_module("1.1.0", **{".bumpversion.toml": GO_CONFIG.replace("const Version = ", "")}),
                ["would report a version older than the one that can be fetched", "is not anchored to the declaration"],
            ),
            (
                go_module(**{".bumpversion.toml": "[tool.bumpversion]\ncommit = false\ntag = false\n"}),
                [f"entry targets {VERSION_GO}", "no version.go entry"],
            ),
        ],
        ids=["nothing-there", "nothing-declared", "too-old", "behind-and-unanchored", "no-files-entry"],
    )
    def test_what_is_wrong_is_reported(
        self, subject: Callable[..., Subject], files: dict[str, str], said: list[str]
    ) -> None:
        """All of it at once."""
        result = subject(files, tag="v1.2.3").run("test_go_module")

        assert result.returncode != 0
        assert all(text in result.stdout for text in said), result.stdout
