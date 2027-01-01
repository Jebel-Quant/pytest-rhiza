"""Listing a project's public names, for :mod:`pytest_rhiza.checks.test_public_api`.

One line for each name a user of the package can write, with the parameters and defaults of what
can be called. Types are left out, since changing one breaks no call.

A line has to be the same on every run and every supported Python version, or the record would
fail with nothing changed. That is what most of the special cases here are for.
"""

from __future__ import annotations

import enum
import functools
import inspect
import re
from collections.abc import Iterable
from types import ModuleType
from typing import Any

_ADDRESS = re.compile(r" at 0x[0-9A-Fa-f]+")
_WINDOWS_PATH = re.compile(r"\bWindowsPath\(")

_STRING = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")
_FLAT = r"[^()\[\]{}<>]*"
_GROUP = re.compile(rf"\({_FLAT}\)|\[{_FLAT}\]|\{{{_FLAT}\}}|<{_FLAT}>")
"""Brackets of any kind with no others inside them."""
_HELD = re.compile("\0(\\d+)\0")

# From Python 3.14 on, annotations are evaluated when asked for, and one that is only imported
# for type checking would raise. 4 is annotationlib.Format.STRING, which evaluates none.
_UNEVALUATED: dict[str, Any] = (
    {"annotation_format": 4} if "annotation_format" in inspect.signature(inspect.signature).parameters else {}
)

_PROPERTIES = (property, functools.cached_property)


def _same_everywhere(value: object) -> str:
    """Return the ``repr`` of a value without memory addresses, and with a ``Path`` as Linux and macOS print it."""
    return _WINDOWS_PATH.sub("PosixPath(", _ADDRESS.sub("", repr(value)))


def _with_sets_in_order(text: str) -> str:
    """Return the ``repr`` of a value with every set in it in order, however deep (#269).

    Done on the text, since a data class or a partial function has its values where no general
    rule finds them. Strings, then brackets from the inside out, are replaced by a number until
    nothing is left that could be mistaken for a set or a separator.

    Examples:
        >>> _with_sets_in_order("({'b', 'a'}, {'k': {2, 1}}, '{b, a}')")
        "({'a', 'b'}, {'k': {1, 2}}, '{b, a}')"
    """
    held: list[str] = []

    def restored(part: str) -> str:
        """Put back what the numbers in a text stand for."""
        return _HELD.sub(lambda number: held[int(number[1])], part)

    def hold(found: re.Match[str]) -> str:
        """Keep a string or a pair of brackets, and return the number that stands for it."""
        part = found[0]
        if part.startswith("{") and ":" not in part:
            part = f"{{{', '.join(sorted(map(restored, part[1:-1].split(', '))))}}}"
        held.append(restored(part))
        return f"\0{len(held) - 1}\0"

    text, more = _STRING.sub(hold, text), 1
    while more:
        text, more = _GROUP.subn(hold, text)
    return restored(text)


class _Text:
    """A stand-in for a default value, which prints as a text that does not change."""

    def __init__(self, value: object) -> None:
        """Take the text of a value, without memory addresses and with its sets in order.

        Examples:
            >>> _Text(object()), _Text({"b", "a"}), _Text(frozenset({2, 1})), _Text("a at 0x1f")
            (<object object>, {'a', 'b'}, frozenset({1, 2}), 'a')
        """
        self.text = _with_sets_in_order(_same_everywhere(value))

    def __repr__(self) -> str:
        """Return that text."""
        return self.text


def _takes_anything(item: object) -> bool:
    """Return whether a class leaves its construction to a built-in one, such as an exception.

    What :func:`inspect.signature` says about those depends on the Python version.

    Examples:
        >>> class Plain: ...
        >>> class Error(ValueError): ...
        >>> class Own(ValueError):
        ...     def __init__(self, code): ...
        >>> [_takes_anything(item) for item in (Plain, Error, Own, len)]
        [False, True, False, False]
    """
    if not inspect.isclass(item):
        return False
    owner = next(cls for cls in item.__mro__ if "__init__" in vars(cls) or "__new__" in vars(cls))
    return owner is not object and owner.__module__ == "builtins"


def call(item: object) -> str:
    """Return the parameters of something callable, with their defaults and without types.

    Args:
        item: A class, a function or a method. Anything else has no parameters here: a constant,
            a type alias, and an enumeration, whose members are listed instead.

    Returns:
        The parameters in parentheses. ``(...)`` when Python cannot tell.

    Examples:
        >>> def f(a: int, *, b: str = "x") -> None: ...
        >>> call(f), call(ValueError), call(enum.Enum("Colour", "RED")), call(tuple[int, ...])
        ("(a, *, b='x')", '(...)', '', '')
    """
    if isinstance(item, enum.EnumMeta) or not (inspect.isclass(item) or inspect.isroutine(item)):
        return ""
    if _takes_anything(item):
        return "(...)"
    try:
        signature = inspect.signature(item, **_UNEVALUATED)
    except (TypeError, ValueError):
        return "(...)"
    empty = inspect.Parameter.empty
    parameters = [
        parameter.replace(annotation=empty, default=empty if parameter.default is empty else _Text(parameter.default))
        for parameter in signature.parameters.values()
    ]
    return str(signature.replace(parameters=parameters, return_annotation=inspect.Signature.empty))


def _member(cls: type, name: str, member: object) -> str | None:
    """Return the line for one member of a class, or None for an ordinary attribute."""
    if isinstance(member, _PROPERTIES):
        return name
    return name + call(getattr(cls, name)) if inspect.isroutine(member) else None


def _members(cls: type) -> list[str]:
    """Return the public members of a class that its own project defines, inherited ones included.

    Methods and properties, and the members of an enumeration. The fields of a data class are
    parameters of its call already.
    """
    project = cls.__module__.partition(".")[0]
    names = {
        name: member
        for owner in reversed(cls.__mro__)
        if owner.__module__.partition(".")[0] == project
        for name, member in vars(owner).items()
        if not name.startswith("_")
    }
    lines = [_member(cls, name, member) for name, member in names.items()]
    return [line for line in lines if line] + list(getattr(cls, "__members__", ()))


def _defines(module: ModuleType, item: object) -> bool:
    """Return whether a module defines a class or function, or a package has it from its own modules."""
    if not (inspect.isclass(item) or inspect.isroutine(item)):
        return False
    home = str(item.__module__)
    return home == module.__name__ or (hasattr(module, "__path__") and home.startswith(f"{module.__name__}."))


def _public_names(module: ModuleType) -> list[str]:
    """Return the names a module offers: its ``__all__``, or the classes and functions it defines."""
    if hasattr(module, "__all__"):
        return list(module.__all__)
    return [name for name, item in vars(module).items() if not name.startswith("_") and _defines(module, item)]


def public_api(modules: Iterable[ModuleType]) -> list[str]:
    """Return one line for each public name in some modules, and for each member of a class.

    Args:
        modules: The project's public modules, imported.

    Returns:
        The lines, in order.
    """
    lines = set()
    for module in modules:
        for name in _public_names(module):
            item = getattr(module, name)
            path = f"{module.__name__}.{name}"
            lines.add(path + call(item))
            if inspect.isclass(item):
                lines.update(f"{path}.{member}" for member in _members(item))
    return sorted(lines)
