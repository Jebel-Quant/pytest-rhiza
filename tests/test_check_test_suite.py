"""Tests for ``checks/test_test_suite.py``.

How a test can check something or be switched off is tested on the helpers, what the check
says in whole runs.
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from pathlib import Path
from textwrap import indent

import pytest
from conftest import Subject

from pytest_rhiza._pytest_options import left_out
from pytest_rhiza._test_suite import idle_tests, switched_off

CONFTEST = """\
import pytest


def _same(a, b):
    assert a == b


def same_twice(a, b):
    _same(a, b)
    _same(b, a)


@pytest.fixture
def quiet():
    yield
    assert True
"""


def _suite(body: str) -> dict[str, str]:
    """Return a project whose only test file holds ``body``."""
    return {"tests/conftest.py": CONFTEST, "tests/test_a.py": body}


def _parsed(body: str) -> dict[str, ast.Module]:
    """Return the same project, parsed."""
    return {name: ast.parse(text) for name, text in _suite(body).items()}


def test_a_test_that_checks_something_passes() -> None:
    """Itself, through a helper that calls a helper, or through a fixture. Mentioning a skip is none."""
    bodies = [
        "def test_a():\n    'pytest.skip()'\n    with pytest.raises(pytest.skip.Exception):\n        reader.skip()\n",
        "def test_a():\n    assert 1\n",
        "async def test_a():\n    assert 1\n",
        "def test_a():\n    with pytest.raises(ValueError):\n        f()\n",
        "def test_a():\n    np.testing.assert_allclose(1, 1)\n",
        "class TestA:\n    def test_a(self):\n        self.assertEqual(1, 1)\n",
        "def test_a():\n    same_twice(1, 1)\n",
        "def test_a(quiet):\n    f()\n",
        "def test_a(*, quiet):\n    f()\n",
        "def test_a():\n    warnings.simplefilter('error', UserWarning)\n    f()\n",
        "def test_a():\n    subprocess.run(['a'], check=True)\n",
        "import other as pt\ndef test_a():\n    assert pt.skip()\n",
        "def helper():\n    f()\n",
        "class A:\n    def test(self):\n        raise AssertionError\n",
        "if A:\n    def helper():\n        def test_a():\n            f()\n",
    ]

    assert [body for body in bodies if idle_tests(_parsed(body)) or switched_off(_parsed(body))] == []


def test_a_test_that_checks_nothing_is_found() -> None:
    """By the name pytest gives it."""
    cases = [
        ("def test_a():\n    f()\n", "tests/test_a.py::test_a (line 1)"),
        ("async def test_a():\n    f()\n", "tests/test_a.py::test_a (line 1)"),
        (
            "class TestA:\n    class TestB:\n        def test_c(self):\n            f()\n",
            "tests/test_a.py::TestA::TestB::test_c (line 3)",
        ),
        ("def test_a():\n    warnings.simplefilter('ignore')\n", "tests/test_a.py::test_a (line 1)"),
        ("def test_a():\n    subprocess.run(['a'], check=False)\n", "tests/test_a.py::test_a (line 1)"),
        ("def helper():\n    f()\n\n\ndef test_a():\n    helper()\n", "tests/test_a.py::test_a (line 5)"),
        ("def test_a():\n    raise ValueError\n", "tests/test_a.py::test_a (line 1)"),
    ]

    for body, place in cases:
        assert [f"{name} (line {line})" for name, line in idle_tests(_parsed(body))] == [place], body


def test_a_test_inside_another_statement_is_found() -> None:
    """In a file and in a class, where pytest collects it too."""
    test = "{0}def test_{1}():\n{0}    f()\n"
    a, b = (test.format("    ", name) for name in "ab")
    blocks = [
        (f"if A:\n{a}else:\n{b}", [2, 5]),
        (f"if A:\n    pass\nelif B:\n{a}", [4]),
        (f"try:\n{a}except E:\n{b}", [2, 5]),
        (f"try:\n    f()\nexcept E:\n    pass\nelse:\n{a}finally:\n{b}", [6, 9]),
        (f"with A:\n{a}", [2]),
        (f"for x in y:\n{a}", [2]),
    ]

    for body, lines in blocks:
        names = ["test_a", "test_b"][: len(lines)]
        found = [(f"tests/test_a.py::{name}", line) for name, line in zip(names, lines, strict=True)]
        assert idle_tests(_parsed(body)) == found, body
        inside = [(name.replace("::", "::TestA::"), line + 1) for name, line in found]
        assert idle_tests(_parsed(f"class TestA:\n{indent(body, '    ')}")) == inside, body


def test_a_test_that_is_switched_off_is_found() -> None:
    """However it is done, by the innermost name around it."""
    cases = [
        ("def test_a():\n    assert 1\n    pytest.skip('x')\n", "tests/test_a.py::test_a (line 3)"),
        ("@pytest.mark.skipif(True, reason='x')\ndef test_a():\n    assert 1\n", "tests/test_a.py::test_a (line 1)"),
        ("from pytest import mark\n@mark.xfail\ndef test_a():\n    assert 1\n", "tests/test_a.py::test_a (line 2)"),
        ("from pytest import skip as leave\ndef test_a():\n    assert leave()\n", "tests/test_a.py::test_a (line 3)"),
        ("import pytest as pt\ndef test_a():\n    assert pt.skip()\n", "tests/test_a.py::test_a (line 3)"),
        ("import pytest as pt\n@pt.mark.skip\ndef test_a():\n    assert 1\n", "tests/test_a.py::test_a (line 2)"),
        ("import unittest as ut\n@ut.skip('x')\ndef test_a():\n    assert 1\n", "tests/test_a.py::test_a (line 2)"),
        ("import unittest\n@unittest.skip('x')\nclass TestA:\n    x = 1\n", "tests/test_a.py::TestA (line 2)"),
        (
            "class TestA:\n    def test_a(self):\n        assert self.skipTest('x')\n",
            "tests/test_a.py::TestA::test_a (line 3)",
        ),
        ("if A:\n    def test_a():\n        assert pytest.skip()\n", "tests/test_a.py::test_a (line 3)"),
        ("pytestmark = pytest.mark.skip\n", "tests/test_a.py (line 1)"),
        ("np = pytest.importorskip('numpy')\n", "tests/test_a.py (line 1)"),
    ]

    for body, place in cases:
        assert [f"{name} (line {line})" for name, line in switched_off(_parsed(body))] == [place], body


def test_a_test_that_is_never_collected_is_found() -> None:
    """In the file or class that says so. A class without tests is right to say it (#298)."""
    cases = [
        ("def test_a():\n    assert 1\ntest_a.__test__ = False\n", [("tests/test_a.py", 3)]),
        ("class TestA:\n    __test__ = False\n    def test_a(self):\n        f()\n", [("tests/test_a.py::TestA", 2)]),
        ("class A:\n    __test__: bool = False\n    def test_a(self):\n        f()\n", [("tests/test_a.py::A", 2)]),
        ("class TestA:\n    def test_a(self):\n        f()\nTestA.__test__ = False\n", [("tests/test_a.py", 4)]),
        ("__test__ = False\ndef test_a():\n    f()\n", [("tests/test_a.py", 1)]),
        ("class TestA:\n    __test__ = True\n    def test_a(self):\n        f()\n", []),
        ("class TestData:\n    __test__ = False\n    a: int\ndef test_a():\n    f()\n", []),
        ("from a import TestClient\nTestClient.__test__ = False\ndef test_a():\n    f()\n", []),
        ("def test_a():\n    a.x = False\n", []),
        ("collect_ignore = ['a.py']\n", []),
    ]

    for body, places in cases:
        assert switched_off(_parsed(body)) == places, body


def test_a_file_that_is_never_collected_is_found() -> None:
    """Only ``conftest.py`` can leave one out, in any folder, and an empty list leaves out none (#298)."""
    lines = [
        ("collect_ignore = ['test_b.py']\n", [1]),
        ("collect_ignore_glob: list[str] = ['*_b.py']\n", [1]),
        ("collect_ignore: list[str] = []\nif A:\n    collect_ignore += ['test_b.py']\n", [3]),
        ("collect_ignore = []\ncollect_ignore.append('test_b.py')\n", [2]),
        ("other = ['test_b.py']\n", []),
    ]

    for body, found in lines:
        assert [line for _, line in switched_off({"tests/a/conftest.py": ast.parse(body)})] == found, body


def _left_out(root: Path, settings: dict[str, str]) -> tuple[str, list[str]]:
    """Return what the settings leave out of a project with three test files."""
    for name, text in settings.items():
        (root / name).write_text(text, encoding="utf-8")
    found = left_out(root, ["tests/test_a.py", "tests/slow/test_b.py", "tests/slow/c/test_d.py"])
    for name in settings:
        (root / name).unlink()
    return found


def test_a_test_left_out_by_an_option_is_found(tmp_path: Path) -> None:
    """Whatever way it is written, if there is a test in it (#301)."""
    cases = [
        ("--deselect tests/test_a.py::test_a", ["tests/test_a.py::test_a"]),
        ("-ra --ignore=tests/test_a.py -q", ["tests/test_a.py"]),
        ("--ignore ./tests/slow/ --ignore=tests/slow/c", ["tests/slow"]),
        ("--ignore-glob='tests/*/test_*.py'", ["tests/slow/c/test_d.py", "tests/slow/test_b.py"]),
        ("--ignore-glob=*slow", ["tests/slow"]),
        ("--ignore=tests/data --ignore-glob=*.txt --ignore=tests/test_ --ignored=tests", []),
        ("", []),
    ]

    for options, names in cases:
        assert _left_out(tmp_path, {"pytest.ini": f"[pytest]\naddopts = {options}\n"}) == ("pytest.ini", names), options


def test_the_settings_are_those_pytest_uses(tmp_path: Path) -> None:
    """The first file with any, in pytest's order, each in its own format (#301)."""
    option = "--ignore=tests/test_a.py"
    ini, toml = f"addopts = -q\n  {option}\n", f'addopts = ["{option}"]\n'
    files = {
        "pytest.toml": f"[pytest]\n{toml}",
        ".pytest.toml": f"[pytest]\n{toml}",
        "pytest.ini": f"[pytest]\n{ini}",
        ".pytest.ini": f"[pytest]\n{ini}",
        "pyproject.toml": f"[tool.pytest]\n{toml}",
        "tox.ini": f"[pytest]\n{ini}",
        "setup.cfg": f"[tool:pytest]\n{ini}",
    }
    others = {"pyproject.toml": "[project]\n", "tox.ini": "[tox]\n", "setup.cfg": "[metadata]\n"}

    while files:
        first = next(iter(files))
        assert _left_out(tmp_path, files) == (first, ["tests/test_a.py"]), first
        del files[first]
    for text in (f"[tool.pytest.ini_options]\n{toml}", f'[tool.pytest.ini_options]\naddopts = "-q {option}"\n'):
        assert _left_out(tmp_path, {"pyproject.toml": text}) == ("pyproject.toml", ["tests/test_a.py"]), text
    for empty in ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini"):
        assert _left_out(tmp_path, {empty: "", "tox.ini": f"[pytest]\n{ini}"}) == (empty, []), empty
    assert _left_out(tmp_path, {**others, "setup.cfg": f"[tool:pytest]\n{ini}"})[0] == "setup.cfg"
    assert _left_out(tmp_path, {"pyproject.toml": "[tool.pytest]\n", "tox.ini": f"[pytest]\n{ini}"})[0] == "tox.ini"
    empty_table = {"pyproject.toml": "[tool.pytest.ini_options]\n", "tox.ini": f"[pytest]\n{ini}"}
    assert _left_out(tmp_path, empty_table) == ("pyproject.toml", [])
    assert _left_out(tmp_path, others) == ("", [])


def test_settings_that_cannot_be_read_fail(tmp_path: Path) -> None:
    """Pytest would not run there either."""
    for name, text in (("pytest.ini", "addopts = -q\n"), ("tox.ini", "[pytest]\naddopts = '\n"), ("pytest.toml", "[")):
        (tmp_path / name).write_text(text, encoding="utf-8")
        with pytest.raises(pytest.fail.Exception, match=f"cannot read pytest's settings in {name}: "):
            left_out(tmp_path, [])
        (tmp_path / name).unlink()


def test_an_option_is_reported_with_its_file_and_can_be_allowed(subject: Callable[..., Subject]) -> None:
    """By the same list as any other place (#301)."""
    options = '[tool.pytest.ini_options]\naddopts = "--deselect tests/test_a.py::test_a --ignore=tests/data"\n'
    allowed = '[tool.pytest-rhiza]\ntests-may-skip = ["tests/test_a.py"]\n'
    files = {**_suite("def test_a():\n    assert 1\n"), "tests/data/a.py": "A = 1\n"}

    subject({**files, "pyproject.toml": options}).fails(
        "test_test_suite",
        "1 place(s) that switch a test off; fix or delete it: tests/test_a.py::test_a (addopts in pyproject.toml). ",
    )
    subject({**files, "pyproject.toml": options + allowed}).passes("test_test_suite", "2 passed")


def test_both_are_reported(subject: Callable[..., Subject]) -> None:
    """Each by its own test, with the place. The project cannot fix the template's."""
    files = {
        **_suite("def test_a():\n    f()\n\n\ndef test_b():\n    assert pytest.skip()\n"),
        "tests/test_b.py": "def test_c():\n    pytest.skip()\n",
        "tests/sub/conftest.py": "collect_ignore = []\n",
        ".rhiza/template.lock": "files:\n- tests/test_b.py\n",
    }
    subject(files).fails(
        "test_test_suite",
        "2 failed",
        "1 test(s) that check nothing; add an assertion: tests/test_a.py::test_a (line 1)",
        "1 place(s) that switch a test off; fix or delete it: tests/test_a.py::test_b (line 6)",
    )


def test_an_exception_covers_all_it_holds(subject: Callable[..., Subject]) -> None:
    """A folder, a file, a class or a test."""
    body = "class TestA:\n    def test_a(self):\n        pytest.skip()\n"
    files = dict.fromkeys(("tests/sub/test_a.py", "tests/test_b.py", "tests/test_c.py", "tests/test_d.py"), body)
    names = '["tests/sub", "tests/test_b.py", "tests/test_c.py::TestA", "tests/test_d.py::TestA::test_a"]'
    settings = f"[tool.pytest-rhiza]\ntests-may-skip = {names}\ntests-without-assertion = {names}\n"
    subject({**files, "pyproject.toml": settings}).passes("test_test_suite", "2 passed")


def test_an_exception_covers_no_other_test(subject: Callable[..., Subject]) -> None:
    """And one that nothing needs has to go, or it would cover the next test of that name."""
    settings = {"pyproject.toml": '[tool.pytest-rhiza]\ntests-without-assertion = ["tests/test_a.py::test_b"]\n'}
    idle, sound = ({**_suite(f"def test_a():\n    {line}\n"), **settings} for line in ("f()", "assert 1"))

    subject(idle).fails("test_test_suite", "add an assertion: tests/test_a.py::test_a (line 1)")
    subject(sound).fails("test_test_suite", "remove from tests-without-assertion", "tests/test_a.py::test_b.")


def test_a_project_without_tests_is_unmeasured(subject: Callable[..., Subject]) -> None:
    """It asked for its tests to be judged, so strict mode does not let it pass."""
    subject({"src/a.py": ""}).passes("test_test_suite", "2 skipped")
    subject({"src/a.py": ""}).fails("test_test_suite", args=("--rhiza-strict",))
