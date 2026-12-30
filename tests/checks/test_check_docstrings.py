"""Subject-repository tests for ``checks/test_docstrings.py``.

The check discovers Python under configured folders, imports each module and runs its
doctests. Three properties are worth pinning, and none of them could be observed before
this file existed:

* **Where it looks.** ``RHIZA_DOCTEST_FOLDERS``, then ``SOURCE_FOLDER`` from
  ``.rhiza/.env``, then ``src``. #1517 is the bug that ordering exists to fix — a project
  keeping Python outside its source root had its examples silently skipped.
* **What it reaches.** Packages, namespace-nested packages, and loose scripts in a folder
  with no ``__init__.py`` are three different discovery paths.
* **How it fails.** A wrong example fails, and so does a package module or loose script
  whose import is broken by its own code (#116, #129). A module stopped only by an
  uninstalled third-party module warns and is skipped — an optional extra the gate's
  environment lacks is not a defect in the code under test.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from pytest_rhiza._source_folder import excluded_files, read_rhiza_env

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

PASSING_PACKAGE = '''
"""A demonstration package.

Examples:
    >>> 1 + 1
    2
"""
'''

# Imports its sibling, so that by the time the walk reaches `beta` it is already in
# sys.modules — resolved from the folder under test, which is the case eviction must not
# disturb. Discovery is sorted, so `alpha` reliably comes first.
IMPORTS_A_SIBLING = '''
"""A package that imports its sibling.

Examples:
    >>> 1
    1
"""

import beta  # noqa: F401
'''

PASSING_MODULE = '''
"""A demonstration module.

Examples:
    >>> "rhiza".upper()
    'RHIZA'
"""
'''

FAILING_MODULE = '''
"""A module whose example is wrong.

Examples:
    >>> 2 + 2
    5
"""
'''


# A loose script defining a dataclass under string annotations. `dataclasses` then looks the
# defining module up in `sys.modules` while it builds the class, so a script executed without
# being registered there raised on import — and was warned about and skipped, unmeasured (rhiza#1879).
DATACLASS_SCRIPT = '''
"""A script that defines a dataclass.

Examples:
    >>> Point(1, 2).x
    1
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Point:
    """A point."""

    x: int
    y: int
'''


class TestDiscoveryScope:
    """Which folders the check looks in, and what it does when it finds nothing."""

    def test_it_defaults_to_src_and_runs_the_examples_it_finds(self, subject: Callable[..., Subject]) -> None:
        """With nothing configured the folder is ``src``, covering both file shapes.

        ``__init__.py`` and a sibling module are separate branches of the module-name
        derivation — one names the package, the other the file — so both are present.
        """
        repo = subject(
            {"src/demopkg/__init__.py": PASSING_PACKAGE, "src/demopkg/greet.py": PASSING_MODULE},
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout

    def test_a_repository_with_no_source_folder_skips(self, subject: Callable[..., Subject]) -> None:
        """Nothing to measure is a skip that names what it looked for, not a pass."""
        repo = subject({"README.md": "# Demo\n"}, tag="v1.2.3")

        result = repo.run("test_docstrings")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "No doctest folder found (looked for: src)" in result.stdout, result.stdout

    def test_source_folder_from_the_rhiza_env_file_is_honoured(self, subject: Callable[..., Subject]) -> None:
        """A project whose Python lives outside ``src`` declares it in ``.rhiza/.env``."""
        repo = subject(
            {".rhiza/.env": "SOURCE_FOLDER=lib\n", "lib/demopkg/__init__.py": PASSING_PACKAGE},
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout

    def test_a_messy_env_file_is_parsed_rather_than_raised_on(self, subject: Callable[..., Subject]) -> None:
        """The legacy file's whole grammar, including the parts that do not parse.

        #53 replaced ``dotenv_values`` with a stdlib parser, so the shapes python-dotenv
        used to absorb are now this repository's problem: a comment, a blank line, an
        ``export`` prefix, a quoted value, and — the two that matter — a line with no ``=``
        and a line with no name. Both are skipped rather than raised on, and the lines
        around them are still read, which is what this asserts by finding ``lib``.

        A stray line in a file the current toolchain no longer writes must not be able to
        fail every check in the repository.
        """
        repo = subject(
            {
                ".rhiza/.env": ('# where the python lives\n\nexport SOURCE_FOLDER="lib"\nBROKEN\n=novalue\n'),
                "lib/demopkg/__init__.py": PASSING_PACKAGE,
            },
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout

    def test_a_commented_out_setting_is_not_read(self, tmp_path: Path) -> None:
        """A comment may hold an ``=``, and is still a comment (#216)."""
        env = tmp_path / ".env"
        env.write_text("# SOURCE_FOLDER=old\n#OTHER=1\nSOURCE_FOLDER=lib\n", encoding="utf-8")

        assert read_rhiza_env(env) == {"SOURCE_FOLDER": "lib"}

    def test_an_env_file_pointing_at_nothing_skips_naming_the_folder(self, subject: Callable[..., Subject]) -> None:
        """The skip reason has to name the configured folder, or it is unactionable."""
        repo = subject({".rhiza/.env": "SOURCE_FOLDER=nowhere\n"}, tag="v1.2.3")

        result = repo.run("test_docstrings")

        assert "No doctest folder found (looked for: nowhere)" in result.stdout, result.stdout

    def test_the_environment_variable_overrides_the_env_file(self, subject: Callable[..., Subject]) -> None:
        """A wrapper around the gate sets ``RHIZA_DOCTEST_FOLDERS`` to its source folder.

        Also the multi-folder and duplicate cases: the value is whitespace-separated and
        ``src`` appears twice, which must not run the same folder's examples twice.
        """
        repo = subject(
            {
                ".rhiza/.env": "SOURCE_FOLDER=ignored\n",
                "src/demopkg/__init__.py": PASSING_PACKAGE,
                "utils/greet.py": PASSING_MODULE,
            },
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "src utils src missing"})

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout

    def test_a_configured_folder_that_does_not_exist_skips(self, subject: Callable[..., Subject]) -> None:
        """A folder named but absent leaves nothing configured, which is the skip case."""
        repo = subject({"src/demopkg/__init__.py": PASSING_PACKAGE}, tag="v1.2.3")

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "not-here"})

        assert "No doctest folder found (looked for: not-here)" in result.stdout, result.stdout


class TestPartlyMissingFolders:
    """A misspelt folder beside a real one: named always, fatal only in strict mode (#158)."""

    def test_lenient_mode_passes_and_warns_naming_the_folder(self, subject: Callable[..., Subject]) -> None:
        """A pass, not a skip: a consumer's no-skip guard must not go red on upgrade."""
        repo = subject({"src/demopkg/__init__.py": PASSING_PACKAGE}, tag="v1.2.3")

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "src scirpts", "RHIZA_STRICT": "0"})

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout
        assert "skipped" not in result.stdout, result.stdout
        assert "Doctest folder(s) not found: scirpts" in result.stdout, result.stdout

    @pytest.mark.parametrize(
        ("args", "env"),
        [(("--rhiza-strict",), {}), ((), {"RHIZA_STRICT": "1"})],
        ids=["flag", "variable"],
    )
    def test_strict_mode_fails_naming_the_folder(
        self, subject: Callable[..., Subject], args: tuple[str, ...], env: dict[str, str]
    ) -> None:
        """Both spellings, because this check asks for strict mode itself."""
        repo = subject({"src/demopkg/__init__.py": PASSING_PACKAGE}, tag="v1.2.3")

        result = repo.run("test_docstrings", args=args, env={"RHIZA_DOCTEST_FOLDERS": "src scirpts", **env})

        assert result.returncode != 0, result.stdout + result.stderr
        assert "--rhiza-strict: unmeasured: Doctest folder(s) not found: scirpts" in result.stdout, result.stdout

    def test_a_wrong_example_takes_precedence(self, subject: Callable[..., Subject]) -> None:
        """The defect that was measured is reported, not the folder that was not."""
        repo = subject(
            {"src/demopkg/__init__.py": PASSING_PACKAGE, "src/demopkg/wrong.py": FAILING_MODULE},
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings", args=("--rhiza-strict",), env={"RHIZA_DOCTEST_FOLDERS": "src scirpts"})

        assert result.returncode != 0, result.stdout + result.stderr
        assert "Doctest summary" in result.stdout, result.stdout
        assert "unmeasured:" not in result.stdout, result.stdout


class TestUninstalledThirdPartyImports:
    """Examples behind a missing optional extra: tolerated, but not in strict mode (#159)."""

    FILES = {
        "src/demopkg/__init__.py": PASSING_PACKAGE,
        "src/demopkg/extra.py": "import no_such_module_anywhere  # noqa: F401\n",
        "utils/greet.py": PASSING_MODULE,
        "utils/plot.py": "import no_such_module_anywhere  # noqa: F401\n",
    }

    def test_lenient_mode_passes_and_warns_naming_each_module(self, subject: Callable[..., Subject]) -> None:
        """A pass, not a skip: a consumer's no-skip guard must not go red on upgrade."""
        repo = subject(self.FILES, tag="v1.2.3")

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "src utils", "RHIZA_STRICT": "0"})

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout
        assert "skipped" not in result.stdout, result.stdout
        assert "Could not import demopkg.extra" in result.stdout, result.stdout
        assert "plot.py: No module named" in result.stdout, result.stdout

    def test_strict_mode_fails_naming_each_module(self, subject: Callable[..., Subject]) -> None:
        """A package module and a loose script take different walks, and both are named."""
        repo = subject(self.FILES, tag="v1.2.3")

        result = repo.run("test_docstrings", args=("--rhiza-strict",), env={"RHIZA_DOCTEST_FOLDERS": "src utils"})

        assert result.returncode != 0, result.stdout + result.stderr
        verdict = "--rhiza-strict: unmeasured: Doctests not run, third-party import missing: demopkg.extra ("
        assert verdict in result.stdout, result.stdout
        assert "utils/plot.py (" in result.stdout, result.stdout

    def test_strict_mode_names_a_missing_folder_as_well(self, subject: Callable[..., Subject]) -> None:
        """Both gaps in one report, so fixing the first does not uncover the second."""
        repo = subject(self.FILES, tag="v1.2.3")

        result = repo.run("test_docstrings", args=("--rhiza-strict",), env={"RHIZA_DOCTEST_FOLDERS": "src scirpts"})

        assert result.returncode != 0, result.stdout + result.stderr
        assert "Doctest folder(s) not found: scirpts; Doctests not run" in result.stdout, result.stdout
        assert "demopkg.extra (" in result.stdout, result.stdout

    def test_a_wrong_example_takes_precedence(self, subject: Callable[..., Subject]) -> None:
        """The defect that was measured is reported, not the module that was not."""
        repo = subject({**self.FILES, "src/demopkg/wrong.py": FAILING_MODULE}, tag="v1.2.3")

        result = repo.run("test_docstrings", args=("--rhiza-strict",))

        assert result.returncode != 0, result.stdout + result.stderr
        assert "Doctest summary" in result.stdout, result.stdout
        assert "unmeasured:" not in result.stdout, result.stdout


class TestSkippedExamples:
    """An example marked ``+SKIP`` was not run, whatever the Python version counts (#211)."""

    SKIPPED = '"""Demo.\n\n>>> 1 + 1  # doctest: +SKIP\n3\n"""\n'

    def test_nothing_but_skipped_examples_is_unmeasured(self, subject: Callable[..., Subject]) -> None:
        """Python 3.13 and later include them in ``attempted``, so this passed there."""
        repo = subject({"src/demopkg/__init__.py": self.SKIPPED}, tag="v1.2.3")

        result = repo.run("test_docstrings", args=("--rhiza-strict",))

        assert result.returncode != 0, result.stdout + result.stderr
        assert "No doctests were found in any module" in result.stdout, result.stdout

    def test_a_skipped_example_beside_one_that_runs_is_fine(self, subject: Callable[..., Subject]) -> None:
        """Skipping one example is ordinary, as long as something else was measured."""
        repo = subject({"src/demopkg/__init__.py": self.SKIPPED, "src/demopkg/core.py": PASSING_MODULE}, tag="v1.2.3")

        result = repo.run("test_docstrings", args=("--rhiza-strict",))

        assert result.returncode == 0, result.stdout + result.stderr


class TestDiscoveryPaths:
    """Packages, namespace-nested packages and loose scripts are three different walks."""

    def test_a_namespace_nested_package_is_discovered(self, subject: Callable[..., Subject]) -> None:
        """``src/ns/pkg`` with no ``src/ns/__init__.py`` is still a package to walk."""
        repo = subject({"src/ns/pkg/__init__.py": PASSING_PACKAGE}, tag="v1.2.3")

        result = repo.run("test_docstrings")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout

    def test_loose_scripts_in_a_folder_without_an_init_are_run(self, subject: Callable[..., Subject]) -> None:
        """A ``utils/`` of standalone scripts is what #1517 was about — no package walk reaches it."""
        repo = subject({"utils/greet.py": PASSING_MODULE}, tag="v1.2.3")

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "utils"})

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout

    @pytest.mark.parametrize("path", ["src/ns/mod.py", "src/ns/deeper/mod.py"])
    def test_a_file_in_a_subfolder_without_an_init_is_run(self, subject: Callable[..., Subject], path: str) -> None:
        """Neither walk reached these, so a wrong example passed even in strict mode (#174)."""
        repo = subject({"src/demopkg/__init__.py": PASSING_PACKAGE, path: FAILING_MODULE}, tag="v1.2.3")

        result = repo.run("test_docstrings")

        assert result.returncode != 0, result.stdout + result.stderr
        assert "Doctest summary" in result.stdout, result.stdout

    def test_a_hidden_directory_is_left_out(self, subject: Callable[..., Subject]) -> None:
        """A virtual environment under a configured folder is not the project's code."""
        repo = subject({"scripts/ok.py": PASSING_MODULE, "scripts/.venv/bad.py": FAILING_MODULE}, tag="v1.2.3")

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "scripts"})

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout

    @pytest.mark.parametrize(
        ("folder", "hidden"),
        [("src", "src/.venv/lib/dep/"), (".", ".venv/lib/dep/"), ("src", "src/demopkg/.cache/")],
        ids=["below-src", "at-the-root", "inside-a-package"],
    )
    def test_a_hidden_package_is_left_out(self, subject: Callable[..., Subject], folder: str, hidden: str) -> None:
        """Its name starts with a dot, which importlib refused with a TypeError (#185)."""
        repo = subject(
            {"src/demopkg/__init__.py": PASSING_PACKAGE, f"{hidden}__init__.py": FAILING_MODULE}, tag="v1.2.3"
        )

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": folder})

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout

    def test_files_in_a_subfolder_can_import_each_other(self, subject: Callable[..., Subject]) -> None:
        """As namespace-package members and as scripts run from their own directory.

        ``a`` loads ``b`` before the walk reaches it, and ``b`` has a relative import of its
        own, so loading it again under another name would break it.
        """
        repo = subject(
            {
                "src/ns/a.py": PASSING_MODULE + "\nfrom . import b  # noqa: F401\n",
                "src/ns/b.py": PASSING_MODULE + "\nfrom .c import VALUE  # noqa: F401\n",
                "src/ns/c.py": "VALUE = 1\n",
                "src/tools/run.py": PASSING_MODULE + "\nimport tool_helper  # noqa: F401\n",
                "src/tools/tool_helper.py": PASSING_MODULE,
            },
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings", args=("--rhiza-strict",))

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout

    def test_a_folder_that_is_itself_a_package_is_left_to_the_package_walk(
        self, subject: Callable[..., Subject]
    ) -> None:
        """With an ``__init__.py`` at its root the folder is a package, and is walked once."""
        repo = subject(
            {"pkgroot/__init__.py": PASSING_PACKAGE, "pkgroot/greet.py": PASSING_MODULE},
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "pkgroot"})

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout


class TestExcludedFiles:
    """``RHIZA_DOCTEST_EXCLUDE`` leaves out Python files that are data, and says so (#212)."""

    TREE = {
        "src/demopkg/__init__.py": PASSING_PACKAGE,
        "src/demopkg/core.py": PASSING_MODULE,
        "src/demopkg/templates/job.py": "import {{ name }}\n",
        "src/scripts/job.py": "import {{ name }}\n",
    }

    @pytest.mark.parametrize(
        "exclude",
        [
            "src/demopkg/templates src/scripts/job.py",
            "src/**/job.py",
            "src/../src/demopkg/templates src/demopkg/../scripts/job.py",
        ],
        ids=["folder-and-file", "pattern", "parent-folder"],
    )
    def test_named_files_are_left_out_visibly(self, subject: Callable[..., Subject], exclude: str) -> None:
        """Strict mode passes too, and the summary names both files."""
        repo = subject(self.TREE, tag="v1.2.3")

        result = repo.run("test_docstrings", args=("--rhiza-strict",), env={"RHIZA_DOCTEST_EXCLUDE": exclude})

        assert result.returncode == 0, result.stdout + result.stderr
        assert "RHIZA_DOCTEST_EXCLUDE: src/demopkg/templates/job.py, src/scripts/job.py" in result.stdout, result.stdout

    def test_a_broken_file_that_is_not_named_still_fails(self, subject: Callable[..., Subject]) -> None:
        """Only what is named is left out, and an entry that does nothing is reported."""
        repo = subject(self.TREE, tag="v1.2.3")

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_EXCLUDE": "src/demopkg/templates src/typo /etc"})

        assert result.returncode != 0, result.stdout + result.stderr
        assert "1 unimportable module(s): src/scripts/job.py" in result.stdout, result.stdout
        assert "names no Python file in the tested folders: src/typo, /etc" in result.stdout, result.stdout

    @pytest.mark.parametrize("folder", ["src", "./src", "lib/../src", "src/../src"])
    @pytest.mark.parametrize(
        "entry",
        [
            "src/pkg/job.py",
            "./src/pkg/job.py",
            "src//pkg/job.py",
            "src/../src/pkg/job.py",
            "lib/../src/pkg/job.py",
            "src/pkg/../pkg/job.py",
            "src/*/job.py",
            "src/**/job.py",
            "src/pkg",
            "src/pkg/",
        ],
    )
    def test_what_is_reported_as_left_out_is_never_tested(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str, entry: str
    ) -> None:
        """The report and the walk have to mean the same file, however either is spelled (#231)."""
        (tmp_path / "lib").mkdir()
        (tmp_path / "src" / "pkg").mkdir(parents=True)
        (tmp_path / "src" / "pkg" / "job.py").touch()
        monkeypatch.setenv("RHIZA_DOCTEST_EXCLUDE", entry)
        tested = tmp_path / folder

        excluded, unmatched = excluded_files(tmp_path, [tested])

        assert excluded == set(tested.rglob("*.py"))
        assert not unmatched

    def test_a_tested_folder_may_be_spelled_with_dots_too(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The files come back as the walk of that folder spells them (#231)."""
        (tmp_path / "src").mkdir()
        (tmp_path / "lib").mkdir()
        (tmp_path / "lib" / "job.py").touch()
        folder = tmp_path / "src" / ".." / "lib"
        monkeypatch.setenv("RHIZA_DOCTEST_EXCLUDE", "lib/job.py")

        assert excluded_files(tmp_path, [folder]) == (frozenset(folder.rglob("*.py")), [])

    def test_a_file_outside_the_tested_folders_is_not_left_out(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Going through a tested folder does not put a file inside it (#231)."""
        (tmp_path / "src").mkdir()
        (tmp_path / "conf.py").touch()
        monkeypatch.setenv("RHIZA_DOCTEST_EXCLUDE", "src/../conf.py")

        assert excluded_files(tmp_path, [tmp_path / "src"]) == (frozenset(), ["src/../conf.py"])

    def test_only_python_files_can_be_left_out(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Another file, or a folder named like one, was never going to be tested (#225)."""
        folder = tmp_path / "src"
        (folder / "odd.py").mkdir(parents=True)
        (folder / "notes.txt").touch()
        monkeypatch.setenv("RHIZA_DOCTEST_EXCLUDE", "src/odd.py src/notes.txt")

        assert excluded_files(tmp_path, [folder]) == (frozenset(), ["src/odd.py", "src/notes.txt"])

    def test_leaving_everything_out_is_unmeasured(self, subject: Callable[..., Subject]) -> None:
        """An exclusion cannot turn a run that tested nothing into a pass."""
        repo = subject(self.TREE, tag="v1.2.3")

        result = repo.run("test_docstrings", args=("--rhiza-strict",), env={"RHIZA_DOCTEST_EXCLUDE": "src"})

        assert result.returncode != 0, result.stdout + result.stderr
        assert "No doctests were found in any module" in result.stdout, result.stdout


class TestProjectsThatRaiseWarnings:
    """The check's own warnings are no failure, whatever the project does with warnings (#224)."""

    @pytest.mark.parametrize("filters", ["default", "error"])
    @pytest.mark.parametrize(
        ("body", "env", "said"),
        [
            ("import {{ x }}\n", {"RHIZA_DOCTEST_EXCLUDE": "src/demopkg/extra.py"}, "Left out of the doctests"),
            ("import {{ x }}\n", {"RHIZA_DOCTEST_EXCLUDE": "src/demopkg/extra.py no"}, "names no Python file"),
            ("import surely_absent_pkg\n", {}, "Could not import demopkg.extra"),
            ("X = 1\n", {"RHIZA_DOCTEST_FOLDERS": "src nope"}, "Doctest folder(s) not found: nope"),
        ],
        ids=["excluded", "unmatched", "optional-package", "missing-folder"],
    )
    def test_they_are_shown_and_never_raised(
        self, subject: Callable[..., Subject], filters: str, body: str, env: dict[str, str], said: str
    ) -> None:
        """The result is the same with and without ``filterwarnings = error``."""
        repo = subject(
            {
                "pytest.ini": f"[pytest]\nfilterwarnings = {filters}\n",
                "src/demopkg/__init__.py": PASSING_PACKAGE,
                "src/demopkg/extra.py": body,
            },
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings", env=env)

        assert result.returncode == 0, result.stdout + result.stderr
        assert said in result.stdout, result.stdout

    def test_a_warning_from_the_projects_own_code_still_follows_its_filters(
        self, subject: Callable[..., Subject]
    ) -> None:
        """The project asked for those to be errors, and they are not this package's to excuse."""
        repo = subject(
            {
                "pytest.ini": "[pytest]\nfilterwarnings = error\n",
                "src/demopkg/__init__.py": PASSING_PACKAGE,
                "src/demopkg/old.py": "import warnings\n\nwarnings.warn('gone soon', DeprecationWarning)\n",
            },
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings")

        assert result.returncode != 0, result.stdout + result.stderr
        assert "1 unimportable module(s): demopkg.old" in result.stdout, result.stdout


class TestFailureModes:
    """A wrong example or a broken internal import fails; a missing optional extra warns."""

    def test_a_wrong_example_fails_and_the_summary_names_the_module(self, subject: Callable[..., Subject]) -> None:
        """The count in the summary is what makes the failure actionable.

        Asserted against doctest's own report rather than the traceback: the summary is a
        multi-line assertion message, and how much of one a traceback shows depends on the
        pytest version — which would make this test measure the reporter.
        """
        repo = subject(
            {"src/demopkg/__init__.py": PASSING_PACKAGE, "src/demopkg/wrong.py": FAILING_MODULE},
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings")

        assert result.returncode != 0
        assert "in demopkg.wrong" in result.stdout, result.stdout
        assert "Doctest summary" in result.stdout, result.stdout

    def test_a_module_missing_a_third_party_dependency_warns_rather_than_failing(
        self, subject: Callable[..., Subject]
    ) -> None:
        """An optional extra the gate's environment lacks is not a defect in the code under test."""
        repo = subject(
            {
                "src/demopkg/__init__.py": PASSING_PACKAGE,
                "src/demopkg/absent.py": "import no_such_module_anywhere  # noqa: F401\n",
            },
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "Could not import demopkg.absent" in result.stdout, result.stdout

    def test_a_missing_sibling_module_fails_the_gate(self, subject: Callable[..., Subject]) -> None:
        """A ``ModuleNotFoundError`` naming the package's own submodule is the code's fault.

        Before, this warned and the gate stayed green while every example in the module
        went unrun. The module carries a passing example on purpose: nothing else could
        turn the run red.

        Asserted on the summary's first line, which names the module: the subject runs
        under ``--tb=line``, and on pytest 8 that shows nothing after it.
        """
        repo = subject(
            {
                "src/demopkg/__init__.py": PASSING_PACKAGE,
                "src/demopkg/greet.py": PASSING_MODULE + "\nimport demopkg.renamed_away  # noqa: F401\n",
            },
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings")

        assert result.returncode != 0, result.stdout + result.stderr
        assert "1 unimportable module(s): demopkg.greet" in result.stdout, result.stdout

    @pytest.mark.parametrize(
        ("importer", "label"),
        [("src/alpha/user.py", "alpha.user"), ("scripts/user.py", "scripts/user.py")],
        ids=["package", "script"],
    )
    def test_a_missing_module_of_another_local_package_fails_the_gate(
        self, subject: Callable[..., Subject], importer: str, label: str
    ) -> None:
        """``beta`` is in the tested folders, so ``beta.gone`` is no optional extra (#176).

        It used to warn, because only the importer's own top-level name was compared.
        """
        repo = subject(
            {
                "src/alpha/__init__.py": PASSING_PACKAGE,
                "src/beta/__init__.py": PASSING_PACKAGE,
                importer: PASSING_MODULE + "\nimport beta.gone  # noqa: F401\n",
            },
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "src scripts"})

        assert result.returncode != 0, result.stdout + result.stderr
        assert f"1 unimportable module(s): {label}" in result.stdout, result.stdout

    @pytest.mark.parametrize(
        ("name", "body"),
        [("boom", 'raise ValueError("needs config")\n'), ("stops", "import sys\n\nsys.exit(0)\n")],
        ids=["value-error", "system-exit"],
    )
    def test_a_module_that_raises_on_import_is_named_and_hides_nothing(
        self, subject: Callable[..., Subject], name: str, body: str
    ) -> None:
        """One bad module is recorded like a bad loose script, and the walk goes on (#166).

        It used to end the check with a raw traceback. ``wrong`` sorts after both names, so
        its failure being reported is what shows the walk continued.
        """
        repo = subject(
            {
                "src/demopkg/__init__.py": PASSING_PACKAGE,
                f"src/demopkg/{name}.py": body,
                "src/demopkg/wrong.py": FAILING_MODULE,
            },
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings")

        assert result.returncode != 0, result.stdout + result.stderr
        assert f"1 unimportable module(s): demopkg.{name}" in result.stdout, result.stdout
        assert "in demopkg.wrong" in result.stdout, result.stdout

    @pytest.mark.parametrize("folder", ["src/demopkg", "src"], ids=["package", "loose"])
    @pytest.mark.parametrize(
        ("body", "message"),
        [
            ("{run}", None),
            ('"""Entry.\n\n>>> 1 + 1\n3\n"""\n{run}', "__main__"),
            ("{run}def broken(:\n", "1 unimportable module(s): "),
        ],
        ids=["no-examples", "wrong-example", "does-not-parse"],
    )
    def test_a_program_is_only_imported_for_its_examples(
        self, subject: Callable[..., Subject], folder: str, body: str, message: str | None
    ) -> None:
        """An unguarded ``__main__.py`` used to run the project's program during the check (#210)."""
        run = "import pathlib\nimport sys\n\npathlib.Path(__file__).with_name('ran').touch()\n"
        repo = subject(
            {
                "src/demopkg/__init__.py": PASSING_PACKAGE,
                f"{folder}/__main__.py": body.format(run=run) + ("" if message else "sys.exit(0)\n"),
            },
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings")

        if message is None:
            assert result.returncode == 0, result.stdout + result.stderr
            assert not (repo.path / folder / "ran").exists()
        else:
            assert result.returncode != 0, result.stdout + result.stderr
            assert message in result.stdout, result.stdout

    def test_a_name_that_no_longer_exists_fails_the_gate(self, subject: Callable[..., Subject]) -> None:
        """A plain ``ImportError`` (``cannot import name``) is never treated as an optional extra."""
        repo = subject(
            {
                "src/demopkg/__init__.py": PASSING_PACKAGE,
                "src/demopkg/core.py": PASSING_MODULE,
                "src/demopkg/user.py": "from demopkg.core import vanished  # noqa: F401\n",
            },
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings")

        assert result.returncode != 0, result.stdout + result.stderr
        assert "1 unimportable module(s): demopkg.user" in result.stdout, result.stdout

    def test_a_loose_script_defining_a_dataclass_is_measured(self, subject: Callable[..., Subject]) -> None:
        """A dataclass in a loose script imports, so its examples run rather than being skipped (rhiza#1879)."""
        repo = subject({"utils/point.py": DATACLASS_SCRIPT}, tag="v1.2.3")

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "utils"})

        assert result.returncode == 0, result.stdout + result.stderr
        assert "Could not import" not in result.stdout, result.stdout

    def test_a_wrong_example_in_a_loose_dataclass_script_fails(self, subject: Callable[..., Subject]) -> None:
        """Proof the example is *run*: getting it wrong fails the gate instead of passing it unmeasured."""
        wrong = DATACLASS_SCRIPT.replace(">>> Point(1, 2).x\n    1", ">>> Point(1, 2).x\n    2")
        assert wrong != DATACLASS_SCRIPT
        repo = subject({"utils/point.py": wrong}, tag="v1.2.3")

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "utils"})

        assert result.returncode != 0, result.stdout + result.stderr
        assert "in point" in result.stdout, result.stdout

    def test_a_loose_script_named_like_a_loaded_module_does_not_shadow_it(
        self, subject: Callable[..., Subject]
    ) -> None:
        """A script called ``json.py`` is measured without replacing the real ``json`` for its siblings."""
        sibling = '''
"""Uses the standard library's json.

Examples:
    >>> dumped()
    '[1]'
"""

import json


def dumped():
    """Dump a list."""
    return json.dumps([1])
'''
        repo = subject({"utils/json.py": PASSING_MODULE, "utils/use_json.py": sibling}, tag="v1.2.3")

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "utils"})

        assert result.returncode == 0, result.stdout + result.stderr
        assert "Could not import" not in result.stdout, result.stdout

    def test_a_loose_script_that_raises_on_import_fails_the_gate(self, subject: Callable[..., Subject]) -> None:
        """A script's own error at import leaves its examples unrun, so the gate goes red (#129).

        Until #129 this warned and passed, which is the shape of the bug that issue was
        filed for: a green run that had measured nothing in the module. The script carries
        a passing example so nothing but the import failure could turn the run red.
        """
        broken = PASSING_MODULE + "\nundefined_name  # noqa: B018, F821\n"
        repo = subject({"utils/greet.py": PASSING_MODULE, "utils/boom.py": broken}, tag="v1.2.3")

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "utils"})

        assert result.returncode != 0, result.stdout + result.stderr
        assert "1 unimportable module(s): utils/boom.py" in result.stdout, result.stdout

    def test_a_loose_script_that_exits_on_import_fails_the_gate(self, subject: Callable[..., Subject]) -> None:
        """An unguarded ``main()`` that exits at import is the script's fault too, not a pass."""
        repo = subject(
            {"utils/greet.py": PASSING_MODULE, "utils/boom.py": 'raise SystemExit("scripts run on import")\n'},
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "utils"})

        assert result.returncode != 0, result.stdout + result.stderr
        assert "1 unimportable module(s): utils/boom.py" in result.stdout, result.stdout

    def test_a_loose_script_missing_a_third_party_dependency_warns_rather_than_failing(
        self, subject: Callable[..., Subject]
    ) -> None:
        """The optional-extra allowance packages get applies to loose scripts as well."""
        repo = subject(
            {"utils/greet.py": PASSING_MODULE, "utils/absent.py": "import no_such_module_anywhere  # noqa: F401\n"},
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings", env={"RHIZA_DOCTEST_FOLDERS": "utils"})

        assert result.returncode == 0, result.stdout + result.stderr
        assert "Could not import" in result.stdout, result.stdout

    def test_a_package_shadowed_by_an_installed_distribution_is_still_measured(
        self, subject: Callable[..., Subject]
    ) -> None:
        """The folder under test wins over a same-named package already imported.

        ``pluggy`` is the sharpest case available: pytest cannot start without importing
        it, so it is guaranteed to be in ``sys.modules`` before the walk starts, and it is
        guaranteed installed because pytest depends on it. Without the fix
        ``import_module("pluggy")`` returns the *installed* pluggy and the subject's own
        package is never opened — the gate reports a pass having measured somebody else's
        code, which is the failure mode that hid this for three releases of pytest-rhiza's
        own ``_bumpversion`` module.

        This was ``dotenv`` until #53 dropped python-dotenv as a dependency. The victim has
        to be something the *running interpreter* has already imported, so once the check
        stopped importing dotenv this test would have passed without exercising eviction at
        all — green, and measuring nothing, which is the bug it exists to catch.
        """
        repo = subject({"src/pluggy/__init__.py": FAILING_MODULE}, tag="v1.2.3")

        result = repo.run("test_docstrings")

        assert result.returncode != 0, result.stdout + result.stderr
        assert "Doctest summary" in result.stdout, result.stdout

    def test_a_package_already_imported_from_the_folder_is_left_alone(self, subject: Callable[..., Subject]) -> None:
        """Eviction must not fire when the cached package is *already* the right one.

        ``alpha`` imports ``beta``, so by the time the walk reaches ``beta`` it is in
        ``sys.modules`` — resolved from the folder under test, which is the case eviction
        must leave alone. Dropping and re-importing it there would be pointless work at
        best, and at worst would re-run import-time code that ``alpha`` is holding a
        reference to. Package discovery is sorted, which is what makes ``alpha`` reliably
        come first.
        """
        repo = subject(
            {
                "src/alpha/__init__.py": IMPORTS_A_SIBLING,
                "src/beta/__init__.py": PASSING_MODULE,
            },
            tag="v1.2.3",
        )

        result = repo.run("test_docstrings")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout

    def test_a_source_folder_with_no_examples_at_all_skips(self, subject: Callable[..., Subject]) -> None:
        """Docstrings without examples are not a failure — there is simply nothing to run."""
        repo = subject({"src/demopkg/__init__.py": '"""A package with prose and no examples."""\n'}, tag="v1.2.3")

        result = repo.run("test_docstrings")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "No doctests were found in any module" in result.stdout, result.stdout
