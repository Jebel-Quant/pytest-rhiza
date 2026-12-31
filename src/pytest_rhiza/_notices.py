"""Warnings the checks give on purpose, which no project's settings may turn into a failure.

A check warns where something is worth saying but is no failure: a file the project chose to
leave out, a folder that does not exist beside ones that do. Under ``filterwarnings = error``
each of those was raised as an exception and failed the check (#224).

They have one category, so a project can silence them by name.
"""

from __future__ import annotations

import warnings


class RhizaWarning(UserWarning):
    """Something a check has to say that is not a failure."""


def notice(message: str) -> None:
    """Warn with ``message``, without ever raising it.

    The project's filters are asked first, so one that ignores the warning still does. Only
    a filter that raises it is overruled, for this one message.

    Args:
        message: What to say.

    Examples:
        >>> with warnings.catch_warnings(record=True) as given:
        ...     warnings.simplefilter("error")
        ...     notice("one file was left out")
        >>> [str(warning.message) for warning in given]
        ['one file was left out']
    """
    try:
        warnings.warn(message, RhizaWarning, stacklevel=3)  # noqa: TID251 - the one place
    except RhizaWarning:
        with warnings.catch_warnings():
            warnings.simplefilter("always", RhizaWarning)
            warnings.warn(message, RhizaWarning, stacklevel=3)  # noqa: TID251 - the one place
