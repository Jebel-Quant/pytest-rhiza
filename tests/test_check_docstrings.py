"""Tests for ``checks/test_docstrings.py``: how it finds modules, what it runs, and how it fails.

One project holds many cases where it can, since the check names every module it reports.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import logging
import re
import sys
import types
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from conftest import Subject

from pytest_rhiza._discovery import iter_doctest_modules
from pytest_rhiza._source_folder import excluded_files, read_rhiza_env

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
    result = subject(dict.fromkeys(files, WRONG) | {"utils/point.py": DATACLASS.replace("\n1\n", "\n2\n")}).fails(
        "test_docstrings", "Doctest summary", env={"RHIZA_DOCTEST_FOLDERS": "src utils pkgroot src utils"}
    )
    found = re.findall(r"^File .*, line \d+, in ([\w.]+)", result, re.MULTILINE)
    assert sorted(found) == sorted([*files.values(), "point"]), result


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

    repo.passes("test_docstrings", "1 passed", args=("--rhiza-strict",), env={"RHIZA_DOCTEST_FOLDERS": "src utils"})
    assert not list(repo.path.rglob("ran"))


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

    result = repo.fails("test_docstrings", "in beta.wrong", env={"RHIZA_DOCTEST_FOLDERS": "src scripts"})
    named = re.search(r"(\d+) unimportable module\(s\): (.*)", result)
    assert named, result
    assert int(named[1]) == len(broken)
    assert all(label in named[2] for label, _ in broken.values()), named[2]


GAPS = {"src/demopkg/__init__.py": RIGHT, "src/demopkg/extra.py": ABSENT, "utils/plot.py": ABSENT}


def test_a_gap_fails_in_strict_mode(subject: Callable[..., Subject]) -> None:
    """All gaps in one report (#158, #159). This check asks for strict mode itself, so both spellings."""
    folders = {"RHIZA_DOCTEST_FOLDERS": "src utils scirpts"}
    missing = "Doctest folder(s) not found: scirpts; Doctests not run, third-party import missing: demopkg."
    said = (f"--rhiza-strict: unmeasured: {missing}", "utils/plot.py (")

    subject(GAPS).fails("test_docstrings", *said, args=("--rhiza-strict",), env=folders)
    subject(GAPS).fails("test_docstrings", *said, env={**folders, "RHIZA_STRICT": "1"})

    # A wrong example is reported first: it was measured.
    wrong = subject({**GAPS, "src/demopkg/wrong.py": WRONG})
    assert "unmeasured:" not in wrong.fails("test_docstrings", "Doctest summary", args=("--rhiza-strict",), env=folders)


@pytest.mark.parametrize(
    ("files", "env", "said"),
    [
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
    ids=["env-file", "variable-first", "no-examples"],
)
def test_nothing_to_run_is_unmeasured(
    subject: Callable[..., Subject], files: dict[str, str], env: dict[str, str], said: str
) -> None:
    """And the reason names the folder that was looked for."""
    subject(files).fails("test_docstrings", f"unmeasured: {said}", args=("--rhiza-strict",), env=env)


def test_the_env_file_is_read_leniently(tmp_path: Path) -> None:
    """A line that cannot be read is passed over (#53), and a comment may hold a ``=`` (#216)."""
    env = tmp_path / ".env"
    env.write_text('# SOURCE_FOLDER=old\n#A=1\n\nBROKEN\n=novalue\nexport SOURCE_FOLDER="lib"\n', encoding="utf-8")

    assert read_rhiza_env(env) == {"SOURCE_FOLDER": "lib"}


def test_a_broken_file_that_is_not_named_still_fails(subject: Callable[..., Subject]) -> None:
    """``RHIZA_DOCTEST_EXCLUDE`` leaves out files that are data (#212). An entry that does nothing is reported."""
    files = {"src/demopkg/__init__.py": RIGHT, "src/demopkg/templates/job.py": TEMPLATE, "src/scripts/job.py": TEMPLATE}
    subject(files).fails(
        "test_docstrings",
        "1 unimportable module(s): src/scripts/job.py",
        "names no Python file in the tested folders: src/typo, /etc",
        env={"RHIZA_DOCTEST_EXCLUDE": "src/demopkg/templates src/typo /etc"},
    )


def test_what_is_reported_as_left_out_is_never_tested(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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


def test_only_python_files_in_the_folders_can_be_left_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing else was going to be tested (#225), nor a file reached through a folder (#231)."""
    (tmp_path / "src" / "odd.py").mkdir(parents=True)
    (tmp_path / "src" / "notes.txt").touch()
    (tmp_path / "conf.py").touch()
    entries = ["src/odd.py", "src/notes.txt", "src/../conf.py"]
    monkeypatch.setenv("RHIZA_DOCTEST_EXCLUDE", " ".join(entries))

    assert excluded_files(tmp_path, [tmp_path / "src"]) == (frozenset(), entries)


# ``filterwarnings = error`` is about the project's warnings, not this package's (#224).
INI = {"pytest.ini": "[pytest]\nfilterwarnings = error\n", "src/demopkg/__init__.py": RIGHT}


def test_the_checks_own_warnings_are_shown_and_not_raised(subject: Callable[..., Subject]) -> None:
    """All four: a missing folder (#158), an optional package (#159). No skip, which would fail a no-skip gate."""
    files = {"src/demopkg/data.py": TEMPLATE, "src/demopkg/extra.py": ABSENT, "utils/plot.py": ABSENT}
    output = subject({**INI, **files}).passes(
        "test_docstrings",
        "Left out of the doctests",
        "names no Python file",
        "Could not import demopkg.extra",
        "plot.py: No module named",
        "Doctest folder(s) not found: nope",
        env={
            "RHIZA_DOCTEST_EXCLUDE": "src/demopkg/data.py no",
            "RHIZA_DOCTEST_FOLDERS": "src utils nope",
            "RHIZA_STRICT": "0",
        },
    )
    assert "skipped" not in output, output


def test_a_warning_from_the_projects_own_code_is_still_an_error(subject: Callable[..., Subject]) -> None:
    """The project asked for that."""
    subject({**INI, "src/demopkg/old.py": "import warnings\n\nwarnings.warn('gone soon')\n"}).fails(
        "test_docstrings", "1 unimportable module(s): demopkg.old"
    )


Walk = Callable[..., tuple[list[str], list[Path], list[str]]]


@pytest.fixture
def walk() -> Iterator[Walk]:
    """Return a function walking folders, and forget every module it imported afterwards.

    It returns the names and files of the modules, and ``sys.path`` as the walk left it. The walk's
    own cleanup goes through ``monkeypatch``, which is undone before the function returns.
    """
    before = dict(sys.modules)

    def run(*folders: Path) -> tuple[list[str], list[Path], list[str]]:
        """Walk ``folders``."""
        with pytest.MonkeyPatch.context() as patch:
            modules = list(iter_doctest_modules(logging.getLogger(__name__), patch, list(folders), [], []))
            path = list(sys.path)
        return [module.__name__ for module in modules], [Path(str(module.__file__)) for module in modules], path

    yield run
    for name in set(sys.modules) - set(before):
        del sys.modules[name]
    sys.modules.update(before)


def test_packages_come_first_then_loose_files_each_sorted(subject: Callable[..., Subject], walk: Walk) -> None:
    """So a failure is the same on every machine. A package below a plain folder keeps its full name."""
    files = ["a_script", "pkg_b/__init__", "pkg_a/__init__", "pkg_a/mod", "pkg_a/inner/__init__", "ns/pkg/__init__"]
    root = subject({f"disc_{name}.py": "" for name in files}, git=False).path

    names = ["ns.pkg", "pkg_a", "pkg_a.inner", "pkg_a.mod", "pkg_b", "a_script"]
    assert walk(root)[0] == [f"disc_{name}" for name in names]


def test_same_named_scripts_in_two_folders_are_both_found(subject: Callable[..., Subject], walk: Walk) -> None:
    """The second must not be answered with the first one's module."""
    root = subject({"one/disc_same.py": "", "two/disc_same.py": ""}, git=False).path

    assert walk(root / "one", root / "two")[1] == [root / "one/disc_same.py", root / "two/disc_same.py"]


def test_a_script_imported_by_its_neighbour_runs_once(subject: Callable[..., Subject], walk: Walk) -> None:
    """Loading it again would repeat whatever it does on import."""
    root = subject(
        {
            "disc_a.py": "import disc_b",
            "disc_b.py": "from pathlib import Path\nwith Path(__file__).with_suffix('.log').open('a') as f:\n"
            "    f.write('x')\n",
        },
        git=False,
    ).path

    assert walk(root)[0] == ["disc_a", "disc_b"]
    assert (root / "disc_b.log").read_text(encoding="utf-8") == "x"


def test_a_script_leaves_nothing_behind(subject: Callable[..., Subject], walk: Walk) -> None:
    """Nor does it replace a loaded module of the same name, here the standard library's."""
    root = subject({"sub/disc_tool.py": "", "json.py": ""}, git=False).path
    path, loaded = list(sys.path), sys.modules["json"]

    names, _, during = walk(root)

    assert names == ["_rhiza_loose_json", "sub.disc_tool"]
    assert during == [str(root), *path, str(root / "sub")]
    assert sys.path == path
    assert not {"sub.disc_tool", "_rhiza_loose_json"} & set(sys.modules)
    assert sys.modules["json"] is loaded


def test_a_same_named_package_from_elsewhere_is_replaced_then_restored(
    subject: Callable[..., Subject], walk: Walk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folder's own copy is what gets measured, submodules included."""
    root = subject(
        {
            "installed/disc_dup/__init__.py": "",
            "installed/disc_dup/mod.py": "",
            "src/disc_dup/__init__.py": "",
            "src/disc_dup/mod.py": "",
        },
        git=False,
    ).path
    with monkeypatch.context() as patch:
        patch.syspath_prepend(str(root / "installed"))
        installed = __import__("disc_dup.mod")

    _, files, _ = walk(root / "src")

    assert files == [root / "src/disc_dup/__init__.py", root / "src/disc_dup/mod.py"]
    assert sys.modules["disc_dup"] is installed


def test_discovery_helper_edge_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Missing-dependency filtering, eviction locations, and unloaded script specs are reported accurately."""
    # Non-ModuleNotFoundError ImportError and nameless ModuleNotFoundError are broken, not optional deps.
    pkg = tmp_path / "src" / "disc_err"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "imp.py").write_text('raise ImportError("bad", name="third_party.mod")\n', encoding="utf-8")
    (pkg / "nameless.py").write_text('raise ModuleNotFoundError("no name")\n', encoding="utf-8")

    broken: list[tuple[str, str]] = []
    uninstalled: list[tuple[str, str]] = []
    with monkeypatch.context() as patch:
        list(iter_doctest_modules(logging.getLogger(__name__), patch, [tmp_path / "src"], broken, uninstalled))
    assert [name for name, _ in broken] == ["disc_err.imp", "disc_err.nameless"]
    assert uninstalled == []

    # Evicting a shadowed package logs either its path or "an unknown location" when it has no __path__.
    shadow_pkg = tmp_path / "evict" / "disc_shadow"
    shadow_pkg.mkdir(parents=True)
    (shadow_pkg / "__init__.py").write_text("", encoding="utf-8")
    caplog.set_level(logging.INFO)

    elsewhere = (tmp_path / "elsewhere").resolve()
    for fake_path, expected in (
        ([str(elsewhere)], str([str(elsewhere)])),
        (None, "an unknown location"),
    ):
        fake = types.ModuleType("disc_shadow")
        if fake_path is not None:
            fake.__path__ = fake_path
        caplog.clear()
        with monkeypatch.context() as patch:
            patch.setitem(sys.modules, "disc_shadow", fake)
            list(iter_doctest_modules(logging.getLogger(__name__), patch, [tmp_path / "evict"], [], []))
        assert expected in caplog.text

    # Loose scripts whose importlib spec or loader is missing fail as ImportError (not AttributeError).
    loose_dir = tmp_path / "loose"
    loose_dir.mkdir()
    (loose_dir / "tool.py").write_text("VALUE = 1\n", encoding="utf-8")
    for spec in (None, importlib.machinery.ModuleSpec("_rhiza_loose_tool", loader=None)):
        broken_loose: list[tuple[str, str]] = []
        with monkeypatch.context() as patch:
            patch.setattr(importlib.util, "spec_from_file_location", lambda *_args, _s=spec: _s)
            list(iter_doctest_modules(logging.getLogger(__name__), patch, [loose_dir], broken_loose, []))
        assert len(broken_loose) == 1
        assert broken_loose[0][1].startswith("ImportError:")
