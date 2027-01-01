"""Test that a Python project's public API is the one it has on record.

Renaming a function or a parameter breaks the code of everybody who uses it, and no test of the
project's own notices, since they are changed along. With the API on record, the change shows up
as a line in the pull request.

The idea comes from ``moFinOpt``, which recorded its own API this way. Collected by name:
``pytest --pyargs pytest_rhiza.checks.test_public_api``.

It imports the project's modules, like :mod:`pytest_rhiza.checks.test_docstrings`, except for
the private ones. The record is a text file, named by ``public-api`` in ``[tool.pytest-rhiza]``.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from pytest_rhiza._discovery import iter_doctest_modules
from pytest_rhiza._public_api import public_api
from pytest_rhiza._settings import read_settings
from pytest_rhiza._skips import flag_set, strict_requested, unmeasured
from pytest_rhiza._source_folder import excluded_files
from pytest_rhiza._sources import source_folders

UPDATE_ENV = "RHIZA_UPDATE_API"
"""Environment variable that rewrites the record instead of comparing with it."""

ADVICE = f"If that is intended, run the check once with {UPDATE_ENV}=1 and commit the record."


def _private_files(folders: list[Path]) -> frozenset[Path]:
    """Return the files with a private name, or in a folder with one. ``__init__.py`` is not."""
    return frozenset(
        path
        for folder in folders
        for path in folder.rglob("*.py")
        if any(part.startswith("_") and part != "__init__.py" for part in path.relative_to(folder).parts)
    )


def _current(root: Path, logger: logging.Logger, monkeypatch: pytest.MonkeyPatch, *, strict: bool) -> list[str]:
    """Return the public API as it is in the code."""
    folders = source_folders(root, strict=strict)
    if not folders:
        unmeasured("no source folder found")
    left_out = _private_files(folders) | excluded_files(root, folders)[0]
    broken: list[tuple[str, str]] = []
    uninstalled: list[tuple[str, str]] = []
    api = public_api(iter_doctest_modules(logger, monkeypatch, folders, broken, uninstalled, left_out))
    assert not broken, f"cannot be imported: {'; '.join(f'{name} ({error})' for name, error in broken)}."
    if uninstalled:
        unmeasured(f"third-party import missing: {'; '.join(f'{name} ({error})' for name, error in uninstalled)}")
    return api


def test_the_public_api_is_as_recorded(
    root: Path, logger: logging.Logger, monkeypatch: pytest.MonkeyPatch, pytestconfig: pytest.Config
) -> None:
    """Every name, parameter and default."""
    strict = strict_requested(bool(pytestconfig.getoption("rhiza_strict")), os.environ)
    current = _current(root, logger, monkeypatch, strict=strict)
    name = str(read_settings(root)["public-api"])
    record = root / name
    if flag_set(os.environ, UPDATE_ENV):
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text("".join(f"{line}\n" for line in current), encoding="utf-8", newline="\n")
    if not record.is_file():
        unmeasured(f"no public API on record in {name}; run the check once with {UPDATE_ENV}=1 to write it")
    recorded = record.read_text(encoding="utf-8").splitlines()
    removed = [line for line in recorded if line not in current]
    added = [line for line in current if line not in recorded]
    assert not removed, (
        f"{len(removed)} public name(s) in {name} removed or changed, which can break users' code: "
        f"{', '.join(removed)}. Now new: {', '.join(added) or 'nothing'}. {ADVICE}"
    )
    assert not added, f"{len(added)} public name(s) not in {name}: {', '.join(added)}. {ADVICE}"
