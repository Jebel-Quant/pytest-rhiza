"""The order of a project's modules, for :mod:`pytest_rhiza.checks.test_imports`.

``import-layers`` lists the parts of a package, lowest layer first. A part is a module or a
subpackage with all it holds, written with or without the package in front: ``risk`` or
``demo.risk``. It may import only from the layers below its own.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import NamedTuple

from pytest_rhiza._import_graph import Edge


class Place(NamedTuple):
    """Where a module stands: the number of its layer, and the part it belongs to."""

    layer: int
    part: str


def _below(name: str, part: str) -> bool:
    """Return whether a module is a part, or in it.

    Examples:
        >>> _below("risk", "risk"), _below("risk.cvar", "risk"), _below("risky", "risk")
        (True, True, False)
    """
    return name == part or name.startswith(f"{part}.")


def _members(part: str, names: list[str]) -> list[str]:
    """Return the modules a part stands for; its full name goes before the short one.

    Examples:
        >>> _members("risk", ["demo", "demo.risk", "demo.risk.cvar"])
        ['demo.risk', 'demo.risk.cvar']
        >>> _members("core", ["core", "core.a", "app.core"])
        ['core', 'core.a']
    """
    full = [name for name in names if _below(name, part)]
    return full or [name for name in names if _below(name.partition(".")[2], part)]


def _package(name: str) -> str:
    """Return the package a module is in."""
    return name.partition(".")[0]


def place_modules(layers: list[list[str]], names: list[str]) -> tuple[dict[str, Place], list[str]]:
    """Return where each module stands, and what is wrong with the list.

    A package none of whose modules is listed is left alone: the list is about another one.

    Args:
        layers: The setting ``import-layers``.
        names: The modules of the project.

    Returns:
        The place of each listed module, and one sentence for each mistake in the list.

    Examples:
        >>> place_modules([["low"], ["high"]], ["demo", "demo.low", "demo.high"])
        ({'demo.low': Place(layer=1, part='low'), 'demo.high': Place(layer=2, part='high')}, [])
        >>> place_modules([["low"], ["gone"]], ["demo", "demo.low", "demo.new.part"])[1]
        ["'gone' is listed but does not exist", "'demo.new' is not listed"]
    """
    places: dict[str, Place] = {}
    mistakes = []
    for number, layer in enumerate(layers, start=1):
        for part in layer:
            members = _members(part, names)
            if not members:
                mistakes.append(f"{part!r} is listed but does not exist")
            if len({_package(name) for name in members}) > 1:
                mistakes.append(f"{part!r} is in more than one package: write the package in front")
            if any(name in places for name in members):
                mistakes.append(f"{part!r} is listed more than once, or inside another part")
            places.update((name, Place(number, part)) for name in members)
    listed = {_package(name) for name in places}
    unlisted = [name for name in names if "." in name and _package(name) in listed and name not in places]
    parts = dict.fromkeys(".".join(name.split(".")[:2]) for name in unlisted)
    return places, mistakes + [f"{part!r} is not listed" for part in parts]


def upward_imports(graph: Mapping[str, list[Edge]], places: Mapping[str, Place]) -> Iterator[tuple[str, Edge]]:
    """Yield each import that does not lead to a lower layer.

    An import of the package itself is no concern of the layers. It is wrong where the package
    imports the module as well, and that is a cycle.

    Args:
        graph: The imports, from :func:`pytest_rhiza._import_graph.import_graph`.
        places: Where the modules stand, from :func:`place_modules`.

    Yields:
        The importing module and the import.
    """
    for name, place in places.items():
        for edge in graph[name]:
            other = places.get(edge.target)
            if other and other.part != place.part and other.layer >= place.layer:
                yield name, edge
