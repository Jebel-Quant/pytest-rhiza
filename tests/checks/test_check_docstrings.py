"""Tests for ``checks/test_docstrings.py``: where it looks, what it runs, and how it fails.

One project holds many cases where it can, since the check names every module it reports.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from pytest_rhiza._source_folder import excluded_files, read_rhiza_env

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

RIGHT = '"""Demo.\n\n>>> 1 + 1\n2\n"""\n'
WRONG = '"""Demo.\n\n>>> 2 + 2\n5\n"""\n'
SKIPPED = '"""Demo.\n\n>>> 1 + 1  # doctest: +SKIP\n3\n"""\n'
ABSENT = "import no_such_module_anywhere\n"
TEMPLATE = "import {{ name }}\n"
PROGRAM = "import pathlib\nimport sys\n\npathlib.Path(__file__).with_name('ran').touch()\nsys.exit(0)\n"

# String annotations make `dataclasses` look the script up in `sys.modules` (rhiza#1879).
DATACLASS = '''"""Demo.

>>> Point(1).x
1
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Point:
    """A point."""

    x: int
'''


def test_examples_run_wherever_they_are(subject: Callable[..., Subject]) -> None:
    """Each wrong example is reported, and once, although two folders are named twice."""
    files = {
        "src/demopkg/__init__.py": "demopkg",
        "src/demopkg/wrong.py": "demopkg.wrong",
        "src/demopkg/__main__.py": "demopkg.__main__",
        "src/ns/pkg/__init__.py": "ns.pkg",
        # Files below a folder without an __init__.py (#174).
        "src/ns/mod.py": "ns.mod",
        "src/ns/deeper/low.py": "ns.deeper.low",
        # Imported by pytest already, so the installed one must not be tested in its place.
        "src/pluggy/__init__.py": "pluggy",
        # A folder of loose scripts (rhiza#1517), and one that is a package itself.
        "utils/greet.py": "greet",
        "pkgroot/__init__.py": "pkgroot",
        "pkgroot/part.py": "pkgroot.part",
    }
    repo = subject(dict.fromkeys(files, WRONG) | {"utils/point.py": DATACLASS.replace("\n1\n", "\n2\n")})

    result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "src utils pkgroot src utils"})

    assert result.returncode != 0
    assert "Doctest summary" in result.stdout, result.stdout
    found = re.findall(r"^File .*, line \d+, in ([\w.]+)", result.stdout, re.MULTILINE)
    assert sorted(found) == sorted([*files.values(), "point"]), result.stdout


def test_a_sound_project_passes_in_strict_mode(subject: Callable[..., Subject]) -> None:
    """Everything that is allowed, in one project."""
    repo = subject(
        {
            # `alpha` has imported `beta` before the walk reaches it.
            "src/alpha/__init__.py": RIGHT + "import beta\n",
            "src/beta/__init__.py": RIGHT,
            # Skipping one example is fine beside others that run (#211).
            "src/beta/skipped.py": SKIPPED,
            # A program without examples is not started (#210).
            "src/beta/__main__.py": PROGRAM,
            "src/__main__.py": PROGRAM,
            # Files in a subfolder import each other (#174).
            "src/ns/a.py": RIGHT + "from . import b\n",
            "src/ns/b.py": RIGHT + "from .c import VALUE\n",
            "src/ns/c.py": "VALUE = 1\n",
            "src/tools/run.py": RIGHT + "import tool_helper\n",
            "src/tools/tool_helper.py": RIGHT,
            # A script may be named like a module that its neighbour needs.
            "utils/json.py": RIGHT,
            "utils/use_json.py": '"""Demo.\n\n>>> json.dumps([1])\n\'[1]\'\n"""\nimport json\n',
            "utils/point.py": DATACLASS,
            # Hidden folders are not the project's code (#174, #185).
            "src/.venv/lib/dep/__init__.py": WRONG,
            "src/beta/.cache/__init__.py": WRONG,
            "utils/.venv/bad.py": WRONG,
        }
    )

    result = repo.run("test_docstrings", args=("--rhiza-strict",), env={"RHIZA_DOCTEST_FOLDERS": "src utils"})

    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout, result.stdout
    assert not list(repo.path.rglob("ran"))


def test_a_hidden_package_at_the_root_is_left_out(subject: Callable[..., Subject]) -> None:
    """A name that importlib refuses, since it starts with a dot (#185)."""
    repo = subject({"demopkg/__init__.py": RIGHT, ".venv/lib/dep/__init__.py": WRONG})

    result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "."})

    assert result.returncode == 0, result.stdout + result.stderr


def test_every_module_that_cannot_be_imported_is_named(subject: Callable[..., Subject]) -> None:
    """Their examples did not run (#116, #129). One does not hide the next, or a wrong example (#166)."""
    broken = {
        "src/alpha/boom.py": ("alpha.boom", "raise ValueError('needs config')\n"),
        "src/alpha/stops.py": ("alpha.stops", "raise SystemExit(0)\n"),
        "src/alpha/sibling.py": ("alpha.sibling", "import alpha.renamed_away\n"),
        "src/alpha/name.py": ("alpha.name", "from beta import vanished\n"),
        "src/alpha/__main__.py": ("alpha.__main__", "def broken(:\n"),
        # `beta` is the project's own, so `beta.gone` is no optional package (#176).
        "src/alpha/user.py": ("alpha.user", "import beta.gone\n"),
        "scripts/user.py": ("scripts/user.py", "import beta.gone\n"),
        "scripts/boom.py": ("scripts/boom.py", "undefined_name\n"),
        "scripts/stops.py": ("scripts/stops.py", "raise SystemExit('runs on import')\n"),
        "scripts/__main__.py": ("scripts/__main__.py", "def broken(:\n"),
    }
    repo = subject(
        {path: RIGHT + body for path, (_, body) in broken.items()}
        | {"src/alpha/__init__.py": RIGHT, "src/beta/__init__.py": RIGHT, "src/beta/wrong.py": WRONG}
    )

    result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "src scripts"})

    assert result.returncode != 0
    assert "in beta.wrong" in result.stdout, result.stdout
    named = re.search(r"(\d+) unimportable module\(s\): (.*)", result.stdout)
    assert named, result.stdout
    assert int(named[1]) == len(broken)
    assert all(label in named[2] for label, _ in broken.values()), named[2]


GAPS = {
    "src/demopkg/__init__.py": RIGHT,
    "src/demopkg/extra.py": ABSENT,
    "utils/greet.py": RIGHT,
    "utils/plot.py": ABSENT,
}


def test_a_gap_is_a_warning(subject: Callable[..., Subject]) -> None:
    """A missing folder (#158) or optional package (#159). No skip, which would fail a no-skip gate."""
    result = subject(GAPS).run(
        "test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "src utils scirpts", "RHIZA_STRICT": "0"}
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout, result.stdout
    assert "skipped" not in result.stdout, result.stdout
    assert "Doctest folder(s) not found: scirpts" in result.stdout, result.stdout
    assert "Could not import demopkg.extra" in result.stdout, result.stdout
    assert "plot.py: No module named" in result.stdout, result.stdout


@pytest.mark.parametrize(("args", "strict"), [(("--rhiza-strict",), {}), ((), {"RHIZA_STRICT": "1"})])
def test_a_gap_fails_in_strict_mode(
    subject: Callable[..., Subject], args: tuple[str, ...], strict: dict[str, str]
) -> None:
    """All gaps in one report (#158, #159). This check asks for strict mode itself, so both spellings."""
    env = {"RHIZA_DOCTEST_FOLDERS": "src utils scirpts", **strict}

    result = subject(GAPS).run("test_docstrings", args=args, env=env)

    assert result.returncode != 0
    said = "unmeasured: Doctest folder(s) not found: scirpts; Doctests not run, third-party import missing: demopkg."
    assert f"--rhiza-strict: {said}" in result.stdout, result.stdout
    assert "utils/plot.py (" in result.stdout, result.stdout


def test_a_wrong_example_is_reported_before_a_gap(subject: Callable[..., Subject]) -> None:
    """What was measured comes first."""
    repo = subject({**GAPS, "src/demopkg/wrong.py": WRONG})

    result = repo.run("test_docstrings", args=("--rhiza-strict",), env={"RHIZA_DOCTEST_FOLDERS": "src scirpts"})

    assert result.returncode != 0
    assert "Doctest summary" in result.stdout, result.stdout
    assert "unmeasured:" not in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("files", "env", "said"),
    [
        ({"README.md": "# Demo\n"}, {}, "No doctest folder found (looked for: src)"),
        ({".rhiza/.env": "SOURCE_FOLDER=lib\n"}, {}, "No doctest folder found (looked for: lib)"),
        (
            {".rhiza/.env": "SOURCE_FOLDER=src\n", "src/a.py": RIGHT},
            {"RHIZA_DOCTEST_FOLDERS": "not-here"},
            "No doctest folder found (looked for: not-here)",
        ),
        ({"src/a.py": '"""Only prose."""\n'}, {}, "No doctests were found in any module"),
        # Python 3.13 and later count a skipped example as attempted (#211).
        ({"src/a.py": SKIPPED}, {}, "No doctests were found in any module"),
        ({"src/a.py": RIGHT}, {"RHIZA_DOCTEST_EXCLUDE": "src"}, "No doctests were found in any module"),
    ],
    ids=["no-folder", "env-file", "variable-first", "no-examples", "skipped-examples", "all-excluded"],
)
def test_nothing_to_run_is_unmeasured(
    subject: Callable[..., Subject], files: dict[str, str], env: dict[str, str], said: str
) -> None:
    """And the reason names the folder that was looked for."""
    result = subject(files).run("test_docstrings", args=("--rhiza-strict",), env=env)

    assert result.returncode != 0
    assert f"unmeasured: {said}" in result.stdout, result.stdout


def test_the_env_file_is_read_leniently(tmp_path: Path) -> None:
    """A line that cannot be read is passed over (#53), and a comment may hold a ``=`` (#216)."""
    env = tmp_path / ".env"
    env.write_text('# SOURCE_FOLDER=old\n#A=1\n\nBROKEN\n=novalue\nexport SOURCE_FOLDER="lib"\n', encoding="utf-8")

    assert read_rhiza_env(env) == {"SOURCE_FOLDER": "lib"}


class TestExcludedFiles:
    """``RHIZA_DOCTEST_EXCLUDE`` leaves out Python files that are data, and says so (#212)."""

    TREE = {
        "src/demopkg/__init__.py": RIGHT,
        "src/demopkg/templates/job.py": TEMPLATE,
        "src/scripts/job.py": TEMPLATE,
    }

    def test_named_files_are_left_out_visibly(self, subject: Callable[..., Subject]) -> None:
        """In strict mode too."""
        env = {"RHIZA_DOCTEST_EXCLUDE": "src/demopkg/templates src/scripts/job.py"}

        result = subject(self.TREE).run("test_docstrings", args=("--rhiza-strict",), env=env)

        assert result.returncode == 0, result.stdout + result.stderr
        said = "RHIZA_DOCTEST_EXCLUDE: src/demopkg/templates/job.py, src/scripts/job.py"
        assert said in result.stdout, result.stdout

    def test_a_broken_file_that_is_not_named_still_fails(self, subject: Callable[..., Subject]) -> None:
        """And an entry that does nothing is reported."""
        env = {"RHIZA_DOCTEST_EXCLUDE": "src/demopkg/templates src/typo /etc"}

        result = subject(self.TREE).run("test_docstrings", env=env)

        assert result.returncode != 0
        assert "1 unimportable module(s): src/scripts/job.py" in result.stdout, result.stdout
        assert "names no Python file in the tested folders: src/typo, /etc" in result.stdout, result.stdout

    @pytest.mark.parametrize("folder", ["src", "./src", "lib/../src", "src/../src"])
    def test_what_is_reported_as_left_out_is_never_tested(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str
    ) -> None:
        """The report and the walk mean the same file, however either is spelled (#231)."""
        (tmp_path / "lib").mkdir()
        (tmp_path / "src" / "pkg").mkdir(parents=True)
        (tmp_path / "src" / "pkg" / "job.py").touch()
        tested = tmp_path / folder
        files = ["src/pkg/job.py", "./src/pkg/job.py", "src//pkg/job.py", "lib/../src/pkg/job.py"]
        others = ["src/pkg/../pkg/job.py", "src/*/job.py", "src/**/job.py", "src/pkg", "src/pkg/"]

        for entry in [*files, *others]:
            monkeypatch.setenv("RHIZA_DOCTEST_EXCLUDE", entry)
            assert excluded_files(tmp_path, [tested]) == (set(tested.rglob("*.py")), []), entry

    def test_only_python_files_in_the_folders_can_be_left_out(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Nothing else was going to be tested (#225), nor a file reached through a folder (#231)."""
        (tmp_path / "src" / "odd.py").mkdir(parents=True)
        (tmp_path / "src" / "notes.txt").touch()
        (tmp_path / "conf.py").touch()
        entries = ["src/odd.py", "src/notes.txt", "src/../conf.py"]
        monkeypatch.setenv("RHIZA_DOCTEST_EXCLUDE", " ".join(entries))

        assert excluded_files(tmp_path, [tmp_path / "src"]) == (frozenset(), entries)


class TestProjectsThatRaiseWarnings:
    """``filterwarnings = error`` is about the project's warnings, not this package's (#224)."""

    INI = {"pytest.ini": "[pytest]\nfilterwarnings = error\n", "src/demopkg/__init__.py": RIGHT}

    def test_the_checks_own_warnings_are_shown_and_not_raised(self, subject: Callable[..., Subject]) -> None:
        """All four of them."""
        repo = subject({**self.INI, "src/demopkg/data.py": TEMPLATE, "src/demopkg/extra.py": ABSENT})
        env = {"RHIZA_DOCTEST_EXCLUDE": "src/demopkg/data.py no", "RHIZA_DOCTEST_FOLDERS": "src nope"}

        result = repo.run("test_docstrings", env=env)

        assert result.returncode == 0, result.stdout + result.stderr
        assert "Left out of the doctests" in result.stdout, result.stdout
        assert "names no Python file" in result.stdout, result.stdout
        assert "Could not import demopkg.extra" in result.stdout, result.stdout
        assert "Doctest folder(s) not found: nope" in result.stdout, result.stdout

    def test_a_warning_from_the_projects_own_code_is_still_an_error(self, subject: Callable[..., Subject]) -> None:
        """The project asked for that."""
        repo = subject({**self.INI, "src/demopkg/old.py": "import warnings\n\nwarnings.warn('gone soon')\n"})

        result = repo.run("test_docstrings")

        assert result.returncode != 0
        assert "1 unimportable module(s): demopkg.old" in result.stdout, result.stdout
