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
from pytest_rhiza._cli import EVERYTHING, MISTAKES
from pytest_rhiza._report import LEFT_OUT, MOST_LINES, MOST_PLACES, code_at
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

    In UTF-8, since a pipe on Windows is not, and the report then does without some characters.

    Returns:
        What it printed, after comparing its exit status.
    """
    settings = {**os.environ, "PYTHONIOENCODING": "utf-8", **(env or {})}
    done = subprocess.run(  # nosec B603
        [*COMMAND, *args], cwd=project.path, capture_output=True, encoding="utf-8", env=settings
    )
    assert done.returncode == status, done.stdout + done.stderr
    return done.stderr if status == 2 else done.stdout


def _report(project: Subject, *args: str, status: int, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return the JSON report."""
    return json.loads(_run(project, "--json", *args, status=status, env=env))


def _checks(entries: list[dict[str, str]]) -> set[str]:
    """Return the names of the tests in one list of the report."""
    return {entry["check"].partition("::")[2] for entry in entries}


def _words(printed: str) -> str:
    """Return printed text on one line, since where it breaks depends on the terminal."""
    return " ".join(printed.split())


def test_a_clean_project_has_no_findings(subject: Callable[..., Subject]) -> None:
    """Every check is listed all the same, and what is never done is said."""
    project = subject(CLEAN, tag="v1.0.0")

    printed = _run(project, status=0)
    assert "\nsource in src\n" in printed
    assert "\ntest_workflows\n  ✓  every action is pinned to a commit\n  ✓  every job has a time limit\n" in printed
    assert "\n  ·  every page is in the menu  no mkdocs.yml\n" in printed
    assert f"Never run {LEFT_OUT} 0 finding(s)" in _words(printed)
    assert "Not checked" not in printed
    assert printed.endswith("\n0 finding(s), 10 passed, 0 not checked, 3 not applicable\n")
    report = _report(project, status=0)
    passed = report.pop("passed")
    assert len(passed) == 10
    assert report == {
        "root": str(project.path.resolve()),
        "source_folders": ["src"],
        "findings": [],
        "not_checked": [],
    }


def test_a_mistake_is_reported(subject: Callable[..., Subject]) -> None:
    """With the reason for the rule, the place and the code there, and the way out. From outside the project too."""
    project = subject({**CLEAN, **HANGS}, tag="v1.0.0")

    printed = _run(subject({}), str(project.path), status=1)
    assert "\n  ✗  every job has a time limit (1)\n" in printed
    assert "\n✗  every job has a time limit\n   test_workflows::test_every_job_has_a_time_limit\n" in printed
    assert "\n  Why    A job that hangs is otherwise stopped only after GitHub's six hours.\n" in printed
    assert (
        "\n  Where  1 place(s)\n    .github/workflows/ci.yml:3 │ test:\n  Fix    This job has no time limit." in printed
    )
    assert printed.endswith("\n1 finding(s), 9 passed, 0 not checked, 3 not applicable\n")

    [finding] = _report(project, status=1)["findings"]
    assert finding["check"] == "test_workflows::test_every_job_has_a_time_limit"
    assert finding["about"].startswith("A job that hangs")
    assert finding["places"] == [".github/workflows/ci.yml:3"]
    assert finding["advice"].startswith("this job has no time limit.")
    # The check's own words, without the values pytest adds to a failed assertion.
    assert finding["message"] == f"{finding['places'][0]}: {finding['advice']}"


def test_the_colours_follow_the_terminal(subject: Callable[..., Subject]) -> None:
    """None in a file, unless asked for. They change nothing but the colour."""
    project = subject({**CLEAN, **HANGS})
    plain = _run(project, status=1)
    colourful = _run(project, status=1, env={"FORCE_COLOR": "1"})

    assert "\x1b" not in plain
    for code, mark in (("32", "✓ "), ("31", "✗ "), ("33", "? "), ("2", "· ")):
        assert f"\x1b[1;{code}m{mark}\x1b[0m" in colourful
    assert re.sub(r"\x1b\[[\d;]+m", "", colourful) == plain
    assert _run(project, status=1, env={"FORCE_COLOR": "1", "NO_COLOR": "1"}) == plain
    assert "\x1b" not in _run(project, "--json", status=1, env={"FORCE_COLOR": "1"})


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
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    assert [text for text in said.values() if "old.py" in text] == [
        f"not checked, because they are not valid for Python {version}: src/demo/old.py"
    ]

    untagged = subject(CLEAN)
    gaps = _report(untagged, status=0)["not_checked"]
    assert [entry["message"] for entry in gaps] == ["No version tags found in repository"] * 2
    # In the text, the checks with one reason share a line.
    checks = "pyproject version is not behind the latest tag, latest tag is reachable from a branch"
    assert f"Not checked ? {checks}: No version tags" in _words(_run(untagged, status=0))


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


def test_a_cycle_through_a_function_is_left_to_all(subject: Callable[..., Subject]) -> None:
    """It is often on purpose, unlike one that happens while the modules load."""
    lazy = {"src/demo/a.py": "import demo.b\n", "src/demo/b.py": "def f():\n    import demo.a\n"}
    project = subject({**CLEAN, **lazy}, tag="v1.0.0")

    assert _report(project, status=0)["findings"] == []
    assert "test_no_import_cycles_through_functions" in _checks(_report(project, "--all", status=1)["findings"])


def test_a_long_report_is_cut_only_in_the_text(subject: Callable[..., Subject]) -> None:
    """And says so, for a list of places as for a message. Nothing in it can control the terminal."""
    fence = "```bash\nif \x1b[2J\n" + "echo → a\n" * MOST_LINES + "```\n"
    jobs = "on: push\njobs:\n" + "".join(
        f"  job{number}:\n    steps:\n      - run: make\n" for number in range(MOST_PLACES + 2)
    )
    project = subject({**CLEAN, "README.md": fence, ".github/workflows/ci.yml": jobs}, tag="v1.0.0")

    printed = _run(project, status=1)
    assert re.search(r"\n    \.\.\. and \d more, see --json\n", printed)
    assert "\n    ... and 2 more, see --json\n  Fix " in printed
    assert f"│ job{MOST_PLACES - 1}:" in printed
    assert f"job{MOST_PLACES}:" not in printed
    assert "if ?[2J" in printed
    assert "\x1b" not in printed
    assert "echo → a" in printed
    messages = {entry["check"].partition("::")[2]: entry for entry in _report(project, status=1)["findings"]}
    assert messages["test_bash_blocks_basic_syntax"]["message"].count("echo") >= MOST_LINES
    assert len(messages["test_every_job_has_a_time_limit"]["places"]) == MOST_PLACES + 2

    # A console that lacks the characters still gets the report.
    poor = _run(project, status=1, env={"PYTHONIOENCODING": "ascii"})
    assert "\n  ok every action is pinned to a commit\n" in poor
    assert "ci.yml:3  | job0:" in poor
    assert "echo ? a" in poor


def test_a_place_without_code_stands_alone(subject: Callable[..., Subject], tmp_path: Path) -> None:
    """A cycle has none, and a file outside the project, which a link may lead to, is not shown."""
    cycle = {"src/demo/a.py": "import demo.b\n", "src/demo/b.py": "import demo.a\n"}
    assert "\n    demo.a -> demo.b -> demo.a\n  Fix " in _run(subject({**CLEAN, **cycle}), status=1)

    (tmp_path / "project").mkdir()
    (tmp_path / "secret.py").write_text("secret\n", encoding="utf-8")
    assert code_at(tmp_path, "secret.py:1") == "secret"
    assert code_at(tmp_path / "project", "../secret.py:1") == ""


def test_code_is_shown_if_there_is_room(subject: Callable[..., Subject]) -> None:
    """All of a short line, or enough of a long one to recognize it."""
    code = "from demo import _hidden"
    place = "    src/demo/a.py:1: _hidden from demo"

    def line(text: str, width: int) -> str:
        """Return the line of the report about one line of code."""
        project = subject({**CLEAN, "src/demo/_part.py": "", "src/demo/a.py": f"{text}\n"}, tag="v1.0.0")
        printed = _run(project, "--all", status=1, env={"COLUMNS": str(width)})
        [found] = [line for line in printed.splitlines() if line.startswith(place)]
        return found

    beside = len(f"{place} │ ")
    assert line(code, beside + len(code)) == f"{place} │ {code}"
    assert line(code, beside + len(code) - 1) == place
    assert line(f"{code}  # {'x' * 99}", beside + 30) == f"{place} │ {code}  #..."
    assert line(f"{code}  # {'x' * 99}", beside + 29) == place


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
