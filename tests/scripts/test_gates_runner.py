"""``scripts/gates.py`` runs what it says and reports a failure as one.

The gates here are small Python commands, put in place of the real ones.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import Subject

from scripts import gates
from scripts.gates import GATES, Gate, main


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

    assert main([]) == 1
    out = capfd.readouterr().out
    assert "FAIL\033[0m  first" in out
    assert "PASS\033[0m  second" in out
    assert "\nit ran" in out
    assert "\ntoo late" not in out


def test_only_the_named_gates_run(gate: Callable[..., None], capfd: pytest.CaptureFixture[str]) -> None:
    """And the summary names the others."""
    gate(first=Gate((FAIL,)), second=Gate((PASS,)))

    assert main(["second"]) == 0
    assert "first (not selected)" in capfd.readouterr().out


def test_a_misspelt_gate_runs_nothing(capfd: pytest.CaptureFixture[str]) -> None:
    """It is an error, with the names there are."""
    with pytest.raises(SystemExit, match="2"):
        main(["typechek"])

    assert "no such gate: typechek. There are: lint," in capfd.readouterr().err


def test_the_list_shows_every_command(capsys: pytest.CaptureFixture[str]) -> None:
    """Without running any."""
    assert main(["--list"]) == 0

    out = capsys.readouterr().out
    assert all(command in out for gate in GATES.values() for command in gate.commands)
    assert "lowest-deps [only when named, or with --all]" in out


@pytest.mark.parametrize(("arguments", "runs"), [([], False), (["--all"], True), (["low"], True)])
def test_a_gate_that_rewrites_the_lock_has_to_be_asked_for(
    gate: Callable[..., None],
    lockfile: Path,
    capfd: pytest.CaptureFixture[str],
    arguments: list[str],
    runs: bool,
) -> None:
    """By its name or with ``--all``."""
    gate(low=Gate((PASS,), rewrites_lock=True))

    assert main(arguments) == 0
    assert ("\nit ran" in capfd.readouterr().out) is runs


def test_the_lock_is_put_back_after_a_failure(
    gate: Callable[..., None], lockfile: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """To the byte, and the environment with it (#71, #137)."""
    before = lockfile.read_bytes()
    gate(low=Gate((_python(f"open(r'{lockfile}', 'w').write('x')"), FAIL), rewrites_lock=True))

    assert main(["low"]) == 1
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
        main(["low"])
    assert lockfile.read_bytes() == before


def test_the_restore_cannot_change_the_lock() -> None:
    """A plain ``uv sync`` picked newer versions once (#137)."""
    assert gates.RESTORE_COMMAND == "uv sync --frozen"


@pytest.mark.parametrize(("no_skips", "status"), [(True, 1), (False, 0)])
def test_a_skip_fails_the_gate_that_allows_none(gate: Callable[..., None], no_skips: bool, status: int) -> None:
    """A skipped check reads as a pass (#34). The suite itself may skip."""
    gate(checks=Gate((_python("print('32 passed, 2 skipped')"),), no_skips=no_skips))

    assert main([]) == status


def test_a_gate_without_skips_passes_and_shows_its_output(
    gate: Callable[..., None], capfd: pytest.CaptureFixture[str]
) -> None:
    """The output is held back to be read, and must not get lost."""
    gate(checks=Gate((PASS,), no_skips=True))

    assert main([]) == 0
    assert "\nit ran" in capfd.readouterr().out


def test_commands_get_the_variables_and_whole_arguments(gate: Callable[..., None]) -> None:
    """The variables on top of the usual ones, and an argument with spaces in one piece."""
    good = "sys.argv[1:] == ['MIT;MIT License'] and os.environ['X'] == '1' and 'PATH' in os.environ"
    body = f"import os, sys; sys.exit(not ({good}))"
    gate(one=Gate((f'{_python(body)} "MIT;MIT License"',), env=(("X", "1"),)))

    assert main([]) == 0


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
