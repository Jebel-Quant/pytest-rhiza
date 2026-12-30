"""Which files of a project the rhiza template owns.

A project cannot fix a file it gets from the template: the next sync would undo the change.
So the checks that read a project's workflows and pages leave those files out (#236). They
are listed in ``.rhiza/template.lock``, which the sync writes. A project without that file
owns everything in it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from pytest_rhiza._notices import notice

LOCK = ".rhiza/template.lock"


def listed_files(lock: str) -> frozenset[str]:
    r"""Return the paths under ``files:`` in a lock file.

    Read by hand: the sync writes one plain path per line, and that is not worth a YAML
    parser in every project's test environment.

    Args:
        lock: The text of the lock file.

    Returns:
        The paths, relative to the repository root.

    Examples:
        >>> lock = "exclude:\n- a.yml\nfiles:\n- b.yml\n- 'c d.yml'\nstrategy: merge\n"
        >>> sorted(listed_files(lock))
        ['b.yml', 'c d.yml']
        >>> listed_files("files: []\n")
        frozenset()
    """
    found = re.search(r"^files:[ \t]*\n((?:[ \t]*- .*(?:\n|$))*)", lock, re.MULTILINE)
    entries = found[1].splitlines() if found else []
    return frozenset(entry.strip().removeprefix("- ").strip(" \"'") for entry in entries)


def own_files(root: Path, paths: Iterable[Path]) -> list[Path]:
    """Return the files the project itself owns, and warn about how many were left out.

    Args:
        root: Repository root.
        paths: Files below it.

    Returns:
        Those the template does not own, in the order given.
    """
    lock = root / LOCK
    listed = listed_files(lock.read_text(encoding="utf-8")) if lock.is_file() else frozenset()
    given = list(paths)
    own = [path for path in given if path.relative_to(root).as_posix() not in listed]
    if len(own) < len(given):
        notice(f"{len(given) - len(own)} of {len(given)} files not checked: {LOCK} says the template owns them")
    return own
