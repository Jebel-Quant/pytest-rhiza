"""Subject-repository tests for ``checks/test_imports.py``."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

SOUND = {
    "src/demo/__init__.py": "from ._http import get\nfrom . import _http\n",
    "src/demo/_http.py": "def _open():\n    pass\n\n\ndef get():\n    _open()\n",
    "src/demo/sub/__init__.py": "",
    "src/demo/sub/_deep.py": "from .. import _http\nfrom demo import _http as same\n",
    "tests/test_demo.py": "from demo._http import get\n",
}


def test_private_modules_and_public_names_pass(subject: Callable[..., Subject]) -> None:
    """Using a private module within its package is what it is for."""
    result = subject(SOUND).run("test_imports", args=("--rhiza-strict",))

    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout, result.stdout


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
def test_a_private_name_is_reported(subject: Callable[..., Subject], file: str, line: str, named: str) -> None:
    """With its file and line, however the import is spelled."""
    result = subject({**SOUND, file: f"{line}\n"}).run("test_imports")

    assert "1 failed" in result.stdout, result.stdout
    assert f"{file}:{line.count(chr(10)) + 1}: {named}. Remove" in result.stdout, result.stdout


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
def test_what_is_not_the_projects_private_name_passes(subject: Callable[..., Subject], line: str) -> None:
    """Other packages, dunder names, text and plain imports."""
    result = subject({**SOUND, "src/demo/a.py": f"{line}\n"}).run("test_imports")

    assert result.returncode == 0, result.stdout + result.stderr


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
    result = subject({"README.md": "# Demo\n"}).run("test_imports", args=("--rhiza-strict",))

    assert "1 skipped" in result.stdout, result.stdout
