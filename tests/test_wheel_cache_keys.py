"""uv must rebuild this package whenever a file the wheel ships changes (#148).

The ``wheel`` gate installs this package with ``uv run --isolated --no-project
--refresh-package pytest-rhiza --with .`` so the checks run from the built distribution, as
a consumer gets them (#136). uv decides whether a cached build of a local path is still
fresh from its *cache keys*, which default to ``pyproject.toml`` alone. A change under
``src/`` with the version unchanged therefore reused the old wheel: on #147 the gate
reported ``32 passed`` while importing a pytest-rhiza that lacked the function the branch
added. ``--refresh-package`` revalidates against the same keys, so it could not catch this.

``[tool.uv] cache-keys`` now names the source tree. This module pins the property that
matters, rather than the exact list: every file the wheel ships is covered by some key, and
``pyproject.toml`` stays one of them. Declaring ``cache-keys`` *replaces* the default, so
leaving it out would stop a dependency or version edit from triggering a rebuild.

The globs are expanded against the real tree with :meth:`pathlib.Path.glob`, which
supports ``**``, the way uv expands them. A key that matches nothing a shipped file needs
fails here rather than quietly re-opening #148.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = ROOT / "pyproject.toml"


def _manifest() -> dict[str, object]:
    """Return the parsed ``pyproject.toml``."""
    with PYPROJECT.open("rb") as handle:
        return tomllib.load(handle)


def _cache_key_files() -> list[str]:
    """Return the ``file`` globs from ``[tool.uv] cache-keys``, in declared order."""
    tool = _manifest().get("tool", {})
    assert isinstance(tool, dict)
    keys = tool.get("uv", {}).get("cache-keys", [])
    return [key["file"] for key in keys if isinstance(key, dict) and "file" in key]


def _shipped_files() -> set[Path]:
    """Return every file under the directories the wheel ships."""
    tool = _manifest()["tool"]
    assert isinstance(tool, dict)
    packages = tool["hatch"]["build"]["targets"]["wheel"]["packages"]
    return {
        path
        for package in packages
        for path in (ROOT / package).rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }


def test_pyproject_stays_a_cache_key() -> None:
    """Declaring ``cache-keys`` replaces uv's default, so the manifest must be re-listed."""
    assert "pyproject.toml" in _cache_key_files()


def test_every_shipped_file_is_covered_by_a_cache_key() -> None:
    """A shipped file no key covers can change without uv rebuilding the wheel."""
    covered = {path for pattern in _cache_key_files() for path in ROOT.glob(pattern) if path.is_file()}
    uncovered = sorted(path.relative_to(ROOT).as_posix() for path in _shipped_files() - covered)
    assert not uncovered, (
        f"No [tool.uv] cache-keys glob covers {uncovered}. A change to these would reuse a "
        f"stale cached wheel in the `wheel` gate (#148); add a key that matches them."
    )


def test_the_check_itself_can_fail() -> None:
    """The coverage test is only worth anything if a missing key is noticed."""
    shipped = _shipped_files()
    assert shipped, "the wheel ships nothing, so the coverage test would pass vacuously"
    covered_by_manifest_only = {path for path in ROOT.glob("pyproject.toml") if path.is_file()}
    assert shipped - covered_by_manifest_only, "uv's default key alone must leave files uncovered"
