"""uv must rebuild this package whenever a file that the wheel ships changes (#148).

Its default is to look at ``pyproject.toml`` only, so the ``wheel`` gate (#136) tested an old wheel (#147).
"""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_every_shipped_file_is_covered_by_a_cache_key() -> None:
    """And ``pyproject.toml`` as well, which naming other keys would leave out."""
    tool = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]
    packages = tool["hatch"]["build"]["targets"]["wheel"]["packages"]
    files = {path for package in packages for path in (ROOT / package).rglob("*") if path.is_file()}
    shipped = {path for path in files if "__pycache__" not in path.parts}
    covered = {path for key in tool["uv"]["cache-keys"] for path in ROOT.glob(key["file"])}

    assert shipped, "the wheel ships nothing"
    assert not {*shipped, ROOT / "pyproject.toml"} - covered
