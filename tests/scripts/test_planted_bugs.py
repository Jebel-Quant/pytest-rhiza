"""The script that measures the tests, which has to be right about what it measures.

Two mistakes would make its number worthless and still look fine: planting something that is
no bug, and counting a run that fails for another reason as a bug noticed. Its first version
made the second one, for every bug in the Cargo and Go checks.

``main`` is run on a package of a few lines, so that these tests take seconds. It has to be
called ``pytest_rhiza`` and hold a plugin, because the installed entry point names both.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

from scripts import planted_bugs
from scripts.planted_bugs import TESTS, bugs_in, main, suite_passes

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "pytest_rhiza"

NOTHING_TO_PLANT = {"__init__.py", "checks/__init__.py", "_toml.py", "_notices.py"}

MODULE = "def is_big(n):\n    return n > 10\n"
GOOD_TEST = "from pytest_rhiza._size import is_big\n\n\ndef test_it():\n    assert not is_big(10)\n"
BLIND_TEST = "from pytest_rhiza._size import is_big\n\n\ndef test_it():\n    is_big(10)\n"
FAILING_TEST = "def test_it():\n    assert False\n"


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the script at a small checkout whose one module is ``_size.py``."""
    package = tmp_path / "src" / "pytest_rhiza"
    package.mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    for name in ("__init__.py", "plugin.py"):
        (package / name).touch()
    (package / "_size.py").write_text(MODULE, encoding="utf-8")
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    monkeypatch.setattr(planted_bugs, "ROOT", tmp_path)
    monkeypatch.setattr(planted_bugs, "COPIED", ("src", "tests", "pytest.ini"))
    monkeypatch.setattr(planted_bugs, "TESTS", {"_size.py": ("test_size.py",)})
    return tmp_path


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("x = a == b", "x = (a != b)"),
        ("x = a < b", "x = (a <= b)"),
        ("x = a not in b", "x = (a in b)"),
        ("x = a is None", "x = (a is not None)"),
        ("x = a and b and c", "x = (a or b or c)"),
        ("x = a or b", "x = (a and b)"),
        ("x = not a", "x = bool(a)"),
        ("x = 'é', a > b", "x = 'é', (a >= b)"),
        ("def f():\n    return True", "def f():\n    return False"),
        ("for a in b:\n    continue", "for a in b:\n    pass"),
    ],
)
def test_each_kind_of_bug(before: str, after: str) -> None:
    """Exactly one is planted, in exactly the right place."""
    assert [bug.source for bug in bugs_in("m.py", before)] == [after]


@pytest.mark.parametrize("source", ["x = a < b < c", "x = f'{a == b}'", "def f():\n    return 1", "x = a + b", "pass"])
def test_what_is_left_alone(source: str) -> None:
    """A chain has no single opposite, and Python 3.11 misplaces what is in an f-string."""
    assert bugs_in("m.py", source) == []


def test_every_bug_in_the_package_is_a_change_that_still_parses() -> None:
    """One that did not would fail every test, and count as noticed."""
    bugs = planted_bugs.all_bugs()

    assert {bug.module for bug in bugs} == set(TESTS)
    for bug in bugs:
        original = (PACKAGE / bug.module).read_text(encoding="utf-8")
        assert ast.dump(ast.parse(bug.source)) != ast.dump(ast.parse(original)), bug[:4]


def test_every_module_is_measured() -> None:
    """A new module has to name its tests, or be listed as holding nothing to plant."""
    modules = {path.relative_to(PACKAGE).as_posix() for path in PACKAGE.rglob("*.py")}

    assert modules == set(TESTS) | NOTHING_TO_PLANT
    assert not [name for name in NOTHING_TO_PLANT if bugs_in(name, (PACKAGE / name).read_text(encoding="utf-8"))]
    assert not [name for names in TESTS.values() for name in names if not (Path(__file__).parents[1] / name).is_file()]


def test_a_noticed_bug_is_counted(checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The checkout is as it was afterwards."""
    (checkout / "tests" / "test_size.py").write_text(GOOD_TEST, encoding="utf-8")

    assert main([]) == 0
    assert "1 of 1 planted bugs noticed (100%)" in capsys.readouterr().out
    assert (checkout / "src" / "pytest_rhiza" / "_size.py").read_text(encoding="utf-8") == MODULE


def test_a_missed_bug_is_listed_and_fails(checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """These tests run every line, so coverage would call them complete."""
    (checkout / "tests" / "test_size.py").write_text(BLIND_TEST, encoding="utf-8")

    assert main([]) == 1
    printed = capsys.readouterr()
    assert "missed  src/pytest_rhiza/_size.py:2  n > 10  ->  (n >= 10)" in printed.out
    assert "at least 90% have to be noticed" in printed.err


def test_tests_that_fail_anyway_measure_nothing(checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Without this every bug would count as noticed."""
    (checkout / "tests" / "test_size.py").write_text(FAILING_TEST, encoding="utf-8")

    assert main([]) == 2
    assert "tests fail with no bug planted, for: _size.py" in capsys.readouterr().err


def test_running_out_of_time_is_noticing(checkout: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A bug can make a loop endless."""
    (checkout / "tests" / "test_size.py").write_text(GOOD_TEST, encoding="utf-8")

    def never_finishes(argv: list[str], **kwargs: object) -> None:
        """Stand in for a run that has to be stopped."""
        raise subprocess.TimeoutExpired(argv, planted_bugs.TIMEOUT)

    monkeypatch.setattr(planted_bugs.subprocess, "run", never_finishes)

    assert not suite_passes("_size.py", None)


def test_a_check_is_not_run_on_this_repository(checkout: Path) -> None:
    """Given the module, pytest would run the check itself, and one for Cargo always fails here."""
    checks = checkout / "src" / "pytest_rhiza" / "checks"
    checks.mkdir()
    (checks / "test_other.py").write_text(FAILING_TEST, encoding="utf-8")
    (checkout / "tests" / "test_size.py").write_text(GOOD_TEST, encoding="utf-8")
    planted_bugs.TESTS["checks/test_other.py"] = ("test_size.py",)

    assert suite_passes("checks/test_other.py", None)
