"""Tests for ``checks/test_go_module.py``: a Go module has no manifest, so its version is a constant."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest
from conftest import RHIZA_MANAGED

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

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


@pytest.mark.parametrize(
    ("version", "tag", "said"),
    [
        ("1.2.3", "v1.2.3", "13 passed"),
        ("1.2.3-rc.1", "v1.2.3-rc.1", "13 passed"),
        ("9.9.9", "v1.2.3", "cannot name the default branch"),
    ],
    ids=["sound", "prerelease", "in-flight"],
)
def test_a_sound_module_passes(subject: Callable[..., Subject], version: str, tag: str, said: str) -> None:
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
def test_what_is_wrong_is_reported(subject: Callable[..., Subject], files: dict[str, str], said: list[str]) -> None:
    """All of it at once."""
    result = subject(files, tag="v1.2.3").run("test_go_module")

    assert result.returncode != 0
    assert all(text in result.stdout for text in said), result.stdout
