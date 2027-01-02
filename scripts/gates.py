"""The gates: every command that decides whether a change is good, and a way to run them.

``ci.yml`` runs each gate through this module too, so a local run and a CI job cannot differ.

Usage::

    python scripts/gates.py                  # every gate except lowest-deps
    python scripts/gates.py lint typecheck   # just these
    python scripts/gates.py --all            # including lowest-deps
    python scripts/gates.py --list           # the command lines, without running anything
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess  # nosec B404
import sys
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]

LOCKFILE = ROOT / "uv.lock"

RESTORE_COMMAND = "uv sync --frozen"
"""Brings the environment back in line with :data:`LOCKFILE`. A plain ``uv sync`` may rewrite it (#137)."""

_ALL_FILES = "--all-files"
"""Means all files git knows, so :func:`_commands` adds a run for the others (#89)."""


def _pinned(text: str) -> dict[str, str]:
    r"""Return the exact version of each tool in a requirements file.

    Examples:
        >>> _pinned("# why\nmypy==2.5.0\n")
        {'mypy': '2.5.0'}
    """
    lines = [line for line in text.splitlines() if line and not line.startswith("#")]
    return {name: version for name, _, version in (line.partition("==") for line in lines)}


TOOLS = _pinned((ROOT / "scripts" / "requirements.txt").read_text(encoding="utf-8"))
"""The version of every tool a gate or a workflow downloads. Dependabot updates that file (#272)."""


class Gate(NamedTuple):
    """One gate.

    Attributes:
        commands: What it runs, in order, up to the first failure. No shell is involved.
        env: Variables it sets for them.
        no_skips: Whether a skipped test fails it. A skip reads as a pass (#34).
        rewrites_lock: Whether it changes ``uv.lock``. Such a gate runs only when asked for, and
            the file is put back afterwards.
    """

    commands: tuple[str, ...]
    env: tuple[tuple[str, str], ...] = ()
    no_skips: bool = False
    rewrites_lock: bool = False


_RELEASE_FLOW = ("RHIZA_RELEASE_FLOW", "1")
"""This repo releases with ``/rhiza:release`` but has no ``.rhiza/template.yml`` to say so (#144)."""

GATES: dict[str, Gate] = {
    # xenon fails above grade B, which is a complexity of 10. It counts as radon does, so
    # comprehensions and boolean operators too, which ruff's C901 leaves out (#261).
    "lint": Gate(
        (
            f"uvx prek@{TOOLS['prek']} run {_ALL_FILES} --show-diff-on-failure",
            f"uvx xenon@{TOOLS['xenon']} --max-absolute B src scripts",
        )
    ),
    # Two checkers: `ty` reports what it can prove wrong, `mypy --strict` also demands
    # annotations (#67). Not over `tests/`, where fixtures read as untyped.
    "typecheck": Gate(
        (
            f"uv run --with ty=={TOOLS['ty']} ty check src scripts",
            f"uv run --with mypy=={TOOLS['mypy']} mypy --strict src scripts",
        )
    ),
    "docs-coverage": Gate(
        (
            f"uv run --with interrogate=={TOOLS['interrogate']} interrogate -vv --fail-under 100 "
            "--ignore-init-method --ignore-magic src tests scripts",
        )
    ),
    "deptry": Gate((f"uvx deptry@{TOOLS['deptry']} src",)),
    "security": Gate((f"uvx bandit@{TOOLS['bandit']} -r src scripts -ll -q",)),
    # Not `uvx`, under which pip-audit would audit only itself (#118).
    "audit": Gate((f"uv run --with pip-audit=={TOOLS['pip-audit']} pip-audit",)),
    # An allow list, because a deny list misses a licence that is spelled differently. The first
    # command only prints the table, for whoever has to look into a failure.
    "license": Gate(
        (
            f"uv run --with pip-licenses=={TOOLS['pip-licenses']} pip-licenses --format markdown --with-urls",
            f"uv run --with pip-licenses=={TOOLS['pip-licenses']} pip-licenses --allow-only "
            '"MIT;MIT License;BSD-2-Clause;BSD-3-Clause;Apache-2.0;Apache-2.0 OR BSD-2-Clause;DFSG approved"',
        )
    ),
    # The examples in docstrings run on their own. No file is a test file then, or pytest would also run
    # the checks in `src`.
    "test": Gate(
        (
            "uv run --group test pytest -q --doctest-modules -o python_files= src scripts",
            "uv run --group test pytest -ra -n auto "
            "--cov=src --cov=scripts --cov-report=term-missing --cov-fail-under=100",
        )
    ),
    # The lowest versions pyproject.toml allows. pytest 8.0 for one does not work (#23).
    "lowest-deps": Gate(
        (
            "uv sync --all-extras --all-groups --resolution lowest-direct",
            "uv run --all-extras --all-groups --resolution lowest-direct pytest -ra -n auto",
        ),
        rewrites_lock=True,
    ),
    # This package's own checks, on this repository. Left out are those without a subject here:
    # Cargo, Go and the documentation site.
    "rhiza-test": Gate(
        (
            "uv run --group test pytest -ra -rs --pyargs pytest_rhiza.checks.test_readme "
            "pytest_rhiza.checks.test_readme_validation pytest_rhiza.checks.test_pyproject "
            "pytest_rhiza.checks.test_release_tags pytest_rhiza.checks.test_imports "
            "pytest_rhiza.checks.test_docs::test_every_link_to_a_heading_finds_it --rhiza-strict",
        ),
        env=(("RHIZA_DOCTEST_FOLDERS", "src scripts"), _RELEASE_FLOW),
        no_skips=True,
    ),
    # From a freshly built wheel, as consumers get it: an editable install also finds what the
    # wheel leaves out (#136).
    "wheel": Gate(
        (
            "uv run --isolated --no-project --refresh-package pytest-rhiza --with . "
            "pytest -ra --pyargs pytest_rhiza.checks.test_readme pytest_rhiza.checks.test_pyproject "
            "pytest_rhiza.checks.test_release_tags --rhiza-root . --rhiza-strict",
        ),
        env=(_RELEASE_FLOW,),
    ),
}
"""Every gate, by the name of its job in ``ci.yml``. Thresholds are here and nowhere else."""


def _run(command: str, *, capture: bool = False, env: tuple[tuple[str, str], ...] = ()) -> tuple[int, str]:
    """Run one command from the repository root.

    Args:
        command: The command line.
        capture: Whether to return what it prints. Otherwise it goes straight to the terminal.
        env: Variables to add to the environment.

    Returns:
        The exit status, and the output if captured.
    """
    # The commands are constants of this module, and there is no shell to read them differently.
    done = subprocess.run(  # noqa: S603, TID251 - a gate takes as long as it takes  # nosec B603
        shlex.split(command),
        cwd=ROOT,
        check=False,
        env={**os.environ, **dict(env)},
        stdout=subprocess.PIPE if capture else None,
        encoding="utf-8",
        errors="replace",
    )
    return done.returncode, done.stdout or ""


def _commands(gate: Gate) -> list[str]:
    """Return the commands of a gate, and those once more for the files git does not know yet.

    Without the second run, ``lint`` passes on a new file that CI then rejects (#89). Outside a
    repository there is nothing to add.
    """
    scoped = [command for command in gate.commands if _ALL_FILES in command]
    listed = _run("git ls-files -z --others --exclude-standard", capture=True)[1] if scoped else ""
    files = " ".join(shlex.quote(name) for name in listed.split("\0") if name)
    return [*gate.commands, *(command.replace(_ALL_FILES, f"--files {files}") for command in scoped if files)]


def _passes(name: str, gate: Gate) -> bool:
    """Run the commands of a gate up to the first failure, and return whether there was none."""
    for command in _commands(gate):
        print(f"\n\033[1m> {name}\033[0m: {command}", flush=True)
        status, output = _run(command, capture=gate.no_skips, env=gate.env)
        print(output, end="", flush=True)
        if status != 0:
            return False
        if gate.no_skips and "skipped" in output:
            print("\033[31mA check skipped. That reads as a pass, so it fails this gate (#34).\033[0m")
            return False
    return True


def run_gate(name: str) -> bool:
    """Run one gate.

    Args:
        name: A key of :data:`GATES`.

    Returns:
        Whether it passed.
    """
    gate = GATES[name]
    if not gate.rewrites_lock:
        return _passes(name, gate)
    before = LOCKFILE.read_bytes()
    try:
        return _passes(name, gate)
    finally:
        LOCKFILE.write_bytes(before)
        print(f"\n\033[1m> {name}\033[0m: {RESTORE_COMMAND}  [uv.lock is as it was]", flush=True)
        _run(RESTORE_COMMAND)


def _print_list() -> None:
    """Print the command lines of every gate."""
    for name, gate in GATES.items():
        print("\n    ".join([f"{name}{' [only when named, or with --all]' * gate.rewrites_lock}", *gate.commands]))


def _print_summary(results: dict[str, bool]) -> None:
    """Print one line for each gate, those that did not run included."""
    print("\n\033[1msummary\033[0m")
    for name in GATES:
        verdict = {True: "\033[32mPASS\033[0m", False: "\033[31mFAIL\033[0m", None: "----"}[results.get(name)]
        print(f"  {verdict}  {name}{'' if name in results else ' (not selected)'}")


def main(argv: list[str] | None = None) -> int:
    """Run the selected gates, all of them even after one fails.

    Args:
        argv: The arguments, by default those of the command line.

    Returns:
        0 if every gate passed, otherwise 1. A gate that does not exist exits with 2.
    """
    parser = argparse.ArgumentParser(prog="scripts/gates.py", description="Run the gates, as CI does.")
    parser.add_argument("gates", nargs="*", metavar="gate", help=", ".join(GATES))
    parser.add_argument("--all", action="store_true", help="also run the gates that rewrite uv.lock for a while")
    parser.add_argument("--list", action="store_true", help="print the command lines instead of running them")
    args = parser.parse_args(argv)

    if args.list:
        _print_list()
        return 0
    if unknown := set(args.gates) - set(GATES):
        parser.error(f"no such gate: {', '.join(sorted(unknown))}. There are: {', '.join(GATES)}")

    results = {
        name: run_gate(name)
        for name, gate in GATES.items()
        if name in args.gates or (not args.gates and (args.all or not gate.rewrites_lock))
    }
    _print_summary(results)
    return 0 if all(results.values()) else 1


if __name__ == "__main__":  # pragma: no cover - exercised by running the script, not the suite
    sys.exit(main())
