"""The ``py.typed`` marker, without which a consumer's type checker ignores every annotation here (#73).

Nothing in this repository would notice that it is gone.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_marker_is_in_a_folder_that_the_wheel_ships() -> None:
    """Each of the ``packages`` is shipped whole."""
    manifest = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    packages = manifest["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"]

    assert any((ROOT / package / "py.typed").is_file() for package in packages), packages
