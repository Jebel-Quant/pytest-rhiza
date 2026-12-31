"""Tests for ``checks/test_go_module.py``: a Go module has no manifest, so its version is a constant."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from conftest import RHIZA_MANAGED, Subject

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


def test_a_sound_module_passes(subject: Callable[..., Subject]) -> None:
    """Also with a pre-release, and while a release is in flight (#62)."""
    subject(go_module("1.2.3-rc.1"), tag="v1.2.3-rc.1").passes("test_go_module", "13 passed")
    subject(go_module("9.9.9"), tag="v1.2.3").passes("test_go_module", "cannot name the default branch")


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
            {"go.mod": "", VERSION_GO: 'var Version = "1.2.3"\n', ".bumpversion.toml": "[tool.bumpversion]\n"},
            [
                "declares no `module` directive",
                "declares no `go` directive",
                "declares no `const Version",
                f"entry targets {VERSION_GO}",
                "no version.go entry",
            ],
        ),
        (
            go_module("1.2", **{"go.mod": "module example.com/demo\n\ngo 1.22\n"}),
            ["which requires 1.23 or newer", "does not match the shape .bumpversion.toml parses"],
        ),
        (
            go_module("1.1.0", **{".bumpversion.toml": GO_CONFIG.replace("const Version = ", "")}),
            ["would report a version older than the one that can be fetched", "is not anchored to the declaration"],
        ),
    ],
    ids=["nothing-there", "nothing-declared", "too-old", "behind-and-unanchored"],
)
def test_what_is_wrong_is_reported(subject: Callable[..., Subject], files: dict[str, str], said: list[str]) -> None:
    """All of it at once."""
    subject(files, tag="v1.2.3").fails("test_go_module", *said)
