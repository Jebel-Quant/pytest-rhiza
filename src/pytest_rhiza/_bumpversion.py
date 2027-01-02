"""Where bump-my-version finds its config, and who owns the commit and the tag.

bump-my-version searches four files. If none has a config it does not fail but falls back to
``git describe``, so a release can be cut at a version that already exists (#1453).
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from pathlib import Path

import pytest

from pytest_rhiza._skips import flag_set
from pytest_rhiza._toml import TomlTable

# The only filenames bump-my-version auto-discovers (#1453).
DISCOVERABLE_CONFIGS = (".bumpversion.toml", ".bumpversion.cfg", "setup.cfg", "pyproject.toml")

# The path older template versions shipped a config to. It is never auto-discovered, so a
# leftover copy looks like configuration while doing nothing.
LEGACY_CONFIG = Path(".rhiza") / ".cfg.toml"


def has_bumpversion_section(path: Path) -> bool:
    """Report whether a config file carries a bumpversion section at all.

    Args:
        path: Candidate config file; a missing or malformed file counts as absent.

    Returns:
        True when the file declares ``[tool.bumpversion]`` (TOML) or ``[bumpversion]``
        (INI). ``.bumpversion.toml`` nests the table under ``[tool]`` just as
        pyproject.toml does.

    Examples:
        >>> import tempfile
        >>> root = Path(tempfile.mkdtemp())
        >>> _ = (root / "pyproject.toml").write_text("[tool.bumpversion]")
        >>> has_bumpversion_section(root / "pyproject.toml")
        True

        A file that exists but declares no section is False, not an error:

        >>> _ = (root / "setup.cfg").write_text("[metadata]")
        >>> has_bumpversion_section(root / "setup.cfg")
        False

        So is a file that is not there at all — the caller asks about candidates:

        >>> has_bumpversion_section(root / ".bumpversion.toml")
        False

        And so is malformed TOML. "We could not read a section out of this" is the same
        answer as "there is none", and the config gate reports the absence rather than
        raising here:

        >>> _ = (root / ".bumpversion.toml").write_text("[tool.bumpversion")
        >>> has_bumpversion_section(root / ".bumpversion.toml")
        False

        Note the ``.cfg`` case above takes the containment branch, not the TOML parser —
        an INI file is never handed to ``tomllib``.
    """
    if not path.is_file():
        return False
    if path.suffix == ".cfg":
        return "[bumpversion]" in path.read_text(encoding="utf-8")
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError:
        return False
    return isinstance(data.get("tool", {}).get("bumpversion"), dict)


def discovered_configs(root: Path) -> list[str]:
    """Return the discoverable config filenames that declare a bumpversion section.

    Args:
        root: The repository root.

    Returns:
        The matching names from :data:`DISCOVERABLE_CONFIGS`, in search order.

    Examples:
        >>> import tempfile
        >>> root = Path(tempfile.mkdtemp())
        >>> discovered_configs(root)
        []

        Search order, not filesystem order — ``.bumpversion.toml`` is what
        bump-my-version reads first, so it leads the list however it was written:

        >>> _ = (root / "pyproject.toml").write_text("[tool.bumpversion]")
        >>> _ = (root / ".bumpversion.toml").write_text("[tool.bumpversion]")
        >>> discovered_configs(root)
        ['.bumpversion.toml', 'pyproject.toml']

        Two entries is the finding, not the goal: the second is a version location
        nobody maintains. :func:`shadowing_configs` is what names it.
    """
    return [name for name in DISCOVERABLE_CONFIGS if has_bumpversion_section(root / name)]


def shadowing_configs(root: Path, winner: str) -> list[str]:
    """Return the configs that declare a section besides the one meant to win.

    Args:
        root: The repository root.
        winner: The filename that is supposed to be the config in use.

    Returns:
        Every other discoverable config that also declares a section. Whether those
        shadow the winner or are shadowed *by* it depends on search order — either way
        the second config is a version location nobody is maintaining.

    Examples:
        >>> import tempfile
        >>> root = Path(tempfile.mkdtemp())
        >>> _ = (root / ".bumpversion.toml").write_text("[tool.bumpversion]")
        >>> shadowing_configs(root, ".bumpversion.toml")
        []

        A second section anywhere discoverable is reported, whichever way round the
        search order puts them:

        >>> _ = (root / "pyproject.toml").write_text("[tool.bumpversion]")
        >>> shadowing_configs(root, ".bumpversion.toml")
        ['pyproject.toml']

        The winner need not exist for the question to be worth asking — a repo with only
        the *wrong* config is exactly the case the gate is for:

        >>> shadowing_configs(root, "setup.cfg")
        ['.bumpversion.toml', 'pyproject.toml']
    """
    return [name for name in DISCOVERABLE_CONFIGS if name != winner and has_bumpversion_section(root / name)]


def legacy_config_hint(root: Path) -> str:
    """Return an extra sentence when a never-discovered ``.rhiza/.cfg.toml`` is present.

    Args:
        root: The repository root.

    Returns:
        The hint, with a leading space so it appends to a message, or ``""`` when the
        leftover file is absent.

    Examples:
        >>> import tempfile
        >>> root = Path(tempfile.mkdtemp())
        >>> legacy_config_hint(root)
        ''

        Present, and the caller gets a sentence it can concatenate — note the leading
        space, which is why this returns text rather than a bool:

        >>> _ = (root / ".rhiza").mkdir()
        >>> _ = (root / ".rhiza" / ".cfg.toml").write_text("[tool.bumpversion]")
        >>> legacy_config_hint(root).startswith(" A leftover")
        True
    """
    if not (root / LEGACY_CONFIG).is_file():
        return ""
    return (
        " A leftover .rhiza/.cfg.toml is present: that path is never auto-discovered "
        "(it predates the fix for issue #1453) and can be deleted."
    )


RHIZA_POINTER = Path(".rhiza") / "template.yml"
"""The file every rhiza-managed repository carries, at every template version and in every
language. Its presence declares the rhiza release workflow (#144)."""

RELEASE_FLOW_ENV = "RHIZA_RELEASE_FLOW"
"""Declares the rhiza release workflow for a repository that releases with
``/rhiza:release`` without being rhiza-managed, and so has no :data:`RHIZA_POINTER`."""


def declares_rhiza_release_flow(root: Path, environ: Mapping[str, str]) -> bool:
    """Return whether ``root`` declares that it releases with ``/rhiza:release``.

    The commit-and-tag rule below is a fact about that workflow, not about bumpversion: a
    repository that uses bump-my-version the ordinary way lets it commit and tag. So the
    rule applies only where the workflow is *declared* (#144) — by the rhiza pointer, or
    by :data:`RELEASE_FLOW_ENV` — and never inferred from the config it is judging, which
    would let a repository opt out by breaking the rule.

    Args:
        root: Repository root.
        environ: The process environment.

    Returns:
        True when :data:`RHIZA_POINTER` exists under ``root`` or the variable is truthy.

    Examples:
        >>> import tempfile
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     repo = Path(tmp)
        ...     before = declares_rhiza_release_flow(repo, {})
        ...     by_variable = declares_rhiza_release_flow(repo, {"RHIZA_RELEASE_FLOW": "1"})
        ...     (repo / ".rhiza").mkdir()
        ...     _ = (repo / ".rhiza" / "template.yml").write_text("template: x")
        ...     by_pointer = declares_rhiza_release_flow(repo, {})
        >>> before, by_variable, by_pointer
        (False, True, True)
    """
    return (root / RHIZA_POINTER).is_file() or flag_set(environ, RELEASE_FLOW_ENV)


def require_rhiza_release_flow(root: Path) -> None:
    """Skip the calling check unless ``root`` declares the rhiza release workflow.

    A *not applicable* skip, never an unmeasured one: a repository that does not release
    with ``/rhiza:release`` has nothing for the rule to judge, and ``--rhiza-strict`` must
    leave it alone.

    Args:
        root: Repository root.
    """
    if not declares_rhiza_release_flow(root, os.environ):
        pytest.skip(
            f"the rhiza release workflow is not declared (no {RHIZA_POINTER.as_posix()}, "
            f"{RELEASE_FLOW_ENV} unset) — bumpversion may commit and tag"
        )


def assert_release_flow_owns_the_commit_and_the_tag(table: TomlTable) -> None:
    """Assert the config leaves committing and tagging to ``/rhiza:release``.

    Args:
        table: A parsed ``[tool.bumpversion]`` table.
    """
    for key in ("commit", "tag"):
        assert table.get(key, False) is False, (
            f"[tool.bumpversion].{key} must be false: the release flow commits and tags "
            f"itself so the changelog lands in the bump commit, and a bare "
            f"`bump-my-version bump` would otherwise add a second commit and a duplicate tag"
        )
