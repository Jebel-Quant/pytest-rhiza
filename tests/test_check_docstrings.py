"""Tests for ``checks/test_docstrings.py``: how it finds modules, what it runs, and how it fails.

One project holds many cases where it can, since the check names every module it reports.
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from pytest_rhiza._discovery import iter_doctest_modules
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
        (
            # Python 3.13 and later count a skipped example as attempted (#211).
            {"src/a.py": '"""Only prose."""\n', "src/b.py": SKIPPED, "src/c.py": RIGHT},
            {"RHIZA_DOCTEST_EXCLUDE": "src/c.py"},
            "No doctests were found in any module",
        ),
    ],
    ids=["no-folder", "env-file", "variable-first", "no-examples"],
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

    def test_what_is_reported_as_left_out_is_never_tested(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The report and the walk mean the same file, however either is spelled (#231)."""
        (tmp_path / "lib").mkdir()
        (tmp_path / "src" / "pkg").mkdir(parents=True)
        (tmp_path / "src" / "pkg" / "job.py").touch()
        files = ["src/pkg/job.py", "./src/pkg/job.py", "src//pkg/job.py", "lib/../src/pkg/job.py"]
        others = ["src/pkg/../pkg/job.py", "src/*/job.py", "src/**/job.py", "src/pkg", "src/pkg/"]

        for tested in (tmp_path / folder for folder in ("src", "./src", "lib/../src", "src/../src")):
            for entry in [*files, *others]:
                monkeypatch.setenv("RHIZA_DOCTEST_EXCLUDE", entry)
                assert excluded_files(tmp_path, [tested]) == (set(tested.rglob("*.py")), []), (tested, entry)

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


LOGGER = logging.getLogger(__name__)


@dataclass
class Found:
    """What one walk returned and recorded."""

    names: list[str]
    broken: dict[str, str] = field(default_factory=dict)
    uninstalled: dict[str, str] = field(default_factory=dict)
    path: list[str] = field(default_factory=list)
    files: list[Path] = field(default_factory=list)


Walk = Callable[..., Found]


@pytest.fixture
def tree(tmp_path: Path) -> Callable[..., Path]:
    """Return a function writing files, given as path to content, below ``tmp_path``."""

    def write(files: dict[str, str]) -> Path:
        """Write ``files`` and return the directory holding them."""
        for name, content in files.items():
            target = tmp_path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return tmp_path

    return write


@pytest.fixture
def walk() -> Iterator[Walk]:
    """Return a function walking folders, and forget every module it imported afterwards.

    The walk's own cleanup goes through ``monkeypatch``, which is undone before the function
    returns, so a test can look at what is left.
    """
    before = dict(sys.modules)

    def run(*folders: Path) -> Found:
        """Walk ``folders`` and return what was found."""
        broken: list[tuple[str, str]] = []
        uninstalled: list[tuple[str, str]] = []
        with pytest.MonkeyPatch.context() as patch:
            modules = list(iter_doctest_modules(LOGGER, patch, list(folders), broken, uninstalled))
            path = list(sys.path)
        return Found(
            names=[module.__name__ for module in modules],
            broken=dict(broken),
            uninstalled=dict(uninstalled),
            path=path,
            files=[Path(str(module.__file__)) for module in modules],
        )

    yield run
    for name in set(sys.modules) - set(before):
        del sys.modules[name]
    sys.modules.update(before)


class TestWhatIsFound:
    """Which files the walk returns, under which names, and in what order."""

    def test_packages_come_first_then_loose_files_each_sorted(self, tree: Callable[..., Path], walk: Walk) -> None:
        """The order is fixed, so a failure on one machine is the same failure on another."""
        root = tree(
            {
                "disc_a_script.py": "",
                "disc_pkg_b/__init__.py": "",
                "disc_pkg_a/__init__.py": "",
                "disc_pkg_a/mod.py": "",
                "disc_pkg_a/inner/__init__.py": "",
            }
        )

        assert walk(root).names == ["disc_pkg_a", "disc_pkg_a.inner", "disc_pkg_a.mod", "disc_pkg_b", "disc_a_script"]

    def test_a_package_below_a_namespace_keeps_its_full_name(self, tree: Callable[..., Path], walk: Walk) -> None:
        """Both halves of a namespace directory are found: its package and its loose file."""
        root = tree({"disc_ns/pkg/__init__.py": "", "disc_ns/loose.py": ""})

        assert walk(root).names == ["disc_ns.pkg", "disc_ns.loose"]

    def test_a_folder_that_is_a_package_is_named_from_its_parent(self, tree: Callable[..., Path], walk: Walk) -> None:
        """A flat layout names its package as the folder, and each module is found once."""
        root = tree({"disc_flat/__init__.py": "", "disc_flat/mod.py": ""})

        assert walk(root / "disc_flat").names == ["disc_flat", "disc_flat.mod"]

    def test_hidden_directories_are_never_imported(self, tree: Callable[..., Path], walk: Walk) -> None:
        """A file below one would raise if it were imported (#174, #185)."""
        hidden = [".venv/dep/__init__.py", ".venv/loose.py", "disc_pkg/.cache/mod.py"]
        root = tree({"disc_pkg/__init__.py": "", **dict.fromkeys(hidden, "raise RuntimeError")})

        found = walk(root)

        assert found.names == ["disc_pkg"]
        assert found.broken == {}

    def test_same_named_scripts_in_two_folders_are_both_found(self, tree: Callable[..., Path], walk: Walk) -> None:
        """The second must not be answered with the first one's module."""
        root = tree({"one/disc_same.py": "", "two/disc_same.py": ""})

        assert walk(root / "one", root / "two").files == [root / "one/disc_same.py", root / "two/disc_same.py"]

    def test_a_script_imported_by_its_neighbour_runs_once(self, tree: Callable[..., Path], walk: Walk) -> None:
        """Loading it again would repeat whatever it does on import."""
        root = tree(
            {
                "disc_a.py": "import disc_b",
                "disc_b.py": "from pathlib import Path\nwith Path(__file__).with_suffix('.log').open('a') as f:\n"
                "    f.write('x')\n",
            }
        )

        assert walk(root).names == ["disc_a", "disc_b"]
        assert (root / "disc_b.log").read_text(encoding="utf-8") == "x"


class TestImportFailures:
    """Whose fault a failed import is decides which list it lands in."""

    def test_the_projects_own_failure_is_broken(self, tree: Callable[..., Path], walk: Walk) -> None:
        """In a package or a script. Its examples went unrun, and the modules beside it are still found."""
        errors = {
            "raise ValueError('boom')": "ValueError: boom",
            "raise SystemExit(3)": "SystemExit: 3",
            "import disc_pkg.gone": "ModuleNotFoundError: No module named 'disc_pkg.gone'",
            "from disc_pkg import gone": "ImportError: cannot import name 'gone'",
        }
        files = {
            name: content
            for number, content in enumerate(errors)
            for name in (f"disc_pkg/m{number}.py", f"disc_s{number}.py")
        }

        found = walk(tree({"disc_pkg/__init__.py": "", "disc_pkg/other.py": "", **files}))

        assert found.names == ["disc_pkg", "disc_pkg.other"]
        assert len(found.broken) == len(files)
        for error in errors.values():
            assert sum(message.startswith(error) for message in found.broken.values()) == 2, error
        assert found.uninstalled == {}

    def test_an_uninstalled_third_party_module_is_set_aside(self, tree: Callable[..., Path], walk: Walk) -> None:
        """An optional extra the environment lacks is a warning, not a defect."""
        lacking = dict.fromkeys(("disc_pkg/mod.py", "disc_script.py"), "import disc_not_installed")

        with pytest.warns(UserWarning, match="disc_not_installed") as warned:
            found = walk(tree({"disc_pkg/__init__.py": "", **lacking}))

        assert len(warned) == 2
        assert found.names == ["disc_pkg"]
        assert found.broken == {}
        assert list(found.uninstalled.values()) == ["No module named 'disc_not_installed'"] * 2

    def test_a_module_missing_from_another_tested_folder_is_broken(self, tree: Callable[..., Path], walk: Walk) -> None:
        """It has another top-level name, but it is this project's all the same (#176)."""
        root = tree({"one/disc_one/__init__.py": "import disc_two.gone", "two/disc_two/__init__.py": ""})

        found = walk(root / "one", root / "two")

        assert list(found.broken) == ["disc_one"]
        assert found.uninstalled == {}


class TestTheInterpreterAfterwards:
    """The walk changes ``sys.path`` and ``sys.modules``, which the rest of a session shares."""

    def test_sys_path_is_restored(self, tree: Callable[..., Path], walk: Walk) -> None:
        """A tested folder goes first, a subfolder of scripts last, and neither stays."""
        root = tree({"sub/disc_tool.py": ""})
        before = list(sys.path)

        found = walk(root)

        assert found.path == [str(root), *before, str(root / "sub")]
        assert sys.path == before

    def test_a_script_leaves_no_module_behind(self, tree: Callable[..., Path], walk: Walk) -> None:
        """Nor does it replace a loaded module of the same name, here the standard library's."""
        root = tree({"disc_script.py": "", "json.py": ""})
        loaded = sys.modules["json"]

        assert walk(root).names == ["disc_script", "_rhiza_loose_json"]

        assert "disc_script" not in sys.modules
        assert "_rhiza_loose_json" not in sys.modules
        assert sys.modules["json"] is loaded

    def test_a_same_named_package_from_elsewhere_is_replaced_then_restored(
        self, tree: Callable[..., Path], walk: Walk, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The folder's own copy is what gets measured, submodules included."""
        root = tree(
            {
                "installed/disc_dup/__init__.py": "",
                "installed/disc_dup/mod.py": "",
                "src/disc_dup/__init__.py": "",
                "src/disc_dup/mod.py": "",
            }
        )
        with monkeypatch.context() as patch:
            patch.syspath_prepend(str(root / "installed"))
            installed = __import__("disc_dup.mod")

        found = walk(root / "src")

        assert found.files == [root / "src/disc_dup/__init__.py", root / "src/disc_dup/mod.py"]
        assert sys.modules["disc_dup"] is installed
