"""Tests for ``_settings``: what a project may write, and what it is told when that is wrong."""

from __future__ import annotations

from pathlib import Path

import pytest

from pytest_rhiza._settings import KNOWN, read_settings

DEFAULTS = {name: setting.default for name, setting in KNOWN.items()}


def _read(root: Path, text: str) -> object:
    """Return the settings of a project with this ``pyproject.toml``."""
    (root / "pyproject.toml").write_text(text, encoding="utf-8")
    return read_settings(root)


@pytest.mark.parametrize("text", ["", "[tool.other]\nx = 1\n", "tool = 1\n", "[tool.pytest-rhiza]\n"])
def test_without_settings_the_defaults_count(tmp_path: Path, text: str) -> None:
    """However little is there."""
    assert _read(tmp_path, text) == DEFAULTS


def test_a_project_without_a_manifest_has_the_defaults(tmp_path: Path) -> None:
    """A Rust or Go project, for example."""
    assert read_settings(tmp_path) == DEFAULTS


def test_a_setting_is_returned_as_written(tmp_path: Path) -> None:
    """The order of the layers is their meaning."""
    text = '[tool.pytest-rhiza]\nimport-layers = [["b", "a"], ["c"]]\nmax-function-lines = 5\n'

    assert _read(tmp_path, text) == {**DEFAULTS, "import-layers": [["b", "a"], ["c"]], "max-function-lines": 5}


def test_the_defaults_are_valid_settings() -> None:
    """And documented with the same values."""
    readme = (Path(__file__).resolve().parents[2] / "README.md").read_text(encoding="utf-8")

    assert all(setting.accepts(setting.default) for setting in KNOWN.values())
    for name, setting in KNOWN.items():
        assert f"| `{name}` | {setting.default or 'nothing'} |" in readme


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("[tool.pytest-rhiza]\nimport-layer = []\n", "'import-layer' is not a setting. Known: import-layers"),
        ('[tool.pytest-rhiza]\nimport-layers = ["a"]\n', "'import-layers' has to be a list of layers, lowest first"),
        ("[tool.pytest-rhiza]\nimport-layers = [[1]]\n", "'import-layers' has to be a list of layers, lowest first"),
        ("[tool.pytest-rhiza]\nmax-function-lines = 0\n", "'max-function-lines' has to be a whole number above zero"),
        ('[tool.pytest-rhiza]\npublic-api = "../a.txt"\n', "'public-api' has to be a file, relative to the repository"),
        ('[tool.pytest-rhiza]\ntests-may-skip = "a"\n', "'tests-may-skip' has to be a list of tests, files or folders"),
        ("[tool.pytest-rhiza]\nx = 1\ny = 2\n", "'x' is not a setting; 'y' is not a setting"),
        ("[tool]\npytest-rhiza = 1\n", "tool.pytest-rhiza in pyproject.toml has to be a table"),
        ("[tool.pytest-rhiza\n", "pyproject.toml is not valid TOML"),
    ],
)
def test_a_wrong_setting_fails_by_name(tmp_path: Path, text: str, said: str) -> None:
    """Ignored, a typo would switch the rule off under a green run."""
    with pytest.raises(pytest.fail.Exception) as failure:
        _read(tmp_path, text)

    assert said in str(failure.value)
