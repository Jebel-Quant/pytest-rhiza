"""The ``[tool.rhiza-task]`` example in the README is what consumers copy, and nothing runs it.

So it has to be valid TOML (#59), and it names no version: nothing bumps a number written
there, and the first one was three releases old when it was noticed (#17).
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

README = Path(__file__).resolve().parents[2] / "README.md"


def test_the_example_can_be_copied() -> None:
    """Every ``toml`` fence parses, and exactly one shows the two settings."""
    fences = re.findall(r"```toml[^\n]*\n(.*?)```", README.read_text(encoding="utf-8"), re.DOTALL)
    tables = [tomllib.loads(fence).get("tool", {}).get("rhiza-task") for fence in fences]
    [table] = [table for table in tables if table]

    assert isinstance(table["layers"], list)
    assert re.fullmatch(r"pytest-rhiza @ git\+https://\S+@<version>", table["pytest-rhiza"])
