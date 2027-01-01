"""The ``pytest-rhiza`` command: a report on any Python project, without installing anything in it.

``uvx pytest-rhiza PATH`` runs the checks that only *read* a project. It never runs the project's
own code: ``uvx`` has none of the project's dependencies, and the project may be a stranger's. So
the checks that import it or run its examples are left out, its ``conftest.py`` is not loaded, and
its pytest settings are not read. Given a URL, it does the same to a clone it deletes afterwards.

By default it reports what is a mistake in any project. Most projects also break rules that are
only rhiza's conventions, such as a ``test`` dependency group; ``--all`` adds those.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import tomllib
from collections.abc import Generator
from pathlib import Path

import pytest

from pytest_rhiza._notices import RhizaWarning
from pytest_rhiza._process import GIT, GIT_LOCATION_ENV, run
from pytest_rhiza._skips import PREFIX, STRICT_ENV, is_unmeasured
from pytest_rhiza._source_folder import DOCTEST_FOLDERS_ENV

CHECKS = "pytest_rhiza.checks."

_README = "test_readme_validation::TestReadmeTestEdgeCases::"

MISTAKES = (
    "test_docs",
    "test_imports::test_no_import_cycles",
    "test_imports::test_imports_point_to_lower_layers",
    "test_pyproject::TestPyprojectToml::test_pyproject_toml_is_valid_toml",
    "test_pyproject::TestGitTagVersion::test_pyproject_version_is_not_behind_the_latest_tag",
    "test_readme::TestReadmeBashFragments",
    f"{_README}test_readme_pycon_fences_parse",
    "test_release_tags",
    "test_workflows",
)
"""The checks that find a mistake in any project, whatever its conventions.

Two that sound like it are not here, after a survey of 53 projects. A test without an assertion is
often one that must not raise, or asserts through its library, as ``torch.autograd.gradcheck``
does. A ``python`` block of a README that does not parse is often a signature.
"""

EVERYTHING = (
    "test_code_size",
    "test_docs",
    "test_imports",
    "test_pyproject",
    "test_readme",
    f"{_README}test_readme_pycon_fences_parse",
    f"{_README}test_readme_code_is_syntactically_valid",
    "test_release_tags",
    "test_test_suite",
    "test_workflows",
)
"""Every check of a Python project that only reads it."""

LEFT_OUT = (
    "examples in docstrings and the README were not run, nor the public API compared: that runs the project's code"
)

NO_SOURCE = frozenset({"benchmarks", "doc", "docs", "example", "examples", "scripts", "test", "tests", "tools"})
"""Top-level packages that are not what a project ships."""

LONGEST = 1500
"""Characters of one message in the text report. ``--json`` has all of it."""


CLONE_TIMEOUT = 600
"""Seconds a clone may take."""

_URL = re.compile(r"(?:https|ssh)://|git@")
"""What is cloned. Not every address git knows: ``ext::`` for one runs a command."""


class _Collector:
    """A pytest plugin that keeps what the checks say, apart from what they could not judge."""

    def __init__(self) -> None:
        """Start with nothing found."""
        # Dictionaries, because several tests may fail on the same fixture with the same message.
        self.findings: dict[str, str] = {}
        self.gaps: dict[str, str] = {}
        self.names: dict[str, str] = {}

    def pytest_itemcollected(self, item: pytest.Item) -> None:
        """Remember the name of a test, since a warning brings only pytest's own for it."""
        self.names[item.nodeid] = _name(item)

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_makereport(
        self, item: pytest.Item, call: pytest.CallInfo[None]
    ) -> Generator[None, pytest.TestReport, pytest.TestReport]:
        """Sort the outcome of one test into a finding, a gap or neither.

        A check reports with an assertion or ``pytest.fail``, or trips over invalid TOML. Any other
        error, such as a README that is not there to read, says nothing about the project. Nor does
        a fixture that fails: a manifest without ``[project]`` is no mistake in the version.

        Args:
            item: The test.
            call: One of its phases.

        Returns:
            The report, unchanged.
        """
        if call.excinfo is not None:
            error = call.excinfo.value
            reported = isinstance(error, (AssertionError, pytest.fail.Exception, tomllib.TOMLDecodeError))
            if reported and call.when == "call":
                self.findings.setdefault(_said(error), _name(item))
            elif is_unmeasured(error) or not isinstance(error, pytest.skip.Exception):
                self.gaps.setdefault(_said(error), _name(item))
        return (yield)

    def pytest_warning_recorded(self, warning_message: object, nodeid: str) -> None:
        """Keep what a check warned about, such as a file it could not read.

        Args:
            warning_message: The recorded warning, a ``warnings.WarningMessage``.
            nodeid: The test that gave it.
        """
        message = getattr(warning_message, "message", None)
        if isinstance(message, RhizaWarning):
            self.gaps.setdefault(str(message), self.names[nodeid])


def _said(error: BaseException) -> str:
    """Return an error's message, with its kind unless a check worded it.

    Examples:
        >>> _said(AssertionError("no time limit")), _said(FileNotFoundError("README.md"))
        ('no time limit', 'FileNotFoundError: README.md')
    """
    worded = isinstance(error, (AssertionError, pytest.fail.Exception, pytest.skip.Exception))
    return str(error).removeprefix(PREFIX) if worded else f"{type(error).__name__}: {error}"


def _name(item: pytest.Item) -> str:
    """Return a test as ``module::test``, without the path pytest puts in front."""
    module = item.getparent(pytest.Module)
    return f"{module.obj.__name__.removeprefix(CHECKS)}::{item.name}" if module else item.name


def source_folders(root: Path) -> list[str]:
    """Return the folders holding the project's code: ``src``, or else its top-level packages.

    Args:
        root: The project.

    Returns:
        Their names, or ``src`` if there is nothing to find, which the checks then report missing.

    Examples:
        >>> root = Path(tempfile.mkdtemp())
        >>> source_folders(root)
        ['src']
        >>> for name in ("demo", "tests"):
        ...     (root / name).mkdir()
        ...     (root / name / "__init__.py").touch()
        >>> source_folders(root)
        ['demo']

        A ``src`` without Python is for another language:

        >>> (root / "src").mkdir()
        >>> source_folders(root)
        ['demo']
        >>> (root / "src" / "other.py").touch()
        >>> source_folders(root)
        ['src']
    """
    if any((root / "src").rglob("*.py")):
        return ["src"]
    packages = sorted(file.parent.name for file in root.glob("*/__init__.py"))
    return [name for name in packages if name not in NO_SOURCE] or ["src"]


def _run(root: Path, selected: tuple[str, ...]) -> tuple[_Collector, int, str]:
    """Run some checks on a project, with nothing of the project's own in the way.

    Args:
        root: The project.
        selected: The checks, from :data:`MISTAKES` or :data:`EVERYTHING`.

    Returns:
        What they said, pytest's exit status, and what pytest printed.
    """
    collector, printed = _Collector(), io.StringIO()
    with tempfile.TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        settings = Path(folder) / "pytest.ini"
        settings.write_text("[pytest]\n", encoding="utf-8")
        # Strict mode would stop at a gap. Here every gap is listed, and the rest still judged.
        for name in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTEST_DISABLE_PLUGIN_AUTOLOAD", STRICT_ENV):
            patch.delenv(name, raising=False)
        argv = ["-c", str(settings), "--rhiza-root", str(root), "--noconftest", "-p", "no:cacheprovider"]
        # Plain asserts, or pytest appends the compared values to each message.
        argv += ["--assert=plain", "--pyargs", *(CHECKS + name for name in selected)]
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            status = int(pytest.main(argv, plugins=[collector]))
    return collector, status, printed.getvalue()


def _printable(text: str) -> str:
    r"""Return text from a project so that it cannot control the terminal it is printed on.

    Examples:
        >>> _printable("a\x1b[2Jb\n\tc")
        'a?[2Jb\n        c'
    """
    return "".join(char if char.isprintable() or char == "\n" else "?" for char in text.expandtabs())


def _shortened(message: str) -> str:
    """Return a message, cut if it is very long.

    Examples:
        >>> _shortened("short")
        'short'
        >>> _shortened("x" * LONGEST) == "x" * LONGEST
        True
        >>> _shortened("x" * 2000).removeprefix("x" * LONGEST)
        ' ... (500 more characters, see --json)'
    """
    more = len(message) - LONGEST
    return message if more <= 0 else f"{message[:LONGEST]} ... ({more} more characters, see --json)"


def _without_login(text: str) -> str:
    """Return text without the user names and passwords in its URLs, since a report gets passed on.

    Examples:
        >>> _without_login("https://me:secret@example.com/demo")
        'https://example.com/demo'
    """
    return re.sub(r"(?<=://)[^/@\s]+@", "", text)


@contextlib.contextmanager
def _checkout(project: str, parser: argparse.ArgumentParser) -> Generator[Path, None, None]:
    """Provide the folder of a project, which for a URL is a clone that is deleted afterwards.

    The clone has every commit and tag, for the checks of the version, but of the files only
    those of the newest commit (``blob:none``). Git fetches an older one if a check asks for it.

    Args:
        project: A folder or a URL.
        parser: Ends the command if there is no such folder, or it cannot be cloned.

    Yields:
        The folder.
    """
    if not _URL.match(project):
        folder = Path(project).resolve()
        if not folder.is_dir():
            parser.error(f"{project} is not a folder")
        yield folder
        return
    shown = _without_login(project)
    sys.stderr.write(f"cloning {shown}\n")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary, pytest.MonkeyPatch.context() as patch:
        # A project that does not exist looks like a private one, and git would ask for a password.
        patch.setenv("GIT_TERMINAL_PROMPT", "0")
        folder = Path(temporary).resolve() / "project"
        argv = [GIT, "clone", "--quiet", "--filter=blob:none", "--", project, str(folder)]
        try:
            done = run(argv, timeout=CLONE_TIMEOUT, on_timeout="the clone did not finish", without=GIT_LOCATION_ENV)
        except pytest.fail.Exception as error:
            parser.error(f"cannot clone {shown}: {error}")
        if done.returncode != 0:
            parser.error(f"cannot clone {shown}: {_printable(_without_login(done.stderr.strip()))}")
        yield folder


def _as_text(name: str, folders: str, collector: _Collector) -> str:
    """Return the report to read."""
    lines = [f"{name}, source in {folders}", "", f"{len(collector.findings)} finding(s)"]
    for message, check in collector.findings.items():
        lines += ["", check, *(f"  {line}" for line in _shortened(message).splitlines())]
    lines += ["", "Not checked"]
    lines += [f"  {check}: {_shortened(message)}" for message, check in collector.gaps.items()]
    return _printable("\n".join([*lines, f"  {LEFT_OUT}"]))


def _as_json(name: str, folders: str, collector: _Collector) -> str:
    """Return the report for another program."""
    findings, gaps = (
        [{"check": check, "message": message} for message, check in said.items()]
        for said in (collector.findings, collector.gaps)
    )
    report = {"root": name, "source_folders": folders.split(), "findings": findings, "not_checked": gaps}
    return json.dumps(report, indent=2)


def _build_parser() -> argparse.ArgumentParser:
    """Return the command line's parser."""
    parser = argparse.ArgumentParser(
        prog="pytest-rhiza",
        description="Report mistakes in a Python project, without running its code or changing it.",
        epilog="Exit status: 0 without findings, 1 with findings, 2 if the checks could not run.",
    )
    parser.add_argument(
        "project", nargs="?", default=".", help="a folder, or a URL to clone (default: the current folder)"
    )
    parser.add_argument("--all", action="store_true", help="also report size limits and rhiza's conventions")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    return parser


def _report(root: Path, name: str, options: argparse.Namespace) -> int:
    """Check a project and print the report.

    Args:
        root: The project's folder.
        name: What to call it in the report.
        options: The command line.

    Returns:
        The exit status.
    """
    folders = os.environ.get(DOCTEST_FOLDERS_ENV) or " ".join(source_folders(root))
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(DOCTEST_FOLDERS_ENV, folders)
        collector, status, printed = _run(root, EVERYTHING if options.all else MISTAKES)
    if status not in (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED):
        sys.stderr.write(f"the checks could not run:\n{printed}")
        return 2
    report = (_as_json if options.json else _as_text)(name, folders, collector)
    # Bytes, because a Windows console may not have every character of a README.
    sys.stdout.buffer.write(f"{report}\n".encode(sys.stdout.encoding, errors="replace"))
    return 1 if collector.findings else 0


def main(argv: list[str] | None = None) -> int:
    """Check the project the command line names.

    Args:
        argv: The arguments, or None for those of the process.

    Returns:
        The exit status.
    """
    parser = _build_parser()
    options = parser.parse_args(argv)
    with _checkout(options.project, parser) as root:
        name = _without_login(options.project) if _URL.match(options.project) else str(root)
        return _report(root, name, options)
