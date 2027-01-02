"""Tests for ``checks/test_imports.py``.

How an import can be written is tested on the helpers, what the check says in whole runs.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Callable
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path

import pytest
from conftest import Subject

from pytest_rhiza._import_graph import cycles, import_graph, module_names, platform_conditions
from pytest_rhiza._imports import private_imports
from pytest_rhiza._source_folder import excluded_files, read_rhiza_env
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


def _circles(tmp_path: Path, files: dict[str, str]) -> tuple[list[str], list[str]]:
    """Return the import cycles of a project, as the checks print them: on loading, and through functions."""
    Subject(tmp_path).write(files)
    source = tmp_path / "src"
    trees = parsed_files(tmp_path, [source, tmp_path / "tests"], strict=True)
    names = module_names([file for file in trees if file.is_relative_to(source)], [source])
    found = cycles(import_graph(trees, names, [source]))
    return [" -> ".join(circle) for circle in found.on_loading], [" -> ".join(circle) for circle in found.in_functions]


def test_private_modules_and_public_names_pass(subject: Callable[..., Subject]) -> None:
    """Using a private module within its package is what it is for.

    What the project cannot fix is left out: template files with a warning, hidden folders without one.
    """
    bad = "from demo._http import _open\n"
    lock = {".rhiza/template.lock": "files:\n- tests/test_synced.py\n"}
    subject({**SOUND, "tests/test_synced.py": bad, "tests/.cache/a.py": bad, **lock}).passes(
        "test_imports",
        *("3 passed, 1 skipped", "no import-layers in [tool.pytest-rhiza]", "1 of 6 files not checked"),
        args=("--rhiza-strict",),
    )


def test_a_private_name_is_found(tmp_path: Path) -> None:
    """With its line, however the import is spelled."""
    cases = [
        ("src/demo/a.py", "from ._http import _open", "_open from ._http"),
        ("src/demo/a.py", "from ._http import _open as open_it", "_open from ._http"),
        ("src/demo/a.py", "from ._http import __open", "__open from ._http"),
        ("src/demo/a.py", "from demo._http import get, _open", "_open from demo._http"),
        ("src/demo/a.py", "from . import _missing", "_missing from ."),
        ("src/demo/sub/a.py", "from .._http import _open", "_open from .._http"),
        ("src/demo/a.py", "if True:\n    from ._http import _open", "_open from ._http"),
        ("tests/test_a.py", "from demo._http import _open", "_open from demo._http"),
        ("tests/test_a.py", "from tests.test_demo import _help", "_help from tests.test_demo"),
        ("tests/test_a.py", "from test_demo import _help", "_help from test_demo"),
    ]

    for file, line, named in cases:
        assert _private(tmp_path, file, f"{line}\n") == [(line.count("\n") + 1, named)], line


def test_everything_is_listed_in_one_run(subject: Callable[..., Subject]) -> None:
    """Each name of a long import on its own line, both kinds of cycle, and a template that is no valid Python."""
    files = {
        **SOUND,
        **_package(a="import demo.b\n", b="import demo.a\n", c="import demo.d\n", d="import demo.c\n"),
        **_package(e="import demo.f\n", f="def f():\n    import demo.e\n"),
        "src/demo/job.py": "import {{ name }}\n",
        "src/demo/z.py": "from ._http import (\n    _open,\n    get,\n    _close,\n)\n",
    }
    subject(files).fails(
        "test_imports",
        "2 private name(s)",
        "src/demo/z.py:2: _open",
        "src/demo/z.py:4: _close",
        f"not valid for Python {sys.version_info.major}.{sys.version_info.minor}: src/demo/job.py",
        "2 import cycle(s): demo.a -> demo.b -> demo.a; demo.c -> demo.d -> demo.c.",
        "1 import cycle(s) through an import inside a function: demo.e -> demo.f -> demo.e.",
    )


def test_what_is_not_the_projects_private_name_passes(tmp_path: Path) -> None:
    """Other packages, dunder names, text and plain imports."""
    lines = [
        "from _pytest.monkeypatch import MonkeyPatch",
        "from hypothesis import _private",
        "from demo_plugin._http import _open",
        "from demo import __version__",
        '"""from ._http import _open"""',
        "import demo._http",
    ]

    assert _private(tmp_path, "src/demo/a.py", "\n".join(lines)) == []


def test_the_gettext_name_passes(tmp_path: Path) -> None:
    """The conventional spelling of gettext is a single underscore."""
    Subject(tmp_path).write({"src/demo/i18n.py": "from gettext import gettext as _\n"})
    assert _private(tmp_path, "src/demo/use.py", "from demo.i18n import _\n") == []


@pytest.mark.parametrize("suffix", [".pyi", ".so", ".abi3.so", ".pyd", EXTENSION_SUFFIXES[0]])
def test_a_private_module_can_be_a_stub_or_extension(tmp_path: Path, suffix: str) -> None:
    """Only the import of a private name from inside the module should fail."""
    Subject(tmp_path).write({f"src/demo/_core{suffix}": ""})
    text = "from . import _core\nfrom demo import _core as core\nfrom demo._core import _get\n"
    assert _private(tmp_path, "src/demo/use.py", text) == [(3, "_get from demo._core")]


def _package(**modules: str) -> dict[str, str]:
    """Return a package ``demo`` with these modules; ``sub__a`` is ``demo/sub/a.py``."""
    files = {f"src/demo/{name.replace('__', '/')}.py": text for name, text in modules.items()}
    packages = {f"{file.rpartition('/')[0]}/__init__.py": "" for file in files}
    return {**packages, "src/demo/__init__.py": "", **files}


def test_a_cycle_is_found(tmp_path: Path) -> None:
    """However the imports are spelled, and wherever they stand."""
    pairs = [
        ("from demo import b", "from demo import a"),
        ("import demo.b", "import demo.a as x"),
        ("from . import b", "from .a import f"),
        ("class A:\n    try:\n        import demo.b\n    finally:\n        pass", "import demo.a"),
        ("from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    pass\nelse:\n    import demo.b", "import demo.a"),
        ("if not FAST:\n    pass\nelse:\n    import demo.b", "import demo.a"),
    ]
    package = {**_package(a="from demo import version\n"), "src/demo/__init__.py": "from .a import x\nversion = 1\n"}
    three = _package(a="from .c import x\n", b="from .a import x\n", c="from .b import x\n")
    cases = [
        *((_package(a=a, b=b), "demo.a -> demo.b -> demo.a") for a, b in pairs),
        (three, "demo.a -> demo.c -> demo.b -> demo.a"),
        (_package(sub__a="from .. import b\n", b="from .sub import a\n"), "demo.b -> demo.sub.a -> demo.b"),
        (package, "demo -> demo.a -> demo"),
    ]

    for number, (files, circle) in enumerate(cases):
        assert _circles(tmp_path / str(number), files) == ([circle], []), files


def test_a_cycle_through_a_function_is_told_apart(tmp_path: Path) -> None:
    """Every circle is reported once, as the worse kind if it is both."""
    inside = "def f():\n    import demo.{}\n"
    method = "class A:\n    async def f(self):\n        if self:\n            import demo.b\n"
    pair = "demo.a -> demo.b -> demo.a"
    cases: list[tuple[dict[str, str], tuple[list[str], list[str]]]] = [
        (_package(a=inside.format("b"), b="import demo.a\n"), ([], [pair])),
        (_package(a=method, b=inside.format("a")), ([], [pair])),
        (_package(a="import demo.b\n" + inside.format("b"), b="import demo.a\n"), ([pair], [])),
        (
            _package(a="import demo.b\n" + inside.format("c"), b="import demo.a\n", c="import demo.a\n"),
            ([pair], ["demo.a -> demo.c -> demo.a"]),
        ),
    ]

    for number, (files, found) in enumerate(cases):
        assert _circles(tmp_path / str(number), files) == found, files


def test_a_cycle_on_some_systems_only_says_so(tmp_path: Path) -> None:
    """With the condition as it is written, and only if no import makes the same circle everywhere."""
    windows = "if sys.platform == 'win32':\n    import demo.b\n"
    nested = "if os.name == 'nt':\n    if FAST:\n        import demo.b\n"
    chain = "if os.name == 'nt':\n    pass\nelif platform.system() == 'Darwin':\n    import demo.b\n"
    back = "import demo.a\n"
    cases = [
        (windows, back, ["sys.platform == 'win32'"]),
        (windows, windows.replace("demo.b", "demo.a"), ["sys.platform == 'win32'"]),
        (
            windows,
            "if WIN and os.name == 'nt':\n    import demo.a\n",
            ["sys.platform == 'win32'", "WIN and os.name == 'nt'"],
        ),
        (nested, back, ["os.name == 'nt'"]),
        (chain, back, ["platform.system() == 'Darwin'"]),
        ("if os.name == 'nt':\n    pass\nelse:\n    import demo.b\n", back, ["not (os.name == 'nt')"]),
        (windows + nested, back, ["sys.platform == 'win32' or os.name == 'nt'"]),
        (windows + "import demo.b\n", back, []),
        (windows + "def f():\n    import demo.b\n", back, []),
        ("if sys.version_info > (3, 12):\n    import demo.b\n", back, []),
    ]

    for number, (a, b, conditions) in enumerate(cases):
        folder = tmp_path / str(number)
        Subject(folder).write(_package(a=a, b=b))
        trees = parsed_files(folder, [folder / "src"], strict=True)
        graph = import_graph(trees, module_names(list(trees), [folder / "src"]), [folder / "src"])
        assert [platform_conditions(circle, graph) for circle in cycles(graph).on_loading] == [conditions], (a, b)


def test_the_report_names_the_system_of_a_cycle(subject: Callable[..., Subject]) -> None:
    """For both kinds of cycle, and not for one that exists everywhere."""
    windows = "if os.name == 'nt':\n    import demo.{}\n"
    files = _package(
        a=windows.format("b"),
        b="import demo.a\n",
        c="import demo.d\n",
        d="import demo.c\n",
        e=windows.format("f"),
        f="def f():\n    import demo.e\n",
        g=windows.format("h"),
        h="if WIN or sys.platform == 'win32':\n    import demo.g\n",
    )
    subject({**SOUND, **files}).fails(
        "test_imports",
        "demo.a -> demo.b -> demo.a (only if os.name == 'nt'); demo.c -> demo.d -> demo.c; ",
        "demo.g -> demo.h -> demo.g (only if (os.name == 'nt') and (WIN or sys.platform == 'win32')).",
        "demo.e -> demo.f -> demo.e (only if os.name == 'nt').",
    )


def test_what_is_no_cycle_passes(tmp_path: Path) -> None:
    """Annotations, two ways to one module, and names that only look like the project's."""
    projects = [
        _package(a="import typing\nif typing.TYPE_CHECKING:\n    import demo.b\n", b="import demo.a\n"),
        _package(
            a="from t import TYPE_CHECKING\nif not TYPE_CHECKING:\n    pass\nelse:\n    import demo.b\n",
            b="import demo.a\n",
        ),
        _package(a="import demo.b\nimport demo.c\n", b="import demo.c\n", c=""),
        _package(logging="from .a import x\n", a="import logging\n"),
        {**_package(a="from demo import *\n"), "src/demo/__init__.py": "from . import __doc__\n"},
        {**_package(a="from tests import b\n"), "tests/b.py": "import demo.a\n"},
    ]

    for number, files in enumerate(projects):
        assert _circles(tmp_path / str(number), files) == ([], []), files


def test_the_configured_source_folders_are_read(subject: Callable[..., Subject]) -> None:
    """One that is a package itself has its name in the imports."""
    files = {
        "demo/__init__.py": "",
        "demo/a.py": "from demo import b\n",
        "demo/b.py": "from . import a\n",
        "utils/a.py": "from b import _x\n",
        "utils/b.py": "_x = 1\n",
    }
    subject(files).fails(
        "test_imports",
        "demo.a -> demo.b -> demo.a",
        "utils/a.py:1: _x from b",
        env={"RHIZA_DOCTEST_FOLDERS": "demo utils"},
    )


def _layered(layers: str, **modules: str) -> dict[str, str]:
    """Return a package ``demo`` with these layers and modules."""
    return {**_package(**modules), "pyproject.toml": f"[tool.pytest-rhiza]\nimport-layers = {layers}\n"}


def test_imports_of_lower_layers_pass(subject: Callable[..., Subject]) -> None:
    """With or without the package in front; within one part everything may be imported."""
    for layers in ('[["low"], ["high", "sub"]]', '[["demo.low"], ["demo.high"], ["demo.sub"]]'):
        files = _layered(
            layers, low="", high="from demo import low\n", sub__a="from . import b\nfrom .. import low\n", sub__b=""
        )
        subject(files).passes("test_imports", "4 passed")


@pytest.mark.parametrize(
    ("layers", "said"),
    [
        ('[["low"], ["high"]]', ["src/demo/low.py:2: demo.low (layer 1) imports demo.high (layer 2)"]),
        ('[["low", "high"]]', ["src/demo/low.py:2: demo.low (layer 1) imports demo.high (layer 1)"]),
        (
            '[["high"], ["gone", "high"]]',
            [
                "'demo.low' is not listed",
                "'gone' is listed but does not exist",
                "'high' is listed more than once, or inside another part",
            ],
        ),
    ],
    ids=["up", "sideways", "wrong-list"],
)
def test_a_wrong_layer_is_reported(subject: Callable[..., Subject], layers: str, said: list[str]) -> None:
    """An import that leads up or sideways, and a list that does not fit the project."""
    subject(_layered(layers, low="'x'\nimport demo.high\n", high="")).fails("test_imports", "1 failed", *said)


def test_other_packages_are_left_out_of_the_layers(subject: Callable[..., Subject]) -> None:
    """The list is about one package, unless it names parts of both."""
    other = {"src/other/__init__.py": "", "src/other/low.py": "", "src/other/new.py": ""}
    subject({**_layered('[["demo.low"]]', low=""), **other}).passes("test_imports")
    said = "'low' is in more than one package: write the package in front"
    subject({**_layered('[["low"]]', low=""), **other}).fails("test_imports", said)


def test_a_file_that_is_not_valid_python_is_named(subject: Callable[..., Subject]) -> None:
    """Strict mode fails, unless the project says it is data (#287)."""
    test = "def test_a():\n    assert 1\n"
    project = subject(
        {"src/a.py": "x = 1\n", "src/job.py": "import {{ a }}\n", "tests/test_a.py": test, "tests/b.py": "def f(:\n"}
    )
    version = f"not valid for Python {sys.version_info.major}.{sys.version_info.minor}: "
    strict, one, both = (
        ("--rhiza-strict",),
        *({"RHIZA_DOCTEST_EXCLUDE": data} for data in ("src/job.py", "src/job.py tests/b.py")),
    )

    project.passes("test_imports", "3 passed, 1 skipped", f"are {version}src/job.py, tests/b.py")
    output = project.fails("test_imports", f"{version}src/job.py, tests/b.py. Name files that are data", args=strict)
    assert "passed" not in output, output
    project.fails("test_imports", f"{version}tests/b.py. ", args=strict, env=one)
    project.passes("test_imports", "3 passed, 1 skipped", f"are {version}src/job.py, tests/b.py", args=strict, env=both)


def test_code_for_a_newer_python_is_not_called_invalid(subject: Callable[..., Subject]) -> None:
    """The message names the Python that could not read it, since the project may need a newer one."""
    project = subject({"src/a.py": "x = 1\n", "src/new.py": "type Number = int | float\n"})
    output = project.passes("test_imports", "3 passed, 1 skipped")

    unread = "not checked, because they are not valid for Python 3.11: src/new.py"
    assert (unread in output) == (sys.version_info < (3, 12)), output
    assert "not valid Python" not in output, output


def test_a_missing_source_folder_is_named(subject: Callable[..., Subject]) -> None:
    """Strict mode fails, and otherwise it is a warning."""
    files = {"lib/a.py": "", "tests/test_a.py": ""}
    default, misspelt = subject(files), subject({**files, ".rhiza/.env": "SOURCE_FOLDER=lbi\n"})
    several = {"RHIZA_DOCTEST_FOLDERS": "lib typo"}

    for project, env, name in ((default, None, "src"), (misspelt, None, "lbi"), (default, several, "typo")):
        said = f"source folder(s) not found: {name}"
        strict = project.fails("test_imports", said, args=("--rhiza-strict",), env=env)
        assert "passed" not in strict, strict
        assert "skipped" not in strict, strict
        project.passes("test_imports", said, "3 passed, 1 skipped", env=env)


def test_the_env_file_is_read_leniently(tmp_path: Path) -> None:
    """A line that cannot be read is passed over (#53), and a comment may hold a ``=`` (#216)."""
    env = tmp_path / ".env"
    env.write_text('# SOURCE_FOLDER=old\n#A=1\n\nBROKEN\n=novalue\nexport SOURCE_FOLDER="lib"\n', encoding="utf-8")

    assert read_rhiza_env(env) == {"SOURCE_FOLDER": "lib"}


def test_a_file_can_be_called_data_in_any_spelling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The setting and the walk mean the same file, however either is spelled (#231)."""
    (tmp_path / "lib").mkdir()
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "job.py").touch()
    files = ["src/pkg/job.py", "./src/pkg/job.py", "src//pkg/job.py", "lib/../src/pkg/job.py"]
    others = ["src/pkg/../pkg/job.py", "src/*/job.py", "src/**/job.py", "src/pkg", "src/pkg/"]

    for folder in (tmp_path / name for name in ("src", "./src", "lib/../src", "src/../src")):
        for entry in [*files, *others]:
            monkeypatch.setenv("RHIZA_DOCTEST_EXCLUDE", entry)
            assert excluded_files(tmp_path, [folder]) == set(folder.rglob("*.py")), (folder, entry)


def test_only_python_files_in_the_folders_can_be_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing else is read (#225), nor a file reached through a folder (#231)."""
    (tmp_path / "src" / "odd.py").mkdir(parents=True)
    (tmp_path / "src" / "notes.txt").touch()
    (tmp_path / "conf.py").touch()
    monkeypatch.setenv("RHIZA_DOCTEST_EXCLUDE", "src/odd.py src/notes.txt src/../conf.py /etc")

    assert excluded_files(tmp_path, [tmp_path / "src"]) == set()
