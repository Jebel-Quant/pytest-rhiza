"""Finding tests that check nothing or are switched off, for ``checks/test_test_suite.py``.

Whether a test checks something is read from its source, so it is a judgement. In doubt it goes
in the test's favour: a helper is known by its name alone, and counts if any function of that
name in the tests checks something.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator, Mapping
from typing import NamedTuple

Function = ast.FunctionDef | ast.AsyncFunctionDef

EXPECTS = frozenset(
    {"raises", "warns", "deprecated_call", "RaisesGroup", "fail", "check_call", "check_output", "check_returncode"}
)
"""What pytest and subprocess offer besides ``assert`` for saying what should happen."""

_OFF = {
    "pytest": {"skip", "xfail", "importorskip"},
    "unittest": {"skip", "skipIf", "skipUnless", "expectedFailure", "SkipTest"},
    "mark": {"skip", "skipif", "xfail"},
    "self": {"skipTest"},
}
"""Everything that switches a test off, by the name in front of it."""

_IGNORED = {"collect_ignore", "collect_ignore_glob"}
"""The lists in a ``conftest.py`` of files pytest does not collect."""


class Found(NamedTuple):
    """One place in the tests, named the way pytest does: ``tests/test_a.py::TestB::test_c``."""

    name: str
    line: int


def _name(call: ast.Call) -> str:
    """Return the name of what is called, without the module or object in front.

    Examples:
        >>> [_name(ast.parse(call, mode="eval").body) for call in ("check(1)", "a.load(1)", "a[0](1)")]
        ['check', 'load', '']
    """
    return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")


def _uses(function: Function) -> set[str]:
    """Return the helpers a function relies on: what it calls, and the fixtures it asks for."""
    arguments = function.args
    called = {_name(node) for node in ast.walk(function) if isinstance(node, ast.Call)}
    return called | {argument.arg for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]}


def _expects(call: ast.Call) -> bool:
    """Return whether a call fails the test by itself when something is wrong.

    Besides the assertions of a library these are ``warnings.simplefilter("error")``, for a test
    that nothing warns, and ``subprocess.run(..., check=True)``.

    Examples:
        >>> calls = ("raises(E)", "np.testing.assert_equal(a, b)", "simplefilter('error')", "run(c, check=True)")
        >>> [_expects(ast.parse(call, mode="eval").body) for call in (*calls, "simplefilter('ignore')", "run(c)")]
        [True, True, True, True, False, False]
    """
    name = _name(call)
    if name in ("simplefilter", "filterwarnings"):
        return bool(call.args) and ast.unparse(call.args[0]).startswith(("'error'", "'error:"))
    checked = any(keyword.arg == "check" and ast.unparse(keyword.value) == "True" for keyword in call.keywords)
    return checked or name in EXPECTS or name.startswith("assert")


def _checks(function: Function) -> bool:
    r"""Return whether a function itself says what should happen.

    Examples:
        >>> bodies = ("assert f()", "check_call(f)", "raise AssertionError", "raise ValueError", "f()")
        >>> [_checks(ast.parse(f"def test():\n    {body}").body[0]) for body in bodies]
        [True, True, True, False, False]
    """
    nodes = list(ast.walk(function))
    return (
        any(isinstance(node, ast.Assert) for node in nodes)
        or any(isinstance(node, ast.Call) and _expects(node) for node in nodes)
        or any(isinstance(node, ast.Raise) and "AssertionError" in ast.unparse(node) for node in nodes)
    )


def _scopes(body: Iterable[ast.AST], name: str) -> Iterator[tuple[str, Function | ast.ClassDef]]:
    """Yield the functions and classes in a file or class, each class before what it holds.

    Those inside an ``if``, a ``try`` or a ``with`` too (#271), but not those inside a function.
    """
    for node in body:
        if isinstance(node, Function | ast.ClassDef):
            yield f"{name}::{node.name}", node
        if isinstance(node, ast.ClassDef):
            yield from _scopes(node.body, f"{name}::{node.name}")
        elif not isinstance(node, Function | ast.expr):
            yield from _scopes(ast.iter_child_nodes(node), name)


def _is_test_file(name: str) -> bool:
    """Return whether pytest collects a file by default.

    Examples:
        >>> [_is_test_file(name) for name in ("tests/test_a.py", "tests/a_test.py", "tests/conftest.py")]
        [True, True, False]
    """
    file = name.rpartition("/")[2]
    return file.startswith("test_") or file.endswith("_test.py")


def _checking(trees: Mapping[str, ast.Module]) -> set[str]:
    """Return the names of the functions that check something, themselves or through one they use."""
    functions = [node for tree in trees.values() for node in ast.walk(tree) if isinstance(node, Function)]
    helpers = {function.name: _uses(function) for function in functions}
    checking = {function.name for function in functions if _checks(function)}
    while more := {name for name, uses in helpers.items() if uses & checking} - checking:
        checking |= more
    return checking


def _tests(trees: Mapping[str, ast.Module]) -> Iterator[tuple[str, Function]]:
    """Yield each test with its name."""
    for file, tree in trees.items():
        for name, node in _scopes(tree.body, file) if _is_test_file(file) else ():
            if isinstance(node, Function) and node.name.startswith("test"):
                yield name, node


def idle_tests(trees: Mapping[str, ast.Module]) -> list[Found]:
    """Return the tests that check nothing, neither themselves nor through a helper or fixture.

    Args:
        trees: The parsed files of the test suite, by path.

    Returns:
        The tests, by file.
    """
    checking = _checking(trees)
    return [
        Found(name, node.lineno) for name, node in _tests(trees) if not _checks(node) and not _uses(node) & checking
    ]


def _imported(tree: ast.Module) -> dict[str, str]:
    """Return what the names a file imports from or for pytest and unittest stand for.

    Examples:
        >>> _imported(ast.parse("from pytest import skip as leave, mark"))
        {'leave': 'pytest.skip', 'mark': 'pytest.mark'}
        >>> _imported(ast.parse("import pytest as pt, pandas as pd"))
        {'pt': 'pytest'}
    """
    names = [
        (alias.asname or alias.name, getattr(node, "module", alias.name), alias.name)
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in node.names
    ]
    return {
        name: module if module == imported else f"{module}.{imported}"
        for name, module, imported in names
        if module in _OFF
    }


def _is_off(node: ast.Attribute | ast.Name, imported: Mapping[str, str]) -> bool:
    """Return whether a name switches a test off, such as ``pytest.mark.skipif``."""
    first, dot, rest = ast.unparse(node).partition(".")
    owner, _, name = f"{imported.get(first, first)}{dot}{rest}".rpartition(".")
    return name in _OFF.get(owner.rpartition(".")[2], ())


def _holds(node: Function | ast.ClassDef, line: int) -> bool:
    """Return whether a line is in a function or class, or in its decorators."""
    first = min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)])
    return first <= line <= (node.end_lineno or node.lineno)


def _off_lines(tree: ast.Module) -> Iterator[int]:
    """Yield the line of each name in a file that switches a test off."""
    imported = _imported(tree)
    nodes = [node for node in ast.walk(tree) if isinstance(node, ast.Attribute | ast.Name)]
    # In `pytest.skip.Exception` the name of the function is only a way to its exception.
    parts = {id(node.value) for node in nodes if isinstance(node, ast.Attribute)}
    for node in nodes:
        if id(node) not in parts and _is_off(node, imported):
            yield node.lineno


def _assignments(tree: ast.Module) -> Iterator[tuple[ast.expr, str]]:
    """Yield everything a file assigns to, with the value as text."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            yield from ((target, ast.unparse(node.value)) for target in node.targets)
        elif isinstance(node, ast.AnnAssign) and node.value:
            yield node.target, ast.unparse(node.value)


def _ignored_lines(tree: ast.Module) -> Iterator[int]:
    r"""Yield each line of a ``conftest.py`` that keeps files from being collected (#298).

    An empty list does not. What is added to it later does.

    Examples:
        >>> list(_ignored_lines(ast.parse("collect_ignore = []\nif A:\n    collect_ignore.append('a.py')")))
        [3]
    """
    empty = {id(target) for target, value in _assignments(tree) if value == "[]"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in _IGNORED and id(node) not in empty:
            yield node.lineno


def _holds_a_test(node: ast.AST) -> bool:
    """Return whether something is a test, or has one in it."""
    return any(isinstance(part, Function) and part.name.startswith("test") for part in ast.walk(node))


def _is_about_a_test(target: ast.expr, tree: ast.Module) -> bool:
    """Return whether the ``__test__`` assigned to belongs to a test, or to a class or file with one in it."""
    owner = ast.unparse(target).rpartition(".")[0].rpartition(".")[2]
    scopes = [scope for _, scope in _scopes(tree.body, "")]
    if owner:
        return any(scope.name == owner and _holds_a_test(scope) for scope in scopes)
    around = [tree, *(scope for scope in scopes if _holds(scope, target.lineno))]
    return _holds_a_test(around[-1])


def _uncollected_lines(tree: ast.Module) -> Iterator[int]:
    r"""Yield the line of each ``__test__ = False`` that keeps a test of the file from being collected (#298).

    On anything else, such as a class that is only called ``TestData``, it is what pytest asks for.

    Examples:
        >>> data, test = "class TestData:\n    __test__ = False\n", "def test_a(): ...\ntest_a.__test__ = False"
        >>> list(_uncollected_lines(ast.parse(data + test)))
        [4]
    """
    for target, value in _assignments(tree):
        name = ast.unparse(target).rpartition(".")[2]
        if name == "__test__" and value == "False" and _is_about_a_test(target, tree):
            yield target.lineno


def switched_off(trees: Mapping[str, ast.Module]) -> list[Found]:
    """Return each place that skips a test, expects it to fail or keeps it from being collected.

    Args:
        trees: The parsed files of the test suite, by path.

    Returns:
        The places, by file, each with the innermost function or class around it.
    """
    found = set()
    for file, tree in trees.items():
        scopes = list(_scopes(tree.body, file))
        ignored = _ignored_lines(tree) if file.rpartition("/")[2] == "conftest.py" else ()
        for line in (*_off_lines(tree), *_uncollected_lines(tree), *ignored):
            around = [name for name, scope in scopes if _holds(scope, line)]
            found.add(Found([file, *around][-1], line))
    return sorted(found)


def without_allowed(found: list[Found], allowed: list[str]) -> tuple[list[Found], list[str]]:
    """Leave out the places a project allows.

    Args:
        found: The places.
        allowed: Names of tests, classes, files or folders. Each covers all it holds.

    Returns:
        The remaining places, and the names that cover none.

    Examples:
        >>> places = [Found("tests/a.py::test_x", 1), Found("tests/b/c.py::test_y", 2)]
        >>> without_allowed(places, ["tests/b", "tests/a"])
        ([Found(name='tests/a.py::test_x', line=1)], ['tests/a'])
    """

    def covers(entry: str, name: str) -> bool:
        """Return whether a name is the entry, or something in it."""
        return name == entry or name.startswith((f"{entry}/", f"{entry}::"))

    left = [place for place in found if not any(covers(entry, place.name) for entry in allowed)]
    unused = [entry for entry in allowed if not any(covers(entry, place.name) for place in found)]
    return left, unused
