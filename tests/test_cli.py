"""The ``pytest-rhiza`` command: what it reports, and that it leaves the project alone."""

from __future__ import annotations

import io
import json
import os
import re
import subprocess  # nosec B404
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from pytest_rhiza import _cli, _issues
from pytest_rhiza._cli import EVERYTHING, MISTAKES
from pytest_rhiza._findings import Places
from pytest_rhiza._report import LEFT_OUT, MOST_LINES, MOST_PLACES, Outcome, Report, Result, Style, code_at
from tests.conftest import Subject

CHECK_FILES = Path(__file__).resolve().parents[1] / "src" / "pytest_rhiza" / "checks"

CLEAN = {
    "README.md": "# Demo\n",
    "pyproject.toml": '[project]\nname = "demo"\nversion = "1.0.0"\n',
    "src/demo/__init__.py": "",
}
LOST = {"CONTRIBUTING.md": "[a](#gone)\n"}
"""A mistake in any project: a link to a heading that is not there."""

UPWARD = {
    "pyproject.toml": CLEAN["pyproject.toml"] + '[tool.pytest-rhiza]\nimport-layers = [["low"], ["high"]]\n',
    "src/demo/high.py": "",
    "src/demo/low.py": "import os\nfrom demo import high\n",
}
"""A mistake with a line of code: an import against the order of the layers."""

WIDE = {"COLUMNS": "200"}
"""A terminal with room for that code beside the place."""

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
    assert "\n  ✓  no import cycles\n" in printed
    assert "\n  ·  every page is in the menu  no mkdocs.yml\n" in printed
    assert f"Never run {LEFT_OUT} 0 finding(s)" in _words(printed)
    assert "Not checked" not in printed
    assert printed.endswith("\n0 finding(s), 6 passed, 0 not checked, 3 not applicable\n")
    report = _report(project, status=0)
    passed = report.pop("passed")
    assert len(passed) == 6
    assert report == {
        "root": str(project.path.resolve()),
        "source_folders": ["src"],
        "findings": [],
        "not_checked": [],
    }


def test_a_mistake_is_reported(subject: Callable[..., Subject]) -> None:
    """With the reason for the rule, the place and the code there, and the way out. From outside the project too."""
    project = subject({**CLEAN, **UPWARD}, tag="v1.0.0")

    printed = _run(subject({}), str(project.path), status=1, env=WIDE)
    assert "\n  ✗  imports point to lower layers (1)\n" in printed
    assert "\n✗  imports point to lower layers\n   test_imports::test_imports_point_to_lower_layers\n" in printed
    assert "\n  Why    Nothing imports a layer above its own, nor another part of the same one.\n" in printed
    assert "\n    src/demo/low.py:2: demo.low (layer " in printed
    assert " │ from demo import high\n  Fix    Move the shared code down" in printed
    assert printed.endswith("\n1 finding(s), 6 passed, 0 not checked, 2 not applicable\n")

    [finding] = _report(project, status=1)["findings"]
    assert finding["check"] == "test_imports::test_imports_point_to_lower_layers"
    assert finding["about"].startswith("Nothing imports a layer above")
    [place] = finding["places"]
    assert place.startswith("src/demo/low.py:2: ")
    assert finding["advice"].startswith("Move the shared code down")
    # The check's own words, without the values pytest adds to a failed assertion.
    assert finding["message"] == f"1 import(s) that do not lead to a lower layer: {place}. {finding['advice']}"


def test_the_colours_follow_the_terminal(subject: Callable[..., Subject]) -> None:
    """None in a file, unless asked for. They change nothing but the colour."""
    project = subject({**CLEAN, **LOST})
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
    project = subject({**files, **LOST}, tag="v1.0.0")
    report = _report(project, status=1, env={"RHIZA_STRICT": "1"})

    assert _checks(report["findings"]) == {"test_every_link_to_a_heading_finds_it"}
    said = {entry["check"].partition("::")[2]: entry["message"] for entry in report["not_checked"]}
    readme = {said["test_bash_blocks_basic_syntax"], said["test_readme_pycon_fences_parse"]}
    assert readme == {"there is no README.md"}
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
    links = "".join(f"[a](#gone-{number})\n" for number in range(MOST_PLACES + 2))
    project = subject({**CLEAN, **UPWARD, "README.md": fence, "CONTRIBUTING.md": links}, tag="v1.0.0")

    printed = _run(project, status=1)
    assert re.search(r"\n    \.\.\. and \d more, see --json\n", printed)
    assert "\n    ... and 2 more, see --json\n  Fix " in printed
    assert f"#gone-{MOST_PLACES - 1}\n" in printed
    assert f"#gone-{MOST_PLACES}\n" not in printed
    assert "if ?[2J" in printed
    assert "\x1b" not in printed
    assert "echo → a" in printed
    messages = {entry["check"].partition("::")[2]: entry for entry in _report(project, status=1)["findings"]}
    assert messages["test_bash_blocks_basic_syntax"]["message"].count("echo") >= MOST_LINES
    assert len(messages["test_every_link_to_a_heading_finds_it"]["places"]) == MOST_PLACES + 2

    # A console that lacks the characters still gets the report.
    poor = _run(project, status=1, env={"PYTHONIOENCODING": "ascii", **WIDE})
    assert "\n  ok no import cycles\n" in poor
    assert " | from demo import high\n" in poor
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
    project = subject({**CLEAN, **LOST}, tag="v2.0.0")
    # In a git hook, these would send the clone to the repository the hook belongs to.
    places = {name: str(tmp_path) for name in ("TMPDIR", "TEMP", "TMP")} | {"GIT_DIR": "gone"}
    report = _report(subject({}), "https://me:secret@example.com/demo", status=1, env={**_served(project), **places})

    assert report["root"] == "https://example.com/demo"
    assert _checks(report["findings"]) == {
        "test_every_link_to_a_heading_finds_it",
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


TITLE = "Check fails: imports point to lower layers"
GITHUB = "https://github.com/owner/demo.git"


class _Terminal(io.StringIO):
    """Someone at a terminal who types some lines, and then Ctrl-D."""

    def isatty(self) -> bool:
        """Say that it is one."""
        return True


class _Gh:
    """Stands in for ``gh``, so that no test can file an issue."""

    def __init__(self, *opened: str, fails: str = "", refuses: str = "") -> None:
        """Choose the titles of the open issues, and the errors for any call and for a new issue."""
        self.opened, self.fails, self.refuses = opened, fails, refuses
        self.filed: list[tuple[str, str]] = []

    def __call__(self, argv: list[str], *, stdin: str, on_timeout: str) -> subprocess.CompletedProcess[str]:
        """Answer one call."""
        assert argv[0] == "/bin/gh"
        assert argv[-2:] == ["--repo", "github.com/owner/demo"]
        creates = argv[2] == "create"
        if problem := self.fails or (self.refuses if creates else ""):
            if problem == "hangs":
                pytest.fail(on_timeout)
            return subprocess.CompletedProcess(argv, 1, "", problem)
        if creates:
            self.filed.append((argv[argv.index("--title") + 1], stdin))
            return subprocess.CompletedProcess(argv, 0, "https://github.com/owner/demo/issues/7\n", "")
        url = "https://github.com/owner/demo/issues/"
        listed = [{"title": title, "url": f"{url}{len(title)}"} for title in self.opened]
        return subprocess.CompletedProcess(argv, 0, json.dumps(listed), "")


@pytest.fixture
def offered(
    subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Callable[..., str]:
    """Return a function that offers two findings to someone who types, and returns what is printed."""

    def offer(typed: str, gh: _Gh | None, places: int = 1) -> str:
        """Offer them, with ``gh`` installed or not."""
        root = subject({**CLEAN, **UPWARD}).path
        found = Places("", ["src/demo/low.py:2"] * places, ": move it down.")
        results = [
            Result("test_imports::test_imports_point_to_lower_layers", "It ``leads`` up.", Outcome.FOUND, found),
            Result("test_readme::test_bash", "It parses.", Outcome.FOUND, "```bash\nif \x1b[2J @someone\n```"),
            Result("test_docs::test_fine", "Fine.", Outcome.PASSED, ""),
        ]
        monkeypatch.setattr(sys, "stdin", _Terminal(typed))
        monkeypatch.setattr(_issues.shutil, "which", lambda _: "/bin/gh" if gh else None)
        monkeypatch.setattr(_issues, "run", gh)
        _issues.offer(Report("demo", root, ["src"], results, {}), GITHUB, Style(False, "utf-8"))
        return capsys.readouterr().out

    return offer


def test_only_selected_findings_are_filed(offered: Callable[..., str]) -> None:
    """One issue for each, which says all that the report does."""
    gh = _Gh()
    printed = offered("1\n\n", gh)

    assert "\nFile issues in owner/demo?\n\n  [ ] 1  imports point to lower layers\n  [ ] 2  bash\n" in printed
    assert "Enter = file nothing" in printed
    assert "\n  [x] 1  imports point to lower layers\n  [ ] 2  bash\n" in printed
    assert "Enter = file 1 issue(s)" in printed
    assert printed.endswith("filed https://github.com/owner/demo/issues/7\n")
    [(title, body)] = gh.filed
    assert title == TITLE
    assert body.startswith(
        "It `leads` up.\n\n1 place(s):\n\n```text\nsrc/demo/low.py:2  from demo import high\n```\n\n"
        "Move it down.\n\nFound by "
    )


@pytest.mark.parametrize("typed", ["", "\n", "q\n", "1\nq\n", "1\n", "1\n1\n\n", "a\na\n\n", "3\n\n", "1 x\n\n"])
def test_nothing_is_filed_unless_asked_for(offered: Callable[..., str], typed: str) -> None:
    """Issues are public: neither Enter alone, nor leaving, nor a typing mistake files one."""
    gh = _Gh()
    offered(typed, gh)
    assert gh.filed == []


def test_ctrl_c_files_nothing(offered: Callable[..., str], monkeypatch: pytest.MonkeyPatch) -> None:
    """And ends the command as usual, without a traceback."""

    def interrupted(_: _Terminal) -> str:
        """Press Ctrl-C."""
        raise KeyboardInterrupt

    monkeypatch.setattr(_Terminal, "readline", interrupted)
    gh = _Gh()
    assert offered("", gh).endswith("> \n")
    assert gh.filed == []


def test_an_issue_can_be_read_first(offered: Callable[..., str]) -> None:
    """All of them, or those selected. A project's text can neither leave its block nor control the terminal."""
    gh = _Gh()
    printed = offered("p\n2\np\n'\n\n", gh)

    assert printed.count(f"\n{TITLE}\n\nIt `leads` up.") == 1
    assert printed.count("\nCheck fails: bash\n\nIt parses.\n\n````text\n```bash\nif ?[2J @someone\n```\n````\n") == 2
    assert "is not one of the choices" in printed
    assert gh.filed[0][1] in printed


def test_an_open_issue_is_not_filed_again(offered: Callable[..., str]) -> None:
    """The others still can be. With all of them open there is nothing to ask."""
    gh = _Gh(TITLE)
    printed = offered("a\n\n", gh)
    assert (
        f"already open: imports point to lower layers  https://github.com/owner/demo/issues/{len(TITLE)}\n" in printed
    )
    assert [title for title, _ in gh.filed] == ["Check fails: bash"]

    assert "number = select" not in offered("a\n\n", _Gh(TITLE, "Check fails: bash"))


@pytest.mark.parametrize(
    ("gh", "reason"),
    [
        (None, "gh is not installed"),
        (_Gh(fails="please run gh auth login\nor not"), "please run gh auth login"),
        (_Gh(fails="hangs"), "gh did not answer"),
    ],
)
def test_without_gh_there_are_links(offered: Callable[..., str], gh: _Gh | None, reason: str) -> None:
    """Which fill in GitHub's form, and are short enough for it however long the list."""
    printed = offered("1\n\n", gh, 1000)

    assert f"\n{reason}: you get a link for each issue" in printed
    address = printed.splitlines()[-1].strip()
    assert address.startswith("https://github.com/owner/demo/issues/new?")
    assert len(address) <= _issues.LONGEST_LINK
    form = parse_qs(urlsplit(address).query)
    assert form["title"] == [TITLE]
    assert re.search(r"\n\.\.\. and \d+ more\n", form["body"][0])


def test_a_refused_issue_gets_a_link(offered: Callable[..., str]) -> None:
    """With the reason, which ``gh`` may not give."""
    printed = offered("1\n\n", _Gh(refuses="HTTP 403"))
    assert f"not filed: {TITLE}: HTTP 403\n  https://github.com/owner/demo/issues/new?" in printed
    assert "gh failed\n" in offered("1\n\n", _Gh(refuses=" "))


def test_a_long_issue_is_cut(offered: Callable[..., str]) -> None:
    """GitHub would refuse it."""
    gh = _Gh()
    offered("1\n\n", gh, 5000)
    assert _issues.LONGEST_BODY / 3 < len(gh.filed[0][1]) <= _issues.LONGEST_BODY


def test_it_asks_only_at_a_terminal(
    subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """And only about findings in a project on GitHub: that of the URL, or of ``origin``."""
    project = subject({**CLEAN, **LOST})
    asked: list[str] = []
    monkeypatch.setattr(_cli, "offer", lambda _report, address, _style: asked.append(address))
    monkeypatch.setattr(_cli, "_run", lambda *_: (collector, 1, ""))
    collector = _cli._Collector()
    collector.results["a"] = Result("a::test_a", "", Outcome.FOUND, "wrong")

    def ask(*args: str, typing: bool = True, reading: bool = True) -> list[str]:
        """Run the command, and return the addresses it asked about."""
        asked.clear()
        monkeypatch.setattr(sys, "stdin", _Terminal() if typing else io.StringIO())
        monkeypatch.setattr(sys.stdout, "isatty", lambda: reading, raising=False)
        _cli.main([str(project.path), *args])
        return list(asked)

    assert ask() == [""]
    project.git("remote", "add", "origin", GITHUB)
    assert ask() == [GITHUB]
    assert ask("--json") == ask(typing=False) == ask(reading=False) == []
    assert _cli._address(project.path, "https://github.com/a/b") == "https://github.com/a/b"

    def no_git(*_: str) -> None:
        """Stand in for a machine without git."""
        raise FileNotFoundError("git")

    monkeypatch.setattr(_cli, "git", no_git)
    assert ask() == [""]
    collector.results["a"] = Result("a::test_a", "", Outcome.PASSED, "")
    assert ask() == []
    capsys.readouterr()
    _issues.offer(Report("demo", project.path, [], [], {}), "https://gitlab.com/a/b", Style(False, "utf-8"))
    assert capsys.readouterr().out == ""
