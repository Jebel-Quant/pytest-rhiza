"""Measuring functions, classes and modules, for :mod:`pytest_rhiza.checks.test_code_size`.

Documentation never counts, or writing less of it would be a way to get below a limit.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from typing import NamedTuple


class Size(NamedTuple):
    """How large something is, and the line it starts on."""

    line: int
    name: str
    size: int


def _is_text(node: ast.stmt) -> bool:
    """Return whether a statement is a string on its own, such as a docstring."""
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)


def _length(node: ast.stmt) -> int:
    """Return how many lines a statement takes up."""
    return (node.end_lineno or node.lineno) - node.lineno + 1


def function_lines(tree: ast.Module) -> Iterator[Size]:
    r"""Yield the length of each function, from its ``def`` line on and without its docstring.

    Examples:
        >>> list(function_lines(ast.parse("def f():\n    'What it\\n    does.'\n    return 1")))
        [Size(line=1, name='f', size=2)]
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            documentation = _length(node.body[0]) if _is_text(node.body[0]) else 0
            yield Size(node.lineno, node.name, _length(node) - documentation)


def class_methods(tree: ast.Module) -> Iterator[Size]:
    r"""Yield how many methods each class defines. The parts of a property or an overload are one.

    Examples:
        >>> source = "class A:\n    x = 1\n    def f(self): ...\n    async def g(self): ...\n    def f(self): ..."
        >>> list(class_methods(ast.parse(source)))
        [Size(line=1, name='A', size=2)]
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            methods = {item.name for item in node.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)}
            yield Size(node.lineno, node.name, len(methods))


def module_statements(tree: ast.Module) -> int:
    r"""Return how many statements a module has, those inside others included.

    Examples:
        >>> module_statements(ast.parse("'What it is.'\nx = 1\n'What x is.'\nif x:\n    x = 2"))
        3
    """
    return sum(isinstance(node, ast.stmt) and not _is_text(node) for node in ast.walk(tree))
