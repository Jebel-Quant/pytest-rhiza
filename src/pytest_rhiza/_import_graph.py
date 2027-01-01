"""Which module of a project imports which, for :mod:`pytest_rhiza.checks.test_imports`.

Only imports that happen when the code runs count, so those under ``if TYPE_CHECKING:`` are
left out. Those inside a function are kept, but marked: they run later, so a cycle through one does
not stop the modules from loading. It still ties them together, and is usually hidden that way.
Those under a condition about the operating system are marked with it, since a cycle through one
cannot be seen on the others.

Imports are followed to files rather than compared as text, so every spelling of one counts,
and a package of another project with a similar name does not.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator, Mapping
from graphlib import CycleError, TopologicalSorter
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

from pytest_rhiza._imports import origins

PLATFORM = ("sys.platform", "os.name", "platform.system")
"""What a condition about the operating system asks."""


class Edge(NamedTuple):
    """One import: the line it is on, the module it leads to, and when it happens."""

    line: int
    target: str
    later: bool = False
    """Whether it waits for a function to be called."""

    only_if: str = ""
    """The condition about the operating system that it is under, if any."""


class Cycles(NamedTuple):
    """The circles of modules that import each other, each ending with the module it starts with."""

    on_loading: list[list[str]]
    """Those made only of imports that happen when the modules load."""

    in_functions: list[list[str]]
    """Those that need an import inside a function."""


def package_root(folder: Path) -> Path:
    """Return the folder that absolute imports of the modules in a source folder start from.

    That is the folder itself, such as ``src``, unless it is a package: then its parent.

    Args:
        folder: A source folder.

    Returns:
        The nearest folder, going up, that is no package.
    """
    while (folder / "__init__.py").is_file():
        folder = folder.parent
    return folder


def module_names(files: list[Path], roots: list[Path]) -> dict[Path, str]:
    """Return the dotted name of each file, a package going by its folder.

    Args:
        files: Python files, each below one of the roots.
        roots: The folders absolute imports start from. A file belongs to the first above it.

    Returns:
        The names, by file.
    """
    names = {}
    for file in files:
        root = next(root for root in roots if file.is_relative_to(root))
        parts = file.relative_to(root).with_suffix("").parts
        names[file] = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
    return names


def _type_checking(test: ast.expr) -> bool:
    """Return whether a condition is ``TYPE_CHECKING``, also as ``typing.TYPE_CHECKING``.

    Examples:
        >>> [_type_checking(ast.parse(text, mode="eval").body) for text in ("TYPE_CHECKING", "t.TYPE_CHECKING", "x")]
        [True, True, False]
    """
    return (test.attr if isinstance(test, ast.Attribute) else getattr(test, "id", "")) == "TYPE_CHECKING"


def _children(node: ast.AST) -> list[ast.AST]:
    r"""Return the parts of a node that can run.

    Examples:
        >>> tree = ast.parse("if TYPE_CHECKING:\n    import a\nelse:\n    import b")
        >>> [ast.unparse(child) for child in _children(tree.body[0])]
        ['import b']
        >>> tree = ast.parse("if not TYPE_CHECKING:\n    import a\nelse:\n    import b")
        >>> [ast.unparse(child) for child in _children(tree.body[0])]
        ['import a']
    """
    if isinstance(node, ast.If):
        if _type_checking(node.test):
            return list(node.orelse)
        if isinstance(node.test, ast.UnaryOp) and _type_checking(node.test.operand):
            return list(node.body)
    return list(ast.iter_child_nodes(node))


def _platform_condition(node: ast.AST, child: ast.AST) -> str:
    r"""Return the condition about the operating system that a node puts on one of its parts, if any.

    Examples:
        >>> tree = ast.parse("if sys.platform == 'win32':\n    import a\nelse:\n    import b")
        >>> [_platform_condition(tree.body[0], child) for child in _children(tree.body[0])]
        ['', "sys.platform == 'win32'", "not (sys.platform == 'win32')"]
        >>> tree = ast.parse("if FAST:\n    import a")
        >>> [_platform_condition(tree.body[0], child) for child in _children(tree.body[0])]
        ['', '']
    """
    if not isinstance(node, ast.If) or child is node.test:
        return ""
    if not any(ast.unparse(part) in PLATFORM for part in ast.walk(node.test) if isinstance(part, ast.Attribute)):
        return ""
    condition = ast.unparse(node.test)
    return condition if child in node.body else f"not ({condition})"


def _runtime_imports(
    node: ast.AST, later: bool = False, only_if: str = ""
) -> Iterator[tuple[ast.Import | ast.ImportFrom, bool, str]]:
    """Yield each import below a node that happens when the code runs, with what :class:`Edge` says about when.

    Of several conditions, one inside the other, the innermost is given: in an ``elif`` it says the most.
    """
    for child in _children(node):
        condition = _platform_condition(node, child) or only_if
        if isinstance(child, ast.Import | ast.ImportFrom):
            yield child, later, condition
        else:
            inside = later or isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef)
            yield from _runtime_imports(child, inside, condition)


def _file(path: Path) -> Path:
    """Return the file of a module given without its suffix, whether it exists or not."""
    return path / "__init__.py" if path.is_dir() else path.with_name(f"{path.name}.py")


def _leads_to(node: ast.Import | ast.ImportFrom, file: Path, roots: list[Path]) -> Iterator[tuple[int, list[Path]]]:
    """Yield the line of each name an import brings in, and the files it may come from, best first."""
    if isinstance(node, ast.Import):
        for alias in node.names:
            yield alias.lineno, [_file(root.joinpath(*alias.name.split("."))) for root in roots]
        return
    found = origins(node, file, roots)
    for alias in node.names:
        yield alias.lineno, [candidate for path in found for candidate in (_file(path / alias.name), _file(path))]


def import_graph(
    trees: Mapping[Path, ast.Module], names: Mapping[Path, str], roots: list[Path]
) -> dict[str, list[Edge]]:
    """Return the imports of each module that lead to another module of the project.

    Args:
        trees: The parsed files.
        names: The modules of the project, from :func:`module_names`.
        roots: The folders absolute imports start from.

    Returns:
        For each parsed module its imports, in the order of the file.
    """
    graph: dict[str, list[Edge]] = {}
    for file, name in names.items():
        edges = graph.setdefault(name, [])
        for node, later, only_if in _runtime_imports(trees[file]) if file in trees else ():
            for line, candidates in _leads_to(node, file, roots):
                target = next((names[path] for path in candidates if path in names), name)
                if target != name:
                    edges.append(Edge(line, target, later, only_if))
    return graph


def _break_circles(imported: dict[str, list[str]]) -> list[list[str]]:
    """Remove one import of each circle until none is left, and return the circles."""
    found = []
    while True:
        try:
            TopologicalSorter(imported).prepare()
        except CycleError as error:
            # The sorter lists what is imported before what imports it.
            circle = error.args[1][:0:-1]
            start = circle.index(min(circle))
            circle = [*circle[start:], *circle[:start]]
            found.append([*circle, circle[0]])
            imported[circle[-1]].remove(circle[0])
        else:
            return sorted(found)


def cycles(graph: Mapping[str, list[Edge]]) -> Cycles:
    """Return circles of modules that import each other, enough that breaking them all leaves none.

    Args:
        graph: The imports, from :func:`import_graph`.

    Returns:
        The circles, each in the order of its imports. None is in both lists.

    Examples:
        >>> cycles({"a": [Edge(1, "b")], "b": [Edge(1, "c")], "c": [Edge(3, "a")], "d": [Edge(1, "a")]})
        Cycles(on_loading=[['a', 'b', 'c', 'a']], in_functions=[])
        >>> cycles({"a": [Edge(1, "b")], "b": [Edge(3, "a", later=True)]})
        Cycles(on_loading=[], in_functions=[['a', 'b', 'a']])
        >>> cycles({"a": [Edge(1, "b")], "b": []})
        Cycles(on_loading=[], in_functions=[])
    """
    first = {name: {edge.target for edge in edges if not edge.later} for name, edges in sorted(graph.items())}
    imported = {name: sorted(targets) for name, targets in first.items()}
    on_loading = _break_circles(imported)
    # With those broken, every circle that is left goes through one of the imports added here.
    for name, targets in first.items():
        imported[name] = sorted({*imported[name], *({edge.target for edge in graph[name]} - targets)})
    return Cycles(on_loading, _break_circles(imported))


def platform_conditions(circle: list[str], graph: Mapping[str, list[Edge]]) -> list[str]:
    """Return the conditions about the operating system without which a circle does not exist.

    An import that also stands elsewhere without a condition, even inside a function, needs none.

    Args:
        circle: One of the circles from :func:`cycles`.
        graph: The imports it was found in.

    Returns:
        The conditions, all of which have to hold, in the order of the circle. Empty if it exists everywhere.

    Examples:
        >>> windows = Edge(1, "b", only_if="os.name == 'nt'")
        >>> platform_conditions(["a", "b", "a"], {"a": [windows], "b": [Edge(1, "a")]})
        ["os.name == 'nt'"]
        >>> platform_conditions(["a", "b", "a"], {"a": [windows, Edge(5, "b")], "b": [Edge(1, "a")]})
        []
    """
    found = []
    for name, target in pairwise(circle):
        conditions = list(dict.fromkeys(edge.only_if for edge in graph[name] if edge.target == target))
        if all(conditions):
            found.append(" or ".join(conditions))
    return list(dict.fromkeys(found))
