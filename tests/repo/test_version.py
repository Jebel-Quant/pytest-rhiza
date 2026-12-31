"""This package's version is written in three places, and a release has to change them all.

``__version__`` was three releases behind once (#12), and the v0.5.0 tag has a ``uv.lock`` that says
0.4.1. So the places are compared, and so is the config that keeps them equal: without its entry,
the difference would only show after the next release.
"""

from __future__ import annotations

import subprocess  # nosec B404
import tomllib
from pathlib import Path

import pytest

import pytest_rhiza
from pytest_rhiza._process import GIT

ROOT = Path(__file__).resolve().parents[2]


def _committed(path: str) -> str:
    """Return a file as it is committed: ``uv run`` repairs the lockfile on disk before a test can read it."""
    shown = subprocess.run([GIT, "show", f"HEAD:{path}"], cwd=ROOT, capture_output=True, encoding="utf-8", check=False)
    if shown.returncode != 0:
        pytest.skip("no committed tree to read — git could not answer")
    return shown.stdout


def test_dunder_version_matches_pyproject() -> None:
    """As they are on disk."""
    manifest = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert pytest_rhiza.__version__ == manifest["project"]["version"]


def test_the_committed_uv_lock_matches_the_committed_pyproject() -> None:
    """Both as committed, so that an edit in progress is no difference."""
    packages = tomllib.loads(_committed("uv.lock"))["package"]
    locked = [package["version"] for package in packages if package["name"] == "pytest-rhiza"]

    assert locked == [tomllib.loads(_committed("pyproject.toml"))["project"]["version"]]


@pytest.mark.parametrize(
    ("filename", "anchor"), [("src/pytest_rhiza/__init__.py", "__version__"), ("uv.lock", "pytest-rhiza")]
)
def test_a_release_rewrites_the_other_places(filename: str, anchor: str) -> None:
    """And only there: a bare number would change any other package in the lockfile that has the same one."""
    manifest = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    entries = [entry for entry in manifest["tool"]["bumpversion"]["files"] if entry["filename"] == filename]

    assert entries
    assert all(anchor in entry["search"] for entry in entries)
