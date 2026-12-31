"""Tests for ``checks/test_imports.py`` and ``checks/test_code_size.py``.

How an import can be written is tested on the helpers, what the check says in whole runs.
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import Subject

from pytest_rhiza._import_graph import cycles, import_graph, module_names
from pytest_rhiza._imports import private_imports
from pytest_rhiza._sources import parsed_files

SOUND = {
    "src/demo/__init__.py": "from ._http import get\nfrom . import _http\n",
    "src/demo/_http.py": "def _open():\n    pass\n\n\ndef get():\n    _open()\n",
    "src/demo/sub/__init__.py": "",
    "src/demo/sub/_deep.py": "from .. import _http\nfrom demo import _http as same\n",
    "tests/test_demo.py": "from demo._http import get\n",
}


def _private(tmp_path: Path, file: str, text: str) -> list[tuple[int, str]]:
    """Return the private names a file imports, once it is added to the sound project."""
    Subject(tmp_path).write({**SOUND, file: text})
    return list(private_imports(ast.parse(text), tmp_path / file, [tmp_path / "src", tmp_path]))


def _circles(tmp_path: Path, files: dict[str, str]) -> list[str]:
    """Return the import cycles of a project, as the check prints them."""
    Subject(tmp_path).write(files)
    source = tmp_path / "src"
    trees = parsed_files(tmp_path, [source, tmp_path / "tests"])
    names = module_names([file for file in trees if file.is_relative_to(source)], [source])
    return [" -> ".join(circle) for circle in cycles(import_graph(trees, names, [source]))]


def test_private_modules_and_public_names_pass(subject: Callable[..., Subject]) -> None:
    """Using a private module within its package is what it is for."""
    result = subject(SOUND).run("test_imports", args=("--rhiza-strict",))

    assert result.returncode == 0, result.stdout + result.stderr
    assert "2 passed, 1 skipped" in result.stdout, result.stdout
    assert "no import-layers in [tool.pytest-rhiza]" in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("file", "line", "named"),
    [
        ("src/demo/a.py", "from ._http import _open", "_open from ._http"),
        ("src/demo/a.py", "from ._http import _open as open_it", "_open from ._http"),
        ("src/demo/a.py", "from demo._http import get, _open", "_open from demo._http"),
        ("src/demo/a.py", "from . import _missing", "_missing from ."),
        ("src/demo/sub/a.py", "from .._http import _open", "_open from .._http"),
        ("src/demo/a.py", "if True:\n    from ._http import _open", "_open from ._http"),
        ("tests/test_a.py", "from demo._http import _open", "_open from demo._http"),
        ("tests/test_a.py", "from tests.test_demo import _help", "_help from tests.test_demo"),
        ("tests/test_a.py", "from test_demo import _help", "_help from test_demo"),
    ],
)
def test_a_private_name_is_found(tmp_path: Path, file: str, line: str, named: str) -> None:
    """With its line, however the import is spelled."""
    assert _private(tmp_path, file, f"{line}\n") == [(line.count("\n") + 1, named)]


def test_every_name_of_a_long_import_is_listed(subject: Callable[..., Subject]) -> None:
    """Each on its own line of the file."""
    result = subject({**SOUND, "src/demo/a.py": "from ._http import (\n    _open,\n    get,\n    _close,\n)\n"}).run(
        "test_imports"
    )

    assert "2 private name(s)" in result.stdout, result.stdout
    assert "src/demo/a.py:2: _open" in result.stdout, result.stdout
    assert "src/demo/a.py:4: _close" in result.stdout, result.stdout


@pytest.mark.parametrize(
    "line",
    [
        "from _pytest.monkeypatch import MonkeyPatch",
        "from hypothesis import _private",
        "from demo_plugin._http import _open",
        "from demo import __version__",
        '"""from ._http import _open"""',
        "import demo._http",
    ],
)
def test_what_is_not_the_projects_private_name_passes(tmp_path: Path, line: str) -> None:
    """Other packages, dunder names, text and plain imports."""
    assert _private(tmp_path, "src/demo/a.py", f"{line}\n") == []


def test_the_configured_source_folders_are_read(subject: Callable[..., Subject]) -> None:
    """The ones the doctest check reads."""
    files = {"utils/a.py": "from b import _x\n", "utils/b.py": "_x = 1\n"}
    result = subject(files).run("test_imports", env={"RHIZA_DOCTEST_FOLDERS": "utils tests"})

    assert "utils/a.py:1: _x from b" in result.stdout, result.stdout


def test_what_the_project_cannot_fix_is_left_out(subject: Callable[..., Subject]) -> None:
    """Template files with a warning, hidden folders without one."""
    bad = "from demo._http import _open\n"
    lock = "files:\n- tests/test_synced.py\n"
    files = {**SOUND, "tests/test_synced.py": bad, "tests/.cache/a.py": bad, ".rhiza/template.lock": lock}
    result = subject(files).run("test_imports")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 of 6 files not checked" in result.stdout, result.stdout


def test_a_file_that_is_not_python_is_named(subject: Callable[..., Subject]) -> None:
    """A template shipped as data cannot be read, and hides nothing in the other files."""
    files = {**SOUND, "src/demo/job.py": "import {{ name }}\n", "src/demo/z.py": "from ._http import _open\n"}
    result = subject(files).run("test_imports")

    assert "not valid Python: src/demo/job.py" in result.stdout, result.stdout
    assert "src/demo/z.py:1: _open" in result.stdout, result.stdout


def test_a_project_without_python_skips(subject: Callable[..., Subject]) -> None:
    """There is nothing to judge, also in strict mode."""
    result = subject({"README.md": "# Demo\n"}).run("test_imports", "test_code_size", args=("--rhiza-strict",))

    assert "6 skipped" in result.stdout, result.stdout


def _package(**modules: str) -> dict[str, str]:
    """Return a package ``demo`` with these modules; ``sub__a`` is ``demo/sub/a.py``."""
    files = {f"src/demo/{name.replace('__', '/')}.py": text for name, text in modules.items()}
    packages = {f"{file.rpartition('/')[0]}/__init__.py": "" for file in files}
    return {**packages, "src/demo/__init__.py": "", **files}


@pytest.mark.parametrize(
    ("files", "circle"),
    [
        (_package(a="from demo import b\n", b="from demo import a\n"), "demo.a -> demo.b -> demo.a"),
        (_package(a="import demo.b\n", b="import demo.a as x\n"), "demo.a -> demo.b -> demo.a"),
        (_package(a="from . import b\n", b="from .a import f\n"), "demo.a -> demo.b -> demo.a"),
        (_package(a="def f():\n    from demo import b\n", b="import demo.a\n"), "demo.a -> demo.b -> demo.a"),
        (
            _package(a="from .c import x\n", b="from .a import x\n", c="from .b import x\n"),
            "demo.a -> demo.c -> demo.b -> demo.a",
        ),
        (_package(sub__a="from .. import b\n", b="from .sub import a\n"), "demo.b -> demo.sub.a -> demo.b"),
        (
            {**_package(a="from demo import version\n"), "src/demo/__init__.py": "from .a import x\nversion = 1\n"},
            "demo -> demo.a -> demo",
        ),
        (
            _package(
                a="from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    pass\nelse:\n    import demo.b\n",
                b="import demo.a\n",
            ),
            "demo.a -> demo.b -> demo.a",
        ),
        (
            _package(a="if not FAST:\n    pass\nelse:\n    import demo.b\n", b="import demo.a\n"),
            "demo.a -> demo.b -> demo.a",
        ),
    ],
)
def test_a_cycle_is_found(tmp_path: Path, files: dict[str, str], circle: str) -> None:
    """However the imports are spelled, and wherever they stand."""
    assert _circles(tmp_path, files) == [circle]


def test_every_cycle_is_listed(subject: Callable[..., Subject]) -> None:
    """Two that share no module, in one run."""
    files = _package(a="import demo.b\n", b="import demo.a\n", c="import demo.d\n", d="import demo.c\n")
    result = subject(files).run("test_imports")

    assert "2 import cycle(s): demo.a -> demo.b -> demo.a; demo.c -> demo.d -> demo.c." in result.stdout, result.stdout


@pytest.mark.parametrize(
    "files",
    [
        _package(a="import typing\nif typing.TYPE_CHECKING:\n    import demo.b\n", b="import demo.a\n"),
        _package(
            a="from t import TYPE_CHECKING\nif not TYPE_CHECKING:\n    pass\nelse:\n    import demo.b\n",
            b="import demo.a\n",
        ),
        _package(a="import demo.b\nimport demo.c\n", b="import demo.c\n", c=""),
        _package(logging="from .a import x\n", a="import logging\n"),
        {**_package(a="from demo import *\n"), "src/demo/__init__.py": "from . import __doc__\n"},
        {**_package(a="from tests import b\n"), "tests/b.py": "import demo.a\n"},
    ],
    ids=["annotations", "annotations-in-else", "diamond", "standard-library", "itself", "tests"],
)
def test_what_is_no_cycle_passes(tmp_path: Path, files: dict[str, str]) -> None:
    """Annotations, two ways to one module, and names that only look like the project's."""
    assert _circles(tmp_path, files) == []


def test_a_source_folder_that_is_a_package_is_read_from_its_parent(subject: Callable[..., Subject]) -> None:
    """``demo`` itself as the source folder, with the package name in its imports."""
    files = {"demo/__init__.py": "", "demo/a.py": "from demo import b\n", "demo/b.py": "from . import a\n"}
    result = subject(files).run("test_imports", env={"RHIZA_DOCTEST_FOLDERS": "demo"})

    assert "demo.a -> demo.b -> demo.a" in result.stdout, result.stdout


def _layered(layers: str, **modules: str) -> dict[str, str]:
    """Return a package ``demo`` with these layers and modules."""
    return {**_package(**modules), "pyproject.toml": f"[tool.pytest-rhiza]\nimport-layers = {layers}\n"}


@pytest.mark.parametrize(
    "layers",
    ['[["low"], ["high", "sub"]]', '[["demo.low"], ["demo.high"], ["demo.sub"]]'],
)
def test_imports_of_lower_layers_pass(subject: Callable[..., Subject], layers: str) -> None:
    """With or without the package in front; within one part everything may be imported."""
    files = _layered(
        layers, low="", high="from demo import low\n", sub__a="from . import b\nfrom .. import low\n", sub__b=""
    )
    result = subject(files).run("test_imports")

    assert "3 passed" in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("layers", "said"),
    [
        ('[["low"], ["high"]]', "src/demo/low.py:2: demo.low (layer 1) imports demo.high (layer 2)"),
        ('[["low", "high"]]', "src/demo/low.py:2: demo.low (layer 1) imports demo.high (layer 1)"),
        ('[["high"]]', "does not match the project: 'demo.low' is not listed."),
        ('[["high"], ["low"], ["gone"]]', "'gone' is listed but does not exist."),
        ('[["high"], ["low", "high"]]', "'high' is listed more than once, or inside another part."),
    ],
)
def test_a_wrong_layer_is_reported(subject: Callable[..., Subject], layers: str, said: str) -> None:
    """An import that leads up or sideways, and a list that does not fit the project."""
    result = subject(_layered(layers, low="\nimport demo.high\n".replace("\n", "'x'\n", 1), high="")).run(
        "test_imports"
    )

    assert "1 failed" in result.stdout, result.stdout
    assert said in result.stdout, result.stdout


def test_other_packages_are_left_out_of_the_layers(subject: Callable[..., Subject]) -> None:
    """The list is about one package, unless it names parts of both."""
    other = {"src/other/__init__.py": "", "src/other/low.py": "", "src/other/new.py": ""}
    full = subject({**_layered('[["demo.low"]]', low=""), **other}).run("test_imports")
    short = subject({**_layered('[["low"]]', low=""), **other}).run("test_imports")

    assert full.returncode == 0, full.stdout + full.stderr
    assert "'low' is in more than one package: write the package in front" in short.stdout, short.stdout


def test_a_misspelt_setting_does_not_switch_the_layers_off(subject: Callable[..., Subject]) -> None:
    """It fails instead of skipping."""
    files = {**SOUND, "pyproject.toml": "[tool.pytest-rhiza]\nimport_layers = []\n"}
    result = subject(files).run("test_imports")

    assert "'import_layers' is not a setting" in result.stdout, result.stdout


LIMITS = "[tool.pytest-rhiza]\nmax-function-lines = 3\nmax-class-methods = 2\nmax-module-statements = 6\n"

AT_THE_LIMIT = '''\
"""What the module is for."""


class A:
    """What the class is for.

    At length, and with an example.
    """

    async def f(self):
        """What the method does.

        At length.
        """
        x = 1
        return x

    def g(self):
        return 2
'''


def test_what_is_at_the_limit_passes(subject: Callable[..., Subject]) -> None:
    """Three lines, two methods and six statements, however long the docstrings are."""
    result = subject({"pyproject.toml": LIMITS, "src/a.py": AT_THE_LIMIT}).run("test_code_size")

    assert "3 passed" in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("before", "after", "said"),
    [
        (
            "        x = 1\n",
            "        # why\n        x = 1\n",
            "1 above the limit of 3 lines in a function, documentation not counted: src/a.py:10: f has 4.",
        ),
        (
            "        return 2\n",
            "        return 2\n\n    async def h(self): ...\n",
            "1 above the limit of 2 methods in a class, documentation not counted: src/a.py:4: A has 3.",
        ),
        (
            "        return 2\n",
            "        return 2\n\n\nx = 1\n",
            "1 above the limit of 6 statements in a module, documentation not counted: src/a.py:1: the module has 7.",
        ),
    ],
)
def test_one_more_is_reported(subject: Callable[..., Subject], before: str, after: str, said: str) -> None:
    """With its place and its size."""
    source = AT_THE_LIMIT.replace(before, after)
    result = subject({"pyproject.toml": LIMITS, "src/a.py": source}).run("test_code_size")

    assert said in result.stdout, result.stdout


def test_a_property_is_one_method(subject: Callable[..., Subject]) -> None:
    """Its setter shares the name, and so do the overloads of a function."""
    source = "class A:\n" + "    @overload\n    def f(self): ...\n" * 3 + "    def g(self): ...\n"
    limits = "[tool.pytest-rhiza]\nmax-class-methods = 2\n"
    result = subject({"pyproject.toml": limits, "src/a.py": source}).run("test_code_size")

    assert "3 passed" in result.stdout, result.stdout


@pytest.mark.parametrize(("lines", "outcome"), [(69, "3 passed"), (70, "1 failed, 2 passed")])
def test_the_default_limit_of_a_function(subject: Callable[..., Subject], lines: int, outcome: str) -> None:
    """Seventy, its ``def`` line included."""
    result = subject({"src/a.py": "def f():\n" + "    f()\n" * lines}).run("test_code_size")

    assert outcome in result.stdout, result.stdout


def test_only_the_projects_own_source_is_measured(subject: Callable[..., Subject]) -> None:
    """Tests may be longer, and a template file cannot be split."""
    long = "def f():\n" + "    f()\n" * 80
    files = {"src/a.py": "", "src/b.py": long, "tests/test_a.py": long, ".rhiza/template.lock": "files:\n- src/b.py\n"}
    result = subject(files).run("test_code_size")

    assert "3 passed" in result.stdout, result.stdout
