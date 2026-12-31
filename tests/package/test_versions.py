"""Tests for ``_versions``, and for finding the bump-my-version config."""

from __future__ import annotations

from pathlib import Path

import pytest

from pytest_rhiza._bumpversion import bumpversion_table, has_bumpversion_section
from pytest_rhiza._versions import assert_declared_version_not_behind_tag

CONTEXT = {"location": "[project].version in pyproject.toml", "consequence": "the next release would misfire."}


def test_ahead_of_the_tag_or_equal_is_fine() -> None:
    """A release in flight, and the time between two. ``0.10.0`` is newer than ``0.9.0``."""
    for tag, declared in (("v0.2.2", "0.3.0"), ("v0.3.0", "0.3.0"), ("v0.9.0", "0.10.0")):
        assert_declared_version_not_behind_tag(tag, declared, **CONTEXT)


def test_behind_the_tag_is_reported() -> None:
    """With both versions, the place, and what would happen."""
    with pytest.raises(AssertionError, match="is behind the newest git tag") as failure:
        assert_declared_version_not_behind_tag("v0.10.0", "0.9.0", **CONTEXT)

    assert all(text in str(failure.value) for text in ("'0.9.0'", "'v0.10.0'", *CONTEXT.values()))


def test_unparseable_versions_fail_as_assertions() -> None:
    """An ``InvalidVersion`` would read as an error in the check."""
    for tag, declared in (("v-not-a-version", "0.3.0"), ("v0.3.0", "not-a-version")):
        with pytest.raises(AssertionError, match="not a valid version"):
            assert_declared_version_not_behind_tag(tag, declared, **CONTEXT)


def test_only_a_table_is_a_bumpversion_config(tmp_path: Path) -> None:
    """The two functions agree on that."""
    path = tmp_path / "pyproject.toml"
    cases: dict[str, dict[str, object]] = {
        "[tool.bumpversion]\ncommit = false\n": {"commit": False},
        '[project]\nname = "x"\n': {},
        '[tool]\nbumpversion = "yes"\n': {},
    }

    for body, table in cases.items():
        path.write_text(body, encoding="utf-8")
        assert bumpversion_table(path) == table
        assert has_bumpversion_section(path) is bool(table)
