"""What this package ships, and what its README tells people to copy.

The version is written in three places, and a release has to change them all.

``__version__`` was three releases behind once (#12), and the v0.5.0 tag has a ``uv.lock`` that says
0.4.1. So the places are compared, and so is the config that keeps them equal: without its entry,
the difference would only show after the next release.
"""

from __future__ import annotations

import re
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


def test_a_release_rewrites_the_other_places() -> None:
    """And only there: a bare number would change any other package in the lockfile that has the same one."""
    manifest = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    files = manifest["tool"]["bumpversion"]["files"]

    for filename, anchor in (("src/pytest_rhiza/__init__.py", "__version__"), ("uv.lock", "pytest-rhiza")):
        searches = [entry["search"] for entry in files if entry["filename"] == filename]
        assert searches, filename
        assert all(anchor in search for search in searches), filename


def test_the_type_marker_is_in_a_folder_that_the_wheel_ships() -> None:
    """Without ``py.typed`` a consumer's type checker ignores every annotation here (#73)."""
    manifest = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    packages = manifest["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"]

    assert any((ROOT / package / "py.typed").is_file() for package in packages), packages


def test_every_shipped_file_is_covered_by_a_cache_key() -> None:
    """Or uv keeps an old wheel, which the ``wheel`` gate (#136) then tests (#147, #148)."""
    tool = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]
    packages = tool["hatch"]["build"]["targets"]["wheel"]["packages"]
    files = {path for package in packages for path in (ROOT / package).rglob("*") if path.is_file()}
    shipped = {path for path in files if "__pycache__" not in path.parts}
    covered = {path for key in tool["uv"]["cache-keys"] for path in ROOT.glob(key["file"])}

    assert shipped, "the wheel ships nothing"
    assert not {*shipped, ROOT / "pyproject.toml"} - covered


def test_the_readme_example_can_be_copied() -> None:
    """It is valid TOML (#59), and names no version, which nothing would keep up to date (#17)."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    fences = re.findall(r"```toml[^\n]*\n(.*?)```", readme, re.DOTALL)
    tables = [tomllib.loads(fence).get("tool", {}).get("rhiza-task") for fence in fences]
    [table] = [table for table in tables if table]

    assert isinstance(table["layers"], list)
    assert re.fullmatch(r"pytest-rhiza @ git\+https://\S+@<version>", table["pytest-rhiza"])
