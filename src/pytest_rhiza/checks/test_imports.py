"""Tests for what the modules of a Python project import from each other.

**Private names.** A leading underscore says that nothing outside the module uses a name, so
it can be changed without looking further. An import from another module makes that untrue.

**Cycles.** Modules that import each other can only be understood, tested and changed
together, and whether they load at all depends on which is imported first.

**Layers.** A project that lists its layers as ``import-layers`` in ``[tool.pytest-rhiza]``
keeps them: imports lead only to lower ones.

The first rule comes from ``rhiza-task`` and the others from ``moFinOpt``, which wrote them for
their own modules. Collected by name: ``pytest --pyargs pytest_rhiza.checks.test_imports``.

It reads the project's source folders, the same as :mod:`pytest_rhiza.checks.test_docstrings`,
and for private names ``tests`` as well. Files the rhiza template owns are left out, since a
project cannot fix those.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from pytest_rhiza._import_graph import Edge, cycles, import_graph, module_names, package_root
from pytest_rhiza._imports import private_imports, python_files
from pytest_rhiza._layers import place_modules, upward_imports
from pytest_rhiza._notices import notice
from pytest_rhiza._settings import TABLE, read_settings
from pytest_rhiza._source_folder import RHIZA_ENV_PATH, doctest_folders, read_rhiza_env
from pytest_rhiza._template import own_files


@pytest.fixture(scope="module")
def sources(root: Path) -> list[Path]:
    """Return the project's source folders."""
    return doctest_folders(root, read_rhiza_env(root / RHIZA_ENV_PATH))


@pytest.fixture(scope="module")
def trees(root: Path, sources: list[Path]) -> dict[Path, ast.Module]:
    """Return the project's own Python files, parsed, and warn about any that cannot be."""
    files = own_files(root, python_files(list(dict.fromkeys([*sources, root / "tests"]))))
    if not files:
        pytest.skip("no Python files in the source folders or in tests")
    parsed: dict[Path, ast.Module] = {}
    unread: list[str] = []
    for file in files:
        try:
            parsed[file] = ast.parse(file.read_bytes())
        except (SyntaxError, ValueError):
            unread.append(file.relative_to(root).as_posix())
    if unread:
        notice(f"not checked, because they are not valid Python: {', '.join(unread)}")
    return parsed


@pytest.fixture(scope="module")
def modules(sources: list[Path], trees: dict[Path, ast.Module]) -> dict[str, Path]:
    """Return the file of each module in the source folders, by its dotted name."""
    files = [file for file in trees if any(file.is_relative_to(folder) for folder in sources)]
    return {name: file for file, name in module_names(files, [package_root(folder) for folder in sources]).items()}


@pytest.fixture(scope="module")
def graph(sources: list[Path], trees: dict[Path, ast.Module], modules: dict[str, Path]) -> dict[str, list[Edge]]:
    """Return which module imports which when the code runs."""
    names = {file: name for name, file in modules.items()}
    return import_graph(trees, names, [package_root(folder) for folder in sources])


def test_no_private_name_is_imported_from_another_module(
    root: Path, sources: list[Path], trees: dict[Path, ast.Module]
) -> None:
    """A name that two modules use is not private, whatever it is called."""
    found = [
        f"{file.relative_to(root).as_posix()}:{line}: {what}"
        for file, tree in trees.items()
        for line, what in private_imports(tree, file, [*sources, root])
    ]
    assert not found, (
        f"{len(found)} private name(s) imported from another module: {', '.join(found)}. "
        f"Remove the underscore. In a public module, move the name to a private one first, "
        f"so that it does not become part of the public API."
    )


def test_no_import_cycles(graph: dict[str, list[Edge]]) -> None:
    """No module imports itself through others, not even from inside a function."""
    found = [" -> ".join(circle) for circle in cycles(graph)]
    assert not found, (
        f"{len(found)} import cycle(s): {'; '.join(found)}. "
        f"Move what both sides need to a module of its own that imports neither. "
        f"An import needed only for annotations belongs under `if TYPE_CHECKING:`."
    )


def test_imports_point_to_lower_layers(root: Path, modules: dict[str, Path], graph: dict[str, list[Edge]]) -> None:
    """Nothing imports a layer above its own, nor another part of the same one."""
    layers = read_settings(root).get("import-layers")
    if not layers:
        pytest.skip(f"no import-layers in [{TABLE}]")

    places, mistakes = place_modules(layers, list(modules))
    assert not mistakes, f"import-layers in [{TABLE}] does not match the project: {'; '.join(mistakes)}."

    found = [
        f"{modules[name].relative_to(root).as_posix()}:{edge.line}: {name} (layer {places[name].layer}) "
        f"imports {edge.target} (layer {places[edge.target].layer})"
        for name, edge in upward_imports(graph, places)
    ]
    assert not found, (
        f"{len(found)} import(s) that do not lead to a lower layer: {', '.join(found)}. "
        f"Move the shared code down, or change import-layers in [{TABLE}] if the order itself is wrong."
    )
