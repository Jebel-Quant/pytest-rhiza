"""Tests for ``scripts/gates.py`` and ``scripts/planted_bugs.py``."""

from __future__ import annotations

import ast
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import Subject

from scripts import gates, planted_bugs
from scripts.gates import GATES, Gate
from scripts.planted_bugs import TESTS, bugs_in, suite_passes

# ``scripts/gates.py`` runs what it says and reports a failure as one.
#
# The gates here are small Python commands, put in place of the real ones.


def _python(body: str) -> str:
    """Return a command line that runs some Python."""
    return f'"{sys.executable}" -c "{body}"'


PASS, FAIL = _python("print('it ran')"), _python("raise SystemExit(1)")


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Return a function that replaces the gates by the ones it is given."""

    def replace(**by_name: Gate) -> None:
        """Replace them."""
        monkeypatch.setattr(gates, "GATES", by_name)

    return replace


@pytest.fixture
def lockfile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return a stand-in for ``uv.lock``, whose restore only prints."""
    path = tmp_path / "uv.lock"
    path.write_bytes(b"revision = 5\n")
    monkeypatch.setattr(gates, "LOCKFILE", path)
    monkeypatch.setattr(gates, "RESTORE_COMMAND", _python("print('restored')"))
    return path


def test_every_gate_runs_even_after_one_fails(gate: Callable[..., None], capfd: pytest.CaptureFixture[str]) -> None:
    """Within a gate the first failure is the last command."""
    gate(first=Gate((FAIL, _python("print('too late')"))), second=Gate((PASS,)))

    assert gates.main([]) == 1
    out = capfd.readouterr().out
    assert "FAIL\033[0m  first" in out
    assert "PASS\033[0m  second" in out
    assert "\nit ran" in out
    assert "\ntoo late" not in out


def test_only_the_named_gates_run(gate: Callable[..., None], capfd: pytest.CaptureFixture[str]) -> None:
    """And the summary names the others."""
    gate(first=Gate((FAIL,)), second=Gate((PASS,)))

    assert gates.main(["second"]) == 0
    assert "first (not selected)" in capfd.readouterr().out


def test_a_misspelt_gate_runs_nothing(capfd: pytest.CaptureFixture[str]) -> None:
    """It is an error, with the names there are."""
    with pytest.raises(SystemExit, match="2"):
        gates.main(["typechek"])

    assert "no such gate: typechek. There are: lint," in capfd.readouterr().err


def test_the_list_shows_every_command(capsys: pytest.CaptureFixture[str]) -> None:
    """Without running any."""
    assert gates.main(["--list"]) == 0

    out = capsys.readouterr().out
    assert all(command in out for gate in GATES.values() for command in gate.commands)
    assert "lowest-deps [only when named, or with --all]" in out


def test_a_gate_that_rewrites_the_lock_has_to_be_asked_for(
    gate: Callable[..., None], lockfile: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """By its name or with ``--all``."""
    gate(low=Gate((PASS,), rewrites_lock=True))

    for arguments, runs in (([], False), (["--all"], True), (["low"], True)):
        assert gates.main(arguments) == 0
        assert ("\nit ran" in capfd.readouterr().out) is runs, arguments


def test_the_lock_is_put_back_after_a_failure(
    gate: Callable[..., None], lockfile: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """To the byte, and the environment with it (#71, #137)."""
    before = lockfile.read_bytes()
    gate(low=Gate((_python(f"open(r'{lockfile}', 'w').write('x')"), FAIL), rewrites_lock=True))

    assert gates.main(["low"]) == 1
    assert lockfile.read_bytes() == before
    assert "\nrestored" in capfd.readouterr().out


def test_the_lock_is_put_back_after_an_interruption(
    gate: Callable[..., None], lockfile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ctrl-C is no failure of a command, and takes another way out."""

    def interrupt(*_: object) -> bool:
        """Damage the lock and stop."""
        lockfile.write_text("x", encoding="utf-8")
        raise KeyboardInterrupt

    before = lockfile.read_bytes()
    gate(low=Gate((PASS,), rewrites_lock=True))
    monkeypatch.setattr(gates, "_passes", interrupt)

    with pytest.raises(KeyboardInterrupt):
        gates.main(["low"])
    assert lockfile.read_bytes() == before


def test_the_restore_cannot_change_the_lock() -> None:
    """A plain ``uv sync`` picked newer versions once (#137)."""
    assert gates.RESTORE_COMMAND == "uv sync --frozen"


def test_a_skip_fails_the_gate_that_allows_none(gate: Callable[..., None]) -> None:
    """A skipped check reads as a pass (#34). The suite itself may skip."""
    skipping = (_python("print('32 passed, 2 skipped')"),)
    gate(checks=Gate(skipping, no_skips=True), suite=Gate(skipping))

    assert (gates.main(["checks"]), gates.main(["suite"])) == (1, 0)


def test_a_gate_without_skips_passes_and_shows_its_output(
    gate: Callable[..., None], capfd: pytest.CaptureFixture[str]
) -> None:
    """The output is held back to be read, and must not get lost."""
    gate(checks=Gate((PASS,), no_skips=True))

    assert gates.main([]) == 0
    assert "\nit ran" in capfd.readouterr().out


def test_commands_get_the_variables_and_whole_arguments(gate: Callable[..., None]) -> None:
    """The variables on top of the usual ones, and an argument with spaces in one piece."""
    good = "sys.argv[1:] == ['MIT;MIT License'] and os.environ['X'] == '1' and 'PATH' in os.environ"
    body = f"import os, sys; sys.exit(not ({good}))"
    gate(one=Gate((f'{_python(body)} "MIT;MIT License"',), env=(("X", "1"),)))

    assert gates.main([]) == 0


def test_files_git_does_not_know_get_a_run_of_their_own(
    gate: Callable[..., None], subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Those git ignores do not, and without new files nothing runs twice (#89)."""
    repo = subject({".gitignore": "junk.txt\n"})
    monkeypatch.setattr(gates, "ROOT", repo.path)
    check = Gate(("check --all-files", "other"))

    assert gates._commands(check) == ["check --all-files", "other"]
    repo.write({"junk.txt": "", "two words.py": ""})
    assert gates._commands(check) == ["check --all-files", "other", "check --files 'two words.py'"]
    monkeypatch.setattr(gates, "ROOT", tmp_path)
    assert gates._commands(check) == ["check --all-files", "other"]


# The script that measures the tests, which has to be right about what it measures.
#
# Two mistakes would make its number worthless and still look fine: planting something that is
# no bug, and counting a run that fails for another reason as a bug noticed. Its first version
# made the second one, for every bug in the Cargo and Go checks.
#
# ``main`` is run on a package of a few lines, so that these tests take seconds. It has to be
# called ``pytest_rhiza`` and hold a plugin, because the installed entry point names both.

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "pytest_rhiza"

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


def test_each_kind_of_bug() -> None:
    """Exactly one is planted, in exactly the right place."""
    cases = [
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
    ]

    for before, after in cases:
        assert [bug.source for bug in bugs_in("m.py", before)] == [after]


def test_what_is_left_alone() -> None:
    """A chain has no single opposite, and Python 3.11 misplaces what is in an f-string."""
    sources = ["x = a < b < c", "x = f'{a == b}'", "def f():\n    return 1", "x = a + b", "pass"]

    assert [source for source in sources if bugs_in("m.py", source)] == []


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
    assert not [name for names in TESTS.values() for name in names if not (Path(__file__).parent / name).is_file()]


def test_a_noticed_bug_is_counted(checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The checkout is as it was afterwards."""
    (checkout / "tests" / "test_size.py").write_text(GOOD_TEST, encoding="utf-8")

    assert planted_bugs.main([]) == 0
    assert "1 of 1 planted bugs noticed (100%)" in capsys.readouterr().out
    assert (checkout / "src" / "pytest_rhiza" / "_size.py").read_text(encoding="utf-8") == MODULE


def test_a_missed_bug_is_listed_and_fails(checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """These tests run every line, so coverage would call them complete."""
    (checkout / "tests" / "test_size.py").write_text(BLIND_TEST, encoding="utf-8")

    assert planted_bugs.main([]) == 1
    printed = capsys.readouterr()
    assert "missed  src/pytest_rhiza/_size.py:2  n > 10  ->  (n >= 10)" in printed.out
    assert "at least 90% have to be noticed" in printed.err


def test_tests_that_fail_anyway_measure_nothing(checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Without this every bug would count as noticed."""
    (checkout / "tests" / "test_size.py").write_text(FAILING_TEST, encoding="utf-8")

    assert planted_bugs.main([]) == 2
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
