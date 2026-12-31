"""Rules and lists about this repository, so that a quality once reached does not slip.

When one fails because of a deliberate change, change its list in the same pull request.
"""

from __future__ import annotations

import ast
import re
import subprocess  # nosec B404
import sys
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

import pytest_rhiza
from pytest_rhiza._process import GIT
from pytest_rhiza._settings import KNOWN
from scripts.gates import GATES

# Rules about the source that hold today and that nothing else would notice being broken.
#
# Each was measured by hand in a quality run and could have slipped the day after. A rule here
# is a function over parsed source, so that a planted violation can show it is able to fail:
# one that found nothing because it looked in the wrong place would read as a pass.

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "pytest_rhiza"

SOURCES = {path.relative_to(PACKAGE).with_suffix("").as_posix(): path for path in PACKAGE.rglob("*.py")}
"""Every module of the package by its path in it, such as ``checks/test_readme``."""

RUNTIME_DEPENDENCIES = {"pytest", "pytest-timeout", "packaging"}
"""All that may reach every consumer's test environment. Adding one is a decision, made here."""


def _parse(path: Path) -> ast.Module:
    """Return the parsed file."""
    return ast.parse(path.read_text(encoding="utf-8"), str(path))


def _unbounded(tree: ast.AST) -> list[int]:
    """Return the line of each ``subprocess.run``, which has no time limit of its own (#44)."""
    return [call.lineno for _, call in _calls(tree) if ast.unparse(call.func) == "subprocess.run"]


def _imports(tree: ast.AST) -> list[tuple[int, str]]:
    """Return the line and the text of each import of this package."""
    nodes = [node for node in ast.walk(tree) if isinstance(node, ast.Import | ast.ImportFrom)]
    return [(node.lineno, ast.unparse(node)) for node in nodes if "pytest_rhiza" in ast.unparse(node)]


def _local_imports(tree: ast.AST) -> list[int]:
    """Return the line of each import of this package made inside a function."""
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
    return [line for function in functions for line, _ in _imports(function)]


def _imported_checks(tree: ast.AST) -> list[int]:
    """Return the line of each import of a check. ``import-layers`` does not see one check use another."""
    return [line for line, text in _imports(tree) if re.search(r"pytest_rhiza(\.| import )checks", text)]


def _silent_asserts(tree: ast.AST) -> list[int]:
    """Return the line of each assert without a message."""
    return [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Assert) and node.msg is None]


def _calls(tree: ast.AST) -> Iterator[tuple[str, ast.Call]]:
    """Yield each call with the last part of the name it calls."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            function = node.func
            yield function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", ""), node


def _unnamed_encodings(tree: ast.AST) -> list[int]:
    """Return the line of each text read, write or child process that names no encoding.

    Without one Python uses the locale's, which on Windows before 3.15 cannot read every
    README. Bytes need none: a mode with ``b``, or a child process not asked for text.
    """
    lines = []
    for name, call in _calls(tree):
        keywords = {keyword.arg for keyword in call.keywords}
        values = [*call.args, *(keyword.value for keyword in call.keywords if keyword.arg == "mode")]
        binary = any(
            isinstance(value, ast.Constant) and re.fullmatch(r"[rwax+]*b[rwax+]*", str(value.value)) for value in values
        )
        is_text = name in ("read_text", "write_text") or (name == "open" and not binary)
        if (is_text or keywords & {"text", "universal_newlines"}) and "encoding" not in keywords:
            lines.append(call.lineno)
    return lines


def _raisable_warnings(tree: ast.AST) -> list[int]:
    """Return the line of each ``warnings.warn``, which ``filterwarnings = error`` raises (#224)."""
    return [call.lineno for name, call in _calls(tree) if name in ("warn", "warn_explicit")]


@pytest.mark.parametrize(
    ("rule", "exempt", "advice"),
    [
        (_local_imports, "^$", "import at the top of the module; inside a function it hides a cycle"),
        (_imported_checks, "^$", "nothing may use a check, or the published modules depend on each other"),
        (_unbounded, "^(?!.*/checks/)", "use pytest_rhiza._process.run in a check, which has a time limit (#44)"),
        (_silent_asserts, "^$", "say what is wrong and how to fix it: the message is all a consumer sees"),
        (_unnamed_encodings, "^$", 'pass encoding="utf-8"'),
        (_raisable_warnings, "/_notices.py", "use pytest_rhiza._notices.notice, which cannot fail the check (#224)"),
    ],
)
def test_the_source_keeps_the_rule(rule: Callable[[ast.AST], list[int]], exempt: str, advice: str) -> None:
    """Over the package and the gate runner alike."""
    paths = [*SOURCES.values(), *(ROOT / "scripts").glob("*.py")]
    found = [f"{path.relative_to(ROOT).as_posix()}:{line}" for path in paths for line in rule(_parse(path))]

    assert not [place for place in found if not re.search(exempt, place)], advice


def test_the_runtime_dependencies_are_the_three_allowed() -> None:
    """Whatever is added here is installed in every rhiza-managed repository."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    names = {re.split(r"[^A-Za-z0-9._-]", requirement)[0] for requirement in project["dependencies"]}

    assert names == RUNTIME_DEPENDENCIES
    assert not project.get("optional-dependencies"), "an extra is a dependency consumers can pull in too"


def test_each_rule_finds_a_planted_violation() -> None:
    """The rules pass on the real source because it is clean, not because they are blind."""
    cases: list[tuple[Callable[[ast.AST], list[int]], str]] = [
        (_local_imports, "def f():\n    from pytest_rhiza._skips import unmeasured\n"),
        (_local_imports, "def f():\n    import pytest_rhiza._skips\n"),
        (_imported_checks, "from pytest_rhiza.checks import test_readme\n"),
        (_imported_checks, "from pytest_rhiza import checks\n"),
        (_unbounded, "subprocess.run(argv)\n"),
        (_silent_asserts, "assert value\n"),
        (_unnamed_encodings, "path.read_text()\n"),
        (_unnamed_encodings, "path.write_text(body)\n"),
        (_unnamed_encodings, "open(path)\n"),
        (_unnamed_encodings, "path.open('w')\n"),
        (_unnamed_encodings, "subprocess.run(argv, text=True)\n"),
        (_raisable_warnings, "warnings.warn('x')\n"),
        (_raisable_warnings, "from warnings import warn\nwarn('x')\n"),
    ]

    # Bytes need no encoding, and a named one is enough.
    fine = "path.open('rb')\nopen(p, mode='wb')\nsubprocess.run(argv)\npath.read_text(encoding='utf-8')\n"

    assert [source for rule, source in cases if not rule(ast.parse(source))] == []
    assert not _unnamed_encodings(ast.parse(fine))


SKIPS = {
    "_bumpversion.py": (4, 0),
    "_release_state.py": (0, 3),
    "_skips.py": (1, 0),
    "checks/test_cargo_toml.py": (5, 0),
    "checks/test_code_size.py": (1, 0),
    "checks/test_docs.py": (4, 0),
    "checks/test_docstrings.py": (0, 3),
    "checks/test_go_module.py": (1, 0),
    "checks/test_imports.py": (2, 0),
    "checks/test_public_api.py": (1, 2),
    "checks/test_pyproject.py": (9, 0),
    "checks/test_readme.py": (0, 1),
    "checks/test_release_tags.py": (0, 3),
    "checks/test_test_suite.py": (0, 1),
    "checks/test_workflows.py": (2, 0),
    "plugin.py": (0, 2),
}
"""How often each module calls ``pytest.skip``, and how often ``unmeasured`` (#138).

The first is for what does not apply. The second is for what is missing, and strict mode fails it
(#133). The first is easier to write, so a wrong one would go unnoticed, as in #34: before changing
a number here, decide which kind the new skip is.
"""


def test_every_skip_is_of_a_kind_somebody_chose() -> None:
    """A new one, or one that changes its kind, changes a number."""
    called = {name: [ast.unparse(call.func) for _, call in _calls(_parse(path))] for name, path in SOURCES.items()}
    found = {f"{name}.py": (calls.count("pytest.skip"), calls.count("unmeasured")) for name, calls in called.items()}

    assert {name: counts for name, counts in found.items() if any(counts)} == SKIPS
    # Another way to skip would not be counted.
    texts = [ast.unparse(_parse(path)) for path in SOURCES.values()]
    assert not [text for text in texts if re.search(r"pytest\.importorskip\(|@pytest\.mark\.skip", text)]


# What this package ships, and what its README tells people to copy.
#
# The version is written in three places, and a release has to change them all.
#
# ``__version__`` was three releases behind once (#12), and the v0.5.0 tag has a ``uv.lock`` that says
# 0.4.1. So the places are compared, and so is the config that keeps them equal: without its entry,
# the difference would only show after the next release.


def _committed(path: str) -> str:
    """Return a file as it is committed: ``uv run`` repairs the lockfile on disk before a test can read it."""
    shown = subprocess.run([GIT, "show", f"HEAD:{path}"], cwd=ROOT, capture_output=True, encoding="utf-8", check=False)
    if shown.returncode != 0:
        pytest.skip("no committed tree to read — git could not answer")
    return shown.stdout


def test_the_committed_uv_lock_matches_the_committed_pyproject() -> None:
    """Both as committed, so that an edit in progress is no difference."""
    packages = tomllib.loads(_committed("uv.lock"))["package"]
    locked = [package["version"] for package in packages if package["name"] == "pytest-rhiza"]

    assert locked == [tomllib.loads(_committed("pyproject.toml"))["project"]["version"]]


def test_a_release_rewrites_the_other_places() -> None:
    """And only there: a bare number would change any other package in the lockfile that has the same one."""
    manifest = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    files = manifest["tool"]["bumpversion"]["files"]

    assert pytest_rhiza.__version__ == manifest["project"]["version"]
    for filename, anchor in (("src/pytest_rhiza/__init__.py", "__version__"), ("uv.lock", "pytest-rhiza")):
        searches = [entry["search"] for entry in files if entry["filename"] == filename]
        assert searches, filename
        assert all(anchor in search for search in searches), filename


def test_what_the_wheel_ships() -> None:
    """The type marker (#73). All of it is in a cache key, or the ``wheel`` gate tests an old one (#147, #148)."""
    tool = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]
    packages = tool["hatch"]["build"]["targets"]["wheel"]["packages"]
    files = {path for package in packages for path in (ROOT / package).rglob("*") if path.is_file()}
    shipped = {path for path in files if "__pycache__" not in path.parts}
    covered = {path for key in tool["uv"]["cache-keys"] for path in ROOT.glob(key["file"])}

    assert "py.typed" in {path.name for path in shipped}
    assert not {*shipped, ROOT / "pyproject.toml"} - covered


def test_the_readme_example_can_be_copied() -> None:
    """It is valid TOML (#59), and names no version, which nothing would keep up to date (#17)."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    fences = re.findall(r"```toml[^\n]*\n(.*?)```", readme, re.DOTALL)
    tables = [tomllib.loads(fence).get("tool", {}).get("rhiza-task") for fence in fences]
    [table] = [table for table in tables if table]

    assert isinstance(table["layers"], list)
    assert re.fullmatch(r"pytest-rhiza @ git\+https://\S+@<version>", table["pytest-rhiza"])


# What consumers can name, written down, so that changing any of it is a visible decision.
#
# A repository names check modules in its gate, may deselect a single check by its test's
# name, asks for the fixtures, and sets the options and variables. Renaming or removing one
# breaks that repository, not this one, so nothing here would fail without these lists. To
# change the interface on purpose, change the list in the same pull request.

LIMITS = {"max-class-methods", "max-function-lines", "max-module-statements"}
SETTINGS = {"import-layers", "public-api", "tests-may-skip", "tests-without-assertion"} | LIMITS
OPTIONS = {"--rhiza-root", "--rhiza-strict"}
CHECKS = (ROOT / "tests" / "checks.txt").read_text(encoding="utf-8").splitlines()


def _pytest(*args: str) -> str:
    """Return what a run of pytest prints."""
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout


def _source_constants() -> set[str]:
    """Return every string in the package that is a variable's name and nothing else."""
    trees = [ast.parse(path.read_text(encoding="utf-8")) for path in PACKAGE.rglob("*.py")]
    strings = {node.value for tree in trees for node in ast.walk(tree) if isinstance(node, ast.Constant)}
    return {value for value in strings if isinstance(value, str) and re.fullmatch(r"RHIZA_[A-Z_]+", value)}


def _documented_settings() -> set[str]:
    """Return the options and variables in the first column of the README's settings table."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("\n## Settings\n", 1)[1].split("\n## ", 1)[0]
    cells = [line.split("|")[1] for line in section.splitlines() if line.startswith("|")]
    return {name for cell in cells for name in re.findall(r"--rhiza-[a-z-]+|RHIZA_[A-Z_]+", cell)}


def test_every_check_keeps_its_name() -> None:
    """As pytest collects them. ``checks.txt`` has the module and the test in each line."""
    modules = [f"pytest_rhiza.checks.{path.stem}" for path in (PACKAGE / "checks").glob("test_*.py")]
    lines = _pytest("--collect-only", "-q", "--pyargs", *modules).splitlines()
    collected = {re.sub(r"\.py|\[.*", "", line.rpartition("/")[2]) for line in lines if "::" in line}

    assert sorted(collected) == CHECKS


def test_the_fixtures_and_options_keep_their_names() -> None:
    """The fixtures from the plugin itself, since pytest's own listing mixes in every other plugin's."""
    functions = [node for node in _parse(PACKAGE / "plugin.py").body if isinstance(node, ast.FunctionDef)]
    fixtures = {node.name for node in functions if any("fixture" in ast.unparse(mark) for mark in node.decorator_list)}

    assert fixtures == {"root", "logger", "latest_tag"}
    assert set(re.findall(r"^\s+(--rhiza-[a-z-]+)", _pytest("--help"), re.MULTILINE)) == OPTIONS


def test_every_setting_is_documented_and_every_documented_one_exists() -> None:
    """One missing from the table is never found, and one only in the table does nothing (#142)."""
    assert _documented_settings() == _source_constants() | OPTIONS


def test_the_table_keeps_its_settings_and_documents_them() -> None:
    """``[tool.pytest-rhiza]``: a renamed setting fails every project that uses it."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("\n### In `pyproject.toml`\n", 1)[1].split("\n## ", 1)[0]

    assert set(KNOWN) == SETTINGS
    assert set(re.findall(r"^\| `([a-z-]+)`", section, re.MULTILINE)) == SETTINGS


def test_the_readme_lists_every_check() -> None:
    """One missing from the table is never found."""
    section = (ROOT / "README.md").read_text(encoding="utf-8").split("\n## The checks\n", 1)[1].split("\n## ", 1)[0]

    assert set(re.findall(r"^\| `(test_\w+)`", section, re.MULTILINE)) == {name.partition("::")[0] for name in CHECKS}


# The workflows keep what makes a green run mean something.
#
# ``actionlint`` proves they are valid. It has no opinion on an action that follows a moving
# branch, a job missing from ``ci-gate``, or a system dropped from the matrix, and each of
# those would leave every check green. Read by hand, because a
# YAML parser would be one more dependency.
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))

SYSTEMS = {"ubuntu-latest", "macos-latest", "windows-latest"}

UNBOUNDED = {"rhiza_release.yml"}
"""Workflows allowed to have no time limit. A release must not be stopped halfway through
publishing, which is also why that file never cancels a running one."""


def _uses(text: str) -> list[str]:
    """Return what follows each ``uses:`` key, comment included."""
    return re.findall(r"^\s*(?:-\s+)?uses:\s*(.+?)\s*$", text, re.MULTILINE)


def _pinned(use: str) -> bool:
    """Return whether an action is fixed to a commit, with its version noted for the reader."""
    return bool(re.fullmatch(r"[^@\s]+@[0-9a-f]{40}\s+#\s*v?\d\S*", use))


def _jobs(text: str) -> dict[str, str]:
    """Return the text of each job, by its key."""
    body = re.split(r"^jobs:[ \t]*$", text, maxsplit=1, flags=re.MULTILINE)[1]
    parts = re.split(r"^  ([A-Za-z0-9_-]+):[ \t]*$", body, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def _needs(job: str) -> set[str]:
    """Return the jobs listed one per line under ``needs:``."""
    listed = re.search(r"^    needs:\n((?:      - .+\n)+)", job, re.MULTILINE)
    return set(re.findall(r"- (\S+)", listed.group(1))) if listed else set()


def _matrix(job: str, key: str) -> set[str]:
    """Return the values of one matrix entry written as an inline list."""
    listed = re.search(rf"^\s+{key}: \[(.+)\]\s*$", job, re.MULTILINE)
    return {value.strip(" \"'") for value in listed.group(1).split(",")} if listed else set()


def _ci() -> dict[str, str]:
    """Return the jobs of ``ci.yml``."""
    return _jobs((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))


def test_every_action_is_pinned_to_a_commit() -> None:
    """A tag or branch can be moved to other code after it was reviewed."""
    uses = {path.name: _uses(path.read_text(encoding="utf-8")) for path in WORKFLOWS}

    assert uses
    assert all(uses.values()), "no action found in a workflow, so nothing was checked there"
    assert [(name, use) for name, found in uses.items() for use in found if not _pinned(use)] == []
    # A tag, a branch, a commit nobody can put a version to, and a shortened one are not.
    refs = ["v7", "main # v7.0.1", "a" * 40, f"{'a' * 39} # v7.0.1"]
    assert not any(_pinned(f"actions/checkout@{ref}") for ref in refs)


def test_every_job_has_a_time_limit() -> None:
    """GitHub's own is six hours."""
    jobs = {path.name: _jobs(path.read_text(encoding="utf-8")) for path in WORKFLOWS}
    limit = re.compile(r"^    timeout-minutes: \d+", re.MULTILINE)

    assert all(jobs.values())
    assert {name for name, found in jobs.items() if not all(map(limit.search, found.values()))} == UNBOUNDED


def test_the_gate_waits_for_every_job() -> None:
    """Branch protection requires ``ci-gate`` alone, so a job it leaves out may fail unnoticed."""
    jobs = _ci()

    assert _needs(jobs["ci-gate"]) == set(jobs) - {"ci-gate"}


def test_every_gate_is_the_job_of_its_name() -> None:
    """A gate without a job would only ever run by hand."""
    ran = {name: re.findall(r"scripts/gates\.py (.+)$", job, re.MULTILINE) for name, job in _ci().items()}

    assert ran == {**{name: [name] for name in GATES}, "ci-gate": []}


def test_the_suite_runs_on_every_supported_system_and_python() -> None:
    """The classifiers promise the versions; the README promises the systems."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    versions = {name.split(" :: ")[-1] for name in project["classifiers"] if re.search(r"Python :: 3\.\d+$", name)}
    jobs = _ci()

    assert _matrix(jobs["test"], "os") == SYSTEMS
    assert _matrix(jobs["test"], "python-version") == versions
    assert _matrix(jobs["wheel"], "os") == SYSTEMS
