"""The message of a check that found places: one text for pytest, and its parts for the command.

Pytest prints a failure as one text. The ``pytest-rhiza`` command prints each place on a line of
its own, with the advice below. Taking the text apart again would be guesswork, so it keeps both.
"""

from __future__ import annotations


class Places(str):
    """An assertion's message that remembers the places it lists.

    A string, so that the check keeps a plain ``assert`` and pytest shows what it always did.
    """

    __slots__ = ("advice", "headline", "places")

    headline: str
    places: list[str]
    advice: str

    def __new__(cls, before: str, places: list[str], after: str, *, separator: str = ", ") -> Places:
        """Build the message.

        Args:
            before: What the places are, up to the first one.
            places: The places, usually as ``file:line``.
            after: What follows the last one: why it matters, and what to do.
            separator: What stands between two places.

        Returns:
            The message.

        Examples:
            >>> found = Places("2 cycles: ", ["a -> b", "c -> d"], ". Split them.", separator="; ")
            >>> print(found)
            2 cycles: a -> b; c -> d. Split them.
            >>> found.headline, found.places, found.advice
            ('2 cycles', ['a -> b', 'c -> d'], 'Split them.')
        """
        text = super().__new__(cls, f"{before}{separator.join(places)}{after}")
        text.headline = before.strip(" :")
        text.places = places
        text.advice = after.lstrip(".: ")
        return text
