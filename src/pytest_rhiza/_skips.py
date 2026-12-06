"""The two kinds of skip, and the switch that makes one of them fail (#133).

A check skips for one of two reasons, and they mean opposite things:

* **Not applicable** — the subject has nothing for the assertion to judge, and nothing was
  missed: a Cargo member whose version is inherited from its workspace, a dynamic
  ``[project].version``, an optional table the project does not declare, or a missing
  manifest that a sibling existence test already reports. These stay skips, always.
  They are raised with a plain ``pytest.skip``.
* **Unmeasured** — the check *could* have judged the subject but its inputs were not
  there: no tags, a shallow clone, no doctest folder, no working ``bash -n``. A green
  run then says nothing, which is the #34 failure mode. These are raised with
  :func:`unmeasured`, and fail under ``--rhiza-strict``.

A plain ``pytest.skip`` therefore means "not applicable". The default is the lenient one
on purpose: a consumer upgrading pytest-rhiza without turning strict mode on sees no
change, and a check that newly reports *unmeasured* has to say so at its own call site,
where the reason is written and reviewed.

The marker is the ``unmeasured:`` prefix on the reason, checked on an exception that is
``pytest.skip.Exception``. A subclass of that exception would be tidier, but pytest
exposes the class only as that attribute — ``mypy --strict`` rejects it as a base — and
the alternative is importing ``_pytest.outcomes``, a private module, into a package every
rhiza-managed repo installs. The prefix is public API on both ends, and it doubles as the
label a reader of a ``-rs`` summary needs to tell the two kinds apart without strict mode
on.

Strict mode is read from ``--rhiza-strict`` or from ``RHIZA_STRICT``. The variable exists
for runners that build the pytest command line themselves and cannot be handed a flag.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import NoReturn

import pytest

STRICT_ENV = "RHIZA_STRICT"
"""Environment variable that turns strict mode on, for runners that cannot add a flag."""

PREFIX = "unmeasured: "
"""What every unmeasured skip's reason starts with, and what the report hook looks for."""

_TRUTHY = frozenset({"1", "true", "yes", "on"})


def unmeasured(reason: str) -> NoReturn:
    """Skip the current check as *unmeasured*: it could not judge the subject.

    Under ``--rhiza-strict`` the plugin turns this into a failure; without it, it is an
    ordinary skip whose reason starts ``unmeasured:``.

    Args:
        reason: Why nothing could be measured. Prefixed with ``unmeasured:``.

    Raises:
        pytest.skip.Exception: Always — it is an ordinary skip, so pytest and anything
            catching skips treat it as one.

    Examples:
        >>> try:
        ...     unmeasured("no tags")
        ... except pytest.skip.Exception as skip:
        ...     is_unmeasured(skip)
        True
    """
    pytest.skip(f"{PREFIX}{reason}")


def is_unmeasured(error: BaseException) -> bool:
    """Return whether ``error`` is a skip raised by :func:`unmeasured`.

    Args:
        error: The exception a test phase ended with.

    Returns:
        True only for a skip whose reason carries the ``unmeasured:`` prefix.

    Examples:
        A plain skip is *not applicable*, and never counts:

        >>> try:
        ...     pytest.skip("[project.urls] not present")
        ... except pytest.skip.Exception as skip:
        ...     is_unmeasured(skip)
        False

        Nor does another exception that happens to carry the words:

        >>> is_unmeasured(RuntimeError("unmeasured: no tags"))
        False
    """
    return isinstance(error, pytest.skip.Exception) and str(error).startswith(PREFIX)


def flag_set(environ: Mapping[str, str], name: str) -> bool:
    """Return whether the environment variable ``name`` holds a truthy value.

    One parser for every on/off switch this package reads from the environment
    (``RHIZA_STRICT``, ``RHIZA_RELEASE_FLOW``), so they cannot disagree about what "on"
    means.

    Args:
        environ: The process environment.
        name: The variable to read.

    Returns:
        True for ``1``, ``true``, ``yes`` or ``on``, case-insensitively and with
        surrounding whitespace ignored; False for anything else, including unset.

    Examples:
        >>> flag_set({"X": " On "}, "X")
        True
        >>> flag_set({"X": "0"}, "X")
        False
        >>> flag_set({}, "X")
        False
    """
    return environ.get(name, "").strip().lower() in _TRUTHY


def strict_requested(option: bool, environ: Mapping[str, str]) -> bool:
    """Return whether strict mode is on, from the flag or the environment.

    Args:
        option: The ``--rhiza-strict`` value.
        environ: The process environment.

    Returns:
        True when the flag is set, or when ``RHIZA_STRICT`` holds a truthy value.

    Examples:
        The flag alone is enough:

        >>> strict_requested(True, {})
        True

        So is the variable, case-insensitively, with surrounding whitespace ignored:

        >>> strict_requested(False, {"RHIZA_STRICT": " True "})
        True

        Anything else is off — including ``0`` and an empty value, so a runner exporting
        an unset variable as empty does not switch strict mode on by accident:

        >>> strict_requested(False, {"RHIZA_STRICT": "0"})
        False
        >>> strict_requested(False, {"RHIZA_STRICT": ""})
        False
        >>> strict_requested(False, {})
        False
    """
    return option or flag_set(environ, STRICT_ENV)
