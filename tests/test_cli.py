"""The ``pytest-rhiza`` command: what it reports, and that it leaves the project alone."""

from __future__ import annotations

import json
import os
import re
import subprocess  # nosec B404
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from pytest_rhiza import _cli
from pytest_rhiza._cli import EVERYTHING, LONGEST, MISTAKES
from tests.conftest import Subject

CHECK_FILES = Path(__file__).resolve().parents[1] / "src" / "pytest_rhiza" / "checks"

WORKFLOW = """\
on: push
jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - run: make test
"""
CLEAN = {
    "README.md": "# Demo\n",
    "pyproject.toml": '[project]\nname = "demo"\nversion = "1.0.0"\n',
    "src/demo/__init__.py": "",
    ".github/workflows/ci.yml": WORKFLOW,
}
HANGS = {".github/workflows/ci.yml": WORKFLOW.replace("    timeout-minutes: 5\n", "")}

# What `uvx` starts: the console script, which unlike `python -m` leaves the current folder off `sys.path`.
COMMAND = [sys.executable, "-P", "-c", "import sys; from pytest_rhiza._cli import main; sys.exit(main())"]


def _run(project: Subject, *args: str, status: int, env: Mapping[str, str] | None = None) -> str:
    """Run the command inside a project, where its files are most likely to get in the way.

    Returns:
        What it printed, after comparing its exit status.
    """
    done = subprocess.run(  # nosec B603
        [*COMMAND, *args], cwd=project.path, capture_output=True, encoding="utf-8", env={**os.environ, **(env or {})}
    )
    assert done.returncode == status, done.stdout + done.stderr
    return done.stderr if status == 2 else done.stdout


def _report(project: Subject, *args: str, status: int, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return the JSON report."""
    return json.loads(_run(project, "--json", *args, status=status, env=env))


def _checks(entries: list[dict[str, str]]) -> set[str]:
    """Return the names of the tests in one list of the report."""
    return {entry["check"].partition("::")[2] for entry in entries}


def test_a_clean_project_has_no_findings(subject: Callable[..., Subject]) -> None:
    """And nothing is left unsaid: what was not checked is at the end."""
    project = subject(CLEAN, tag="v1.0.0")

    printed = _run(project, status=0)
    assert "0 finding(s)" in printed
    assert "source in src" in printed
    assert printed.rstrip().endswith("that runs the project's code")
    assert _report(project, status=0) == {
        "root": str(project.path.resolve()),
        "source_folders": ["src"],
        "findings": [],
        "not_checked": [],
    }


def test_a_mistake_is_reported(subject: Callable[..., Subject]) -> None:
    """With its place and the advice, from outside the project too."""
    project = subject({**CLEAN, **HANGS}, tag="v1.0.0")

    printed = _run(subject({}), str(project.path), status=1)
    assert "1 finding(s)\n\ntest_workflows::test_every_job_has_a_time_limit\n  .github/workflows/ci.yml:3: " in printed
    [finding] = _report(project, status=1)["findings"]
    assert finding["check"] == "test_workflows::test_every_job_has_a_time_limit"
    # The check's own words, without the values pytest adds to a failed assertion.
    assert finding["message"].endswith("directly above it.")


def test_conventions_are_reported_on_request(subject: Callable[..., Subject]) -> None:
    """Most projects break them, and are none the worse for it."""
    idle = {"tests/test_demo.py": "def test_demo():\n    print()\n"}
    project = subject({**CLEAN, **idle}, tag="v1.0.0")

    _run(project, status=0)
    found = _checks(_report(project, "--all", status=1)["findings"])
    assert {"test_every_test_checks_something", "test_test_group_present"} <= found


def test_the_projects_code_never_runs(subject: Callable[..., Subject]) -> None:
    """Neither is its code loaded, nor do its settings count, nor is anything written."""
    trap = "import pathlib\n\npathlib.Path(__file__).with_name('ran').touch()\n"
    traps = dict.fromkeys(("conftest.py", "trap.py", "tests/conftest.py", "src/demo/__init__.py"), trap)
    example = {"README.md": "```pycon\n>>> import trap\n\n```\n\n```python\nimport trap\n```\n"}
    settings = {"pytest.ini": "[pytest]\naddopts = --no-such-option -p trap\n"}
    project = subject({**CLEAN, **traps, **example, **settings}, tag="v1.0.0")

    hostile = {"PYTEST_ADDOPTS": "--no-such-option", "PYTEST_PLUGINS": "trap", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    _run(project, status=0, env=hostile)
    _run(project, "--all", status=1, env=hostile)
    assert project.git("status", "--porcelain", "--ignored").stdout == ""


def test_what_could_not_be_checked_is_no_finding(subject: Callable[..., Subject]) -> None:
    """In strict mode too: a report says what is missing, and judges the rest."""
    files = {
        "pyproject.toml": "[tool.ruff]\n",
        "src/demo/old.py": "print 1\n",
        "src/demo/__init__.py": "from demo import _part\n",
        "src/demo/_part.py": "",
    }
    project = subject({**files, **HANGS}, tag="v1.0.0")
    report = _report(project, status=1, env={"RHIZA_STRICT": "1"})

    assert _checks(report["findings"]) == {"test_every_job_has_a_time_limit"}
    said = {entry["check"].partition("::")[2]: entry["message"] for entry in report["not_checked"]}
    assert said["test_bash_blocks_basic_syntax"].startswith("FileNotFoundError: ")
    assert said["test_pyproject_version_is_not_behind_the_latest_tag"].endswith("missing a [project] table")
    assert [text for text in said.values() if "old.py" in text] == [
        "not checked, because they are not valid Python: src/demo/old.py"
    ]

    [untagged] = _report(subject(CLEAN), status=0)["not_checked"]
    assert untagged["message"] == "No version tags found in repository"


def test_an_invalid_manifest_is_a_finding(subject: Callable[..., Subject]) -> None:
    """Although no check words it."""
    findings = _report(subject({**CLEAN, "pyproject.toml": "[project\n"}, tag="v1.0.0"), status=1)["findings"]

    [message] = [entry["message"] for entry in findings if entry["check"].endswith("is_valid_toml")]
    assert message.startswith("TOMLDecodeError: ")


def test_the_source_is_found_without_a_src_folder(subject: Callable[..., Subject]) -> None:
    """In the top-level packages, or where the variable says."""
    cycle = {"demo/__init__.py": "", "demo/a.py": "import demo.b\n", "demo/b.py": "import demo.a\n"}
    files = {name: text for name, text in CLEAN.items() if not name.startswith("src")}
    project = subject({**files, **cycle, "tests/__init__.py": ""}, tag="v1.0.0")

    report = _report(project, status=1)
    assert report["source_folders"] == ["demo"]
    assert _checks(report["findings"]) == {"test_no_import_cycles"}
    assert _report(project, status=0, env={"RHIZA_DOCTEST_FOLDERS": "tests"})["source_folders"] == ["tests"]


def test_a_long_message_is_cut_only_in_the_text(subject: Callable[..., Subject]) -> None:
    """And says so. Nothing in it can control the terminal."""
    fence = "```bash\nif \x1b[2J\n" + "echo → a\n" * LONGEST + "```\n"
    project = subject({**CLEAN, "README.md": fence}, tag="v1.0.0")

    printed = _run(project, status=1, env={"PYTHONIOENCODING": "utf-8"})
    assert "see --json)" in printed
    assert "if ?[2J" in printed
    assert "\x1b" not in printed
    assert "→" in printed
    [finding] = _report(project, status=1)["findings"]
    assert finding["message"].count("echo") >= LONGEST
    # A console that lacks a character still gets the report.
    assert "echo ? a" in _run(project, status=1, env={"PYTHONIOENCODING": "ascii"})


def _served(project: Subject) -> dict[str, str]:
    """Return the environment in which git finds a project at a URL, without a network."""
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": f"url.{project.path.as_posix()}.insteadOf",
        "GIT_CONFIG_VALUE_0": "https://me:secret@example.com/demo",
    }


def test_a_url_is_cloned_and_the_clone_deleted(subject: Callable[..., Subject], tmp_path: Path) -> None:
    """With its tags. The report names the URL, without the password in it."""
    project = subject({**CLEAN, **HANGS}, tag="v2.0.0")
    # In a git hook, these would send the clone to the repository the hook belongs to.
    places = {name: str(tmp_path) for name in ("TMPDIR", "TEMP", "TMP")} | {"GIT_DIR": "gone"}
    report = _report(subject({}), "https://me:secret@example.com/demo", status=1, env={**_served(project), **places})

    assert report["root"] == "https://example.com/demo"
    assert _checks(report["findings"]) == {
        "test_every_job_has_a_time_limit",
        "test_pyproject_version_is_not_behind_the_latest_tag",
    }
    assert report["not_checked"] == []
    assert list(tmp_path.iterdir()) == []


def test_a_url_that_cannot_be_cloned_is_an_error(
    subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Whether git says so or never answers. An address that would run a command is a folder's name."""
    nowhere = _served(Subject(subject({}).path / "gone"))
    said = _run(subject({}), "https://me:secret@example.com/demo", status=2, env=nowhere)
    assert "cannot clone https://example.com/demo: " in said
    assert "secret" not in said
    assert "ext::sh -c true is not a folder" in _run(subject({}), "ext::sh -c true", status=2)

    def hangs(*_: object, **options: object) -> None:
        """Stand in for a clone that outlives its time limit."""
        pytest.fail(f"Killed after {options['timeout']}s")

    monkeypatch.setattr(_cli, "run", hangs)
    with pytest.raises(SystemExit) as stopped:
        _cli.main(["git@example.com:demo.git"])
    assert stopped.value.code == 2
    assert "cannot clone git@example.com:demo.git: Killed after 600s" in capsys.readouterr().err


def test_a_wrong_path_is_an_error(subject: Callable[..., Subject]) -> None:
    """Not a clean project."""
    assert "gone is not a folder" in _run(subject(CLEAN), "gone", status=2)


def test_checks_that_cannot_run_are_an_error(subject: Callable[..., Subject]) -> None:
    """Here because one of them does not exist."""
    broken = COMMAND[-1].replace("import main", "import main; import pytest_rhiza._cli as c; c.MISTAKES = ('gone',)")
    done = subprocess.run(  # nosec B603
        [*COMMAND[:-1], broken], cwd=subject(CLEAN).path, capture_output=True, encoding="utf-8"
    )

    assert done.returncode == 2
    assert "the checks could not run:" in done.stderr
    assert "pytest_rhiza.checks.gone" in done.stderr


def test_every_check_is_in_the_report_or_left_out_on_purpose() -> None:
    """The ones left out run the project's code, or are for another language."""
    modules = {path.stem for path in CHECK_FILES.glob("test_*.py")}
    left_out = {"test_cargo_toml", "test_docstrings", "test_go_module", "test_public_api"}

    assert {name.partition("::")[0] for name in EVERYTHING} == modules - left_out
    assert {name.partition("::")[0] for name in MISTAKES} <= modules - left_out


def test_the_command_is_installed() -> None:
    """Under the name of the package, which is what ``uvx pytest-rhiza`` starts."""
    script = Path(sys.executable).with_name("pytest-rhiza" + (".exe" if os.name == "nt" else ""))
    done = subprocess.run([script, "--help"], capture_output=True, encoding="utf-8", check=True)  # nosec B603

    assert set(re.findall(r"^  (--\w+)", done.stdout, re.MULTILINE)) == {"--all", "--json"}
