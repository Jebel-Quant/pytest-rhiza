"""Rules about the source that hold today and that nothing else would notice being broken.

Each was measured by hand in a quality run and could have slipped the day after. A rule here
is a function over parsed source, so that a planted violation can show it is able to fail:
one that found nothing because it looked in the wrong place would read as a pass.
"""

from __future__ import annotations

import ast
import re
import tomllib
from collections.abc import Callable, Iterator
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src" / "pytest_rhiza"

SOURCES = {path.relative_to(PACKAGE).with_suffix("").as_posix(): path for path in PACKAGE.rglob("*.py")}
"""Every module of the package by its path in it, such as ``checks/test_readme``."""

RUNTIME_DEPENDENCIES = {"pytest", "pytest-timeout", "packaging"}
"""All that may reach every consumer's test environment. Adding one is a decision, made here."""


def _parse(path: Path) -> ast.Module:
    """Return the parsed file."""
    return ast.parse(path.read_text(encoding="utf-8"), str(path))


def _own_imports(tree: ast.AST) -> Iterator[str]:
    """Yield each module of this package that ``tree`` imports, by the keys of :data:`SOURCES`.

    A relative import is yielded with its dots, which matches no module and so breaks
    :func:`test_every_import_is_understood`: the rules below read only absolute ones.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:
            yield "." * node.level + (node.module or "")
            continue
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            names = [f"{module}.{alias.name}" for alias in node.names]
            submodules = [name for name in names if name.removeprefix("pytest_rhiza.").replace(".", "/") in SOURCES]
            found = submodules or [module]
        elif isinstance(node, ast.Import):
            found = [alias.name for alias in node.names]
        else:
            continue
        for name in found:
            if name.split(".")[0] == "pytest_rhiza":
                yield name.removeprefix("pytest_rhiza").removeprefix(".").replace(".", "/") or "__init__"


def _forbidden(importer: str, imported: str) -> bool:
    """Return whether this import points the wrong way.

    Checks and the plugin are the two ends consumers see. Both use the private helpers;
    nothing uses a check, and only pytest loads the plugin.
    """
    return imported.startswith("checks") or imported == "plugin" or (imported == "__init__" and importer != "plugin")


def _local_imports(tree: ast.AST) -> list[int]:
    """Return the line of each import of this package made inside a function."""
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
    return [function.lineno for function in functions if any(_own_imports(function))]


def _silent_asserts(tree: ast.AST) -> list[int]:
    """Return the line of each assert without a message."""
    return [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Assert) and node.msg is None]


def _calls(tree: ast.AST) -> Iterator[tuple[str, ast.Call]]:
    """Yield each call with the last part of the name it calls."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            function = node.func
            yield function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", ""), node


def _unnamed_encodings(tree: ast.AST) -> list[int]:
    """Return the line of each text read, write or child process that names no encoding.

    Without one Python uses the locale's, which on Windows before 3.15 cannot read every
    README. Bytes need none: a mode with ``b``, or a child process not asked for text.
    """
    lines = []
    for name, call in _calls(tree):
        keywords = {keyword.arg for keyword in call.keywords}
        values = [*call.args, *(keyword.value for keyword in call.keywords if keyword.arg == "mode")]
        binary = any(
            isinstance(value, ast.Constant) and re.fullmatch(r"[rwax+]*b[rwax+]*", str(value.value)) for value in values
        )
        is_text = name in ("read_text", "write_text") or (name == "open" and not binary)
        if (is_text or keywords & {"text", "universal_newlines"}) and "encoding" not in keywords:
            lines.append(call.lineno)
    return lines


def _raisable_warnings(tree: ast.AST) -> list[int]:
    """Return the line of each ``warnings.warn``, which ``filterwarnings = error`` raises (#224)."""
    return [call.lineno for name, call in _calls(tree) if name in ("warn", "warn_explicit")]


def _violations(rule: Callable[[ast.AST], list[int]], *paths: Path) -> list[str]:
    """Return ``file:line`` for everything the rule finds in the files."""
    return [f"{path.relative_to(ROOT).as_posix()}:{line}" for path in paths for line in rule(_parse(path))]


def _graph() -> dict[str, set[str]]:
    """Return which modules of the package each one imports."""
    return {name: set(_own_imports(_parse(path))) for name, path in SOURCES.items()}


def test_every_import_is_understood() -> None:
    """The rules below are only worth something if they see real modules."""
    imported = set().union(*_graph().values())

    assert imported <= set(SOURCES), f"not a module of the package: {sorted(imported - set(SOURCES))}"
    assert {"_process", "_skips"} <= imported


def test_imports_point_from_the_checks_to_the_helpers() -> None:
    """A helper importing a check, or one check another, would tie the published modules together."""
    wrong = [
        f"{name} imports {other}" for name, others in _graph().items() for other in others if _forbidden(name, other)
    ]

    assert not wrong, wrong


def test_there_is_no_import_cycle() -> None:
    """One would make the order in which a consumer names the checks matter."""
    try:
        TopologicalSorter(_graph()).prepare()
    except CycleError as error:
        pytest.fail(f"import cycle: {' -> '.join(error.args[1])}")


@pytest.mark.parametrize(
    ("rule", "advice"),
    [
        (_local_imports, "import at the top of the module; inside a function it hides a cycle"),
        (_silent_asserts, "say what is wrong and how to fix it: the message is all a consumer sees"),
        (_unnamed_encodings, 'pass encoding="utf-8"'),
    ],
)
def test_the_source_keeps_the_rule(rule: Callable[[ast.AST], list[int]], advice: str) -> None:
    """Over the package and the gate runner alike."""
    found = _violations(rule, *SOURCES.values(), *(ROOT / "scripts").glob("*.py"))

    assert not found, f"{advice}: {found}"


def test_checks_warn_only_through_notice() -> None:
    """``_notices`` holds the one call that knows how not to fail the check (#224)."""
    found = _violations(_raisable_warnings, *(path for name, path in SOURCES.items() if name != "_notices"))

    assert not found, f"use pytest_rhiza._notices.notice: {found}"


def test_the_runtime_dependencies_are_the_three_allowed() -> None:
    """Whatever is added here is installed in every rhiza-managed repository."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    names = {re.split(r"[^A-Za-z0-9._-]", requirement)[0] for requirement in project["dependencies"]}

    assert names == RUNTIME_DEPENDENCIES
    assert not project.get("optional-dependencies"), "an extra is a dependency consumers can pull in too"


@pytest.mark.parametrize(
    ("rule", "source"),
    [
        (_local_imports, "def f():\n    from pytest_rhiza._skips import unmeasured\n"),
        (_local_imports, "def f():\n    import pytest_rhiza._skips\n"),
        (_silent_asserts, "assert value\n"),
        (_unnamed_encodings, "path.read_text()\n"),
        (_unnamed_encodings, "path.write_text(body)\n"),
        (_unnamed_encodings, "open(path)\n"),
        (_unnamed_encodings, "path.open('w')\n"),
        (_unnamed_encodings, "subprocess.run(argv, text=True)\n"),
        (_raisable_warnings, "warnings.warn('x')\n"),
        (_raisable_warnings, "from warnings import warn\nwarn('x')\n"),
    ],
)
def test_each_rule_finds_a_planted_violation(rule: Callable[[ast.AST], list[int]], source: str) -> None:
    """The rules pass on the real source because it is clean, not because they are blind."""
    assert rule(ast.parse(source))


def test_what_is_allowed_is_not_reported() -> None:
    """Bytes need no encoding, and a named one is enough."""
    source = "path.open('rb')\nopen(p, mode='wb')\nsubprocess.run(argv)\npath.read_text(encoding='utf-8')\n"

    assert not _unnamed_encodings(ast.parse(source))


@pytest.mark.parametrize(
    ("importer", "imported", "forbidden"),
    [
        ("_fences", "checks/test_readme", True),
        ("checks/test_readme", "checks/test_docstrings", True),
        ("_skips", "plugin", True),
        ("_skips", "__init__", True),
        ("checks/test_readme", "_fences", False),
        ("plugin", "_process", False),
    ],
)
def test_the_direction_rule_itself(importer: str, imported: str, forbidden: bool) -> None:
    """Both ends, both ways."""
    assert _forbidden(importer, imported) is forbidden


def test_every_spelling_of_an_import_is_read() -> None:
    """Naming the package and then the module is an import of the module."""
    source = "import pytest_rhiza._skips\nfrom pytest_rhiza import _toml\nfrom pytest_rhiza.checks import test_readme\n"

    assert set(_own_imports(ast.parse(source))) == {"_skips", "_toml", "checks/test_readme"}
    assert list(_own_imports(ast.parse("from . import _toml\n"))) == ["."]
