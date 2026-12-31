"""Rules and lists about this repository, so that a quality once reached does not slip.

When one fails because of a deliberate change, change its list in the same pull request.
"""

from __future__ import annotations

import ast
import re
import subprocess  # nosec B404
import sys
import tomllib
from collections import Counter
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


def _own_imports(tree: ast.AST) -> Iterator[str]:
    """Yield each module of this package that ``tree`` imports, by the keys of :data:`SOURCES`.

    A relative import is yielded with its dots, which matches no module and so breaks
    :func:`test_every_import_is_understood`: the rules below read only absolute ones.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:
            yield "." * node.level + (node.module or "")
            continue
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            names = [f"{module}.{alias.name}" for alias in node.names]
            submodules = [name for name in names if name.removeprefix("pytest_rhiza.").replace(".", "/") in SOURCES]
            found = submodules or [module]
        elif isinstance(node, ast.Import):
            found = [alias.name for alias in node.names]
        else:
            continue
        for name in found:
            if name.split(".")[0] == "pytest_rhiza":
                yield name.removeprefix("pytest_rhiza").removeprefix(".").replace(".", "/") or "__init__"


def _forbidden(importer: str, imported: str) -> bool:
    """Return whether this import points the wrong way.

    Checks and the plugin are the two ends consumers see. Both use the private helpers;
    nothing uses a check, and only pytest loads the plugin.
    """
    return imported.startswith("checks") or imported == "plugin" or (imported == "__init__" and importer != "plugin")


def _local_imports(tree: ast.AST) -> list[int]:
    """Return the line of each import of this package made inside a function."""
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
    return [function.lineno for function in functions if any(_own_imports(function))]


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


def _violations(rule: Callable[[ast.AST], list[int]], *paths: Path) -> list[str]:
    """Return ``file:line`` for everything the rule finds in the files."""
    return [f"{path.relative_to(ROOT).as_posix()}:{line}" for path in paths for line in rule(_parse(path))]


def _graph() -> dict[str, set[str]]:
    """Return which modules of the package each one imports."""
    return {name: set(_own_imports(_parse(path))) for name, path in SOURCES.items()}


def test_every_import_is_understood() -> None:
    """The rules below are only worth something if they see real modules."""
    imported = set().union(*_graph().values())

    assert imported <= set(SOURCES), f"not a module of the package: {sorted(imported - set(SOURCES))}"
    assert {"_process", "_skips"} <= imported


def test_imports_point_from_the_checks_to_the_helpers() -> None:
    """A helper importing a check, or one check another, would tie the published modules together."""
    wrong = [
        f"{name} imports {other}" for name, others in _graph().items() for other in others if _forbidden(name, other)
    ]

    assert not wrong, wrong


@pytest.mark.parametrize(
    ("rule", "advice"),
    [
        (_local_imports, "import at the top of the module; inside a function it hides a cycle"),
        (_silent_asserts, "say what is wrong and how to fix it: the message is all a consumer sees"),
        (_unnamed_encodings, 'pass encoding="utf-8"'),
    ],
)
def test_the_source_keeps_the_rule(rule: Callable[[ast.AST], list[int]], advice: str) -> None:
    """Over the package and the gate runner alike."""
    found = _violations(rule, *SOURCES.values(), *(ROOT / "scripts").glob("*.py"))

    assert not found, f"{advice}: {found}"


def test_checks_warn_only_through_notice() -> None:
    """``_notices`` holds the one call that knows how not to fail the check (#224)."""
    found = _violations(_raisable_warnings, *(path for name, path in SOURCES.items() if name != "_notices"))

    assert not found, f"use pytest_rhiza._notices.notice: {found}"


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


def test_the_direction_rule_itself() -> None:
    """Both ends, both ways."""
    readme = "checks/test_readme"
    wrong = [("_fences", readme), (readme, "checks/test_docs"), ("_skips", "plugin"), ("_skips", "__init__")]

    assert all(_forbidden(*pair) for pair in wrong)
    assert not any(_forbidden(*pair) for pair in [(readme, "_fences"), ("plugin", "_process")])


def test_every_spelling_of_an_import_is_read() -> None:
    """Naming the package and then the module is an import of the module."""
    source = "import pytest_rhiza._skips\nfrom pytest_rhiza import _toml\nfrom pytest_rhiza.checks import test_readme\n"

    assert set(_own_imports(ast.parse(source))) == {"_skips", "_toml", "checks/test_readme"}
    assert list(_own_imports(ast.parse("from . import _toml\n"))) == ["."]


NOT_APPLICABLE = "pytest.skip"
UNMEASURED = "unmeasured"

CLASSIFIED: dict[str, list[tuple[str, str, str]]] = {
    "_bumpversion.py": [
        ("SyncedBumpversionConfig.bumpversion", NOT_APPLICABLE, "TestBumpversionConfig reports the missing config"),
        (
            "SyncedBumpversionConfig.test_no_other_config_shadows_the_synced_one",
            NOT_APPLICABLE,
            "test_a_discoverable_config_exists reports it",
        ),
        (
            "SyncedBumpversionConfig.test_the_search_is_anchored_to_the_version_declaration",
            NOT_APPLICABLE,
            "test_the_config_targets_the_version_file reports it",
        ),
        ("require_rhiza_release_flow", NOT_APPLICABLE, "rhiza release workflow not declared: nothing to judge"),
    ],
    "_release_state.py": [
        ("_stalled_release", UNMEASURED, "no default branch to search, so a stall cannot be judged"),
        ("_stalled_release", UNMEASURED, "an unreadable date dates nothing"),
        (
            "merged_bump_date",
            UNMEASURED,
            "the commit that introduced the version was not fetched, so a stall cannot be judged",
        ),
    ],
    "_skips.py": [
        ("unmeasured", NOT_APPLICABLE, "how an unmeasured skip is raised"),
    ],
    "checks/test_cargo_toml.py": [
        ("cargo_toml", NOT_APPLICABLE, "not a Rust repo"),
        ("package", NOT_APPLICABLE, "a virtual workspace has no [package]"),
        ("declared_version", NOT_APPLICABLE, "the workspace shares no version"),
        ("declared_version", NOT_APPLICABLE, "version inherited from another manifest"),
        (
            "TestPackageFields.test_description_is_non_empty_string",
            NOT_APPLICABLE,
            "description inherited from the workspace",
        ),
    ],
    "checks/test_code_size.py": [
        ("source", NOT_APPLICABLE, "not a Python project"),
    ],
    "checks/test_docs.py": [
        ("test_every_page_is_in_the_menu", NOT_APPLICABLE, "no mkdocs site"),
        ("test_every_page_is_in_the_menu", NOT_APPLICABLE, "mkdocs makes the menu itself"),
        ("test_every_page_is_in_the_menu", NOT_APPLICABLE, "no pages of the project's own"),
        ("test_every_link_to_a_heading_finds_it", NOT_APPLICABLE, "no such links"),
    ],
    "checks/test_docstrings.py": [
        (
            "_report_unmeasured",
            UNMEASURED,
            "a configured folder or a third-party import is missing: those examples were not run",
        ),
        ("test_doctests", UNMEASURED, "no doctest folder: nothing was run"),
        ("test_doctests", UNMEASURED, "no doctests found: nothing was run"),
    ],
    "checks/test_go_module.py": [
        ("go_mod", NOT_APPLICABLE, "not a Go repo"),
    ],
    "checks/test_imports.py": [
        ("trees", NOT_APPLICABLE, "not a Python project"),
        ("test_imports_point_to_lower_layers", NOT_APPLICABLE, "layers are optional: the project lists none"),
    ],
    "checks/test_public_api.py": [
        ("_current", NOT_APPLICABLE, "not a Python project"),
        ("_current", UNMEASURED, "a module could not be imported, so its names are unknown"),
        ("test_the_public_api_is_as_recorded", UNMEASURED, "nothing to compare with"),
    ],
    "checks/test_pyproject.py": [
        ("pyproject", NOT_APPLICABLE, "not a Python repo"),
        ("static_version", NOT_APPLICABLE, "dynamic version: nothing written to compare"),
        ("static_version", NOT_APPLICABLE, "dynamic version: nothing written to compare"),
        ("_skip_when_supplied", NOT_APPLICABLE, "dynamic field: no written value to judge"),
        ("TestProjectUrls.urls", NOT_APPLICABLE, "optional table not declared"),
        ("TestProjectClassifiers.classifiers", NOT_APPLICABLE, "optional field not declared"),
        ("TestDependencyGroups.dependency_groups", NOT_APPLICABLE, "test_test_group_present reports it"),
        (
            "TestBumpversionConfigIsDiscoverable.test_config_does_not_duplicate_the_version",
            NOT_APPLICABLE,
            "test_a_discoverable_config_exists reports it",
        ),
        (
            "TestBumpversionConfigIsDiscoverable.test_the_release_flow_owns_the_commit_and_the_tag",
            NOT_APPLICABLE,
            "test_a_discoverable_config_exists reports it",
        ),
    ],
    "checks/test_readme.py": [
        ("TestReadmeBashFragments.test_bash_blocks_basic_syntax", UNMEASURED, "no working bash -n: fences unchecked"),
    ],
    "checks/test_release_tags.py": [
        ("test_latest_tag_is_reachable_from_a_branch", UNMEASURED, "shallow clone: graph incomplete"),
        ("test_latest_tag_is_reachable_from_a_branch", UNMEASURED, "tagged commit not fetched"),
        ("test_latest_tag_is_reachable_from_a_branch", UNMEASURED, "no branch fetched"),
    ],
    "checks/test_test_suite.py": [
        ("suite", UNMEASURED, "no tests found: nothing was judged"),
    ],
    "checks/test_workflows.py": [
        ("workflows", NOT_APPLICABLE, "the repository has no workflows"),
        ("workflows", NOT_APPLICABLE, "the template owns every one of them"),
    ],
    "plugin.py": [
        ("latest_tag", UNMEASURED, "no tags: nothing to compare against"),
        ("latest_tag", UNMEASURED, "git failed: whether there are tags is unknown"),
    ],
}
"""For each module, where it skips, how, and why that kind is right (#138).

``pytest.skip`` is for what does not apply. ``unmeasured()`` is for what is missing, and strict mode
fails it (#133). The first is easier to write, so a wrong one would go unnoticed, as in #34.
"""


def _called(node: ast.AST, scope: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    """Return the scope and the name of everything called below a node."""
    if isinstance(node, ast.FunctionDef | ast.ClassDef):
        scope = (*scope, node.name)
    found = [(".".join(scope), ast.unparse(node.func))] if isinstance(node, ast.Call) else []
    return found + [call for child in ast.iter_child_nodes(node) for call in _called(child, scope)]


def test_every_skip_is_classified_and_every_entry_still_exists() -> None:
    """Compared as multisets, since a function may skip twice for different reasons."""
    found = Counter(
        (path.relative_to(PACKAGE).as_posix(), scope, name)
        for path in PACKAGE.rglob("*.py")
        for scope, name in _called(ast.parse(path.read_text(encoding="utf-8")))
        if name in (NOT_APPLICABLE, UNMEASURED)
    )
    listed = Counter((module, scope, kind) for module, skips in CLASSIFIED.items() for scope, kind, _ in skips)

    assert not found - listed, "Decide which kind each of these is, and add it to CLASSIFIED."
    assert not listed - found, "These entries match no skip in the package any more."


def test_no_other_way_to_skip_is_used() -> None:
    """One that is not found is one that is not classified."""
    texts = [ast.unparse(ast.parse(path.read_text(encoding="utf-8"))) for path in PACKAGE.rglob("*.py")]

    assert not [text for text in texts for word in ("pytest.importorskip(", "@pytest.mark.skip") if word in text]


# What this package ships, and what its README tells people to copy.
#
# The version is written in three places, and a release has to change them all.
#
# ``__version__`` was three releases behind once (#12), and the v0.5.0 tag has a ``uv.lock`` that says
# 0.4.1. So the places are compared, and so is the config that keeps them equal: without its entry,
# the difference would only show after the next release.

ROOT = Path(__file__).resolve().parents[1]


def _committed(path: str) -> str:
    """Return a file as it is committed: ``uv run`` repairs the lockfile on disk before a test can read it."""
    shown = subprocess.run([GIT, "show", f"HEAD:{path}"], cwd=ROOT, capture_output=True, encoding="utf-8", check=False)
    if shown.returncode != 0:
        pytest.skip("no committed tree to read — git could not answer")
    return shown.stdout


def test_dunder_version_matches_pyproject() -> None:
    """As they are on disk."""
    manifest = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert pytest_rhiza.__version__ == manifest["project"]["version"]


def test_the_committed_uv_lock_matches_the_committed_pyproject() -> None:
    """Both as committed, so that an edit in progress is no difference."""
    packages = tomllib.loads(_committed("uv.lock"))["package"]
    locked = [package["version"] for package in packages if package["name"] == "pytest-rhiza"]

    assert locked == [tomllib.loads(_committed("pyproject.toml"))["project"]["version"]]


def test_a_release_rewrites_the_other_places() -> None:
    """And only there: a bare number would change any other package in the lockfile that has the same one."""
    manifest = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    files = manifest["tool"]["bumpversion"]["files"]

    for filename, anchor in (("src/pytest_rhiza/__init__.py", "__version__"), ("uv.lock", "pytest-rhiza")):
        searches = [entry["search"] for entry in files if entry["filename"] == filename]
        assert searches, filename
        assert all(anchor in search for search in searches), filename


def test_the_type_marker_is_in_a_folder_that_the_wheel_ships() -> None:
    """Without ``py.typed`` a consumer's type checker ignores every annotation here (#73)."""
    manifest = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    packages = manifest["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"]

    assert any((ROOT / package / "py.typed").is_file() for package in packages), packages


def test_every_shipped_file_is_covered_by_a_cache_key() -> None:
    """Or uv keeps an old wheel, which the ``wheel`` gate (#136) then tests (#147, #148)."""
    tool = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]
    packages = tool["hatch"]["build"]["targets"]["wheel"]["packages"]
    files = {path for package in packages for path in (ROOT / package).rglob("*") if path.is_file()}
    shipped = {path for path in files if "__pycache__" not in path.parts}
    covered = {path for key in tool["uv"]["cache-keys"] for path in ROOT.glob(key["file"])}

    assert shipped, "the wheel ships nothing"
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

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "pytest_rhiza"

FIXTURES = {"root", "logger", "latest_tag"}
OPTIONS = {"--rhiza-root", "--rhiza-strict"}
SETTINGS = {
    "import-layers",
    "max-class-methods",
    "max-function-lines",
    "max-module-statements",
    "public-api",
    "tests-may-skip",
    "tests-without-assertion",
}
CHECKS: dict[str, tuple[str, ...]] = {
    "test_cargo_toml": (
        "TestCargoToml::test_cargo_toml_exists",
        "TestCargoToml::test_cargo_toml_is_valid_toml",
        "TestPackageFields::test_required_field_present",
        "TestPackageFields::test_name_is_non_empty_string",
        "TestPackageFields::test_version_follows_semver",
        "TestPackageFields::test_description_is_non_empty_string",
        "TestPackageFields::test_a_license_is_declared",
        "TestBumpversionConfig::test_a_discoverable_config_exists",
        "TestBumpversionConfig::test_no_other_config_shadows_the_synced_one",
        "TestBumpversionConfig::test_the_config_does_not_pin_a_current_version",
        "TestBumpversionConfig::test_the_config_targets_the_version_file",
        "TestBumpversionConfig::test_the_search_is_anchored_to_the_version_declaration",
        "TestBumpversionConfig::test_the_release_flow_owns_the_commit_and_the_tag",
        "TestGitTagVersion::test_cargo_version_is_not_behind_the_latest_tag",
        "TestGitTagVersion::test_the_bump_that_produced_this_version_was_tagged",
    ),
    "test_code_size": ("test_functions_stay_short", "test_classes_stay_small", "test_modules_stay_small"),
    "test_docs": ("test_every_page_is_in_the_menu", "test_every_link_to_a_heading_finds_it"),
    "test_docstrings": ("test_doctests",),
    "test_go_module": (
        "TestGoMod::test_go_mod_exists",
        "TestGoMod::test_module_path_declared",
        "TestGoMod::test_go_directive_is_recent_enough_for_the_deps_gate",
        "TestVersionConstant::test_version_file_exists",
        "TestVersionConstant::test_version_is_semver",
        "TestBumpversionConfig::test_a_discoverable_config_exists",
        "TestBumpversionConfig::test_no_other_config_shadows_the_synced_one",
        "TestBumpversionConfig::test_the_config_does_not_pin_a_current_version",
        "TestBumpversionConfig::test_the_config_targets_the_version_file",
        "TestBumpversionConfig::test_the_search_is_anchored_to_the_version_declaration",
        "TestBumpversionConfig::test_the_release_flow_owns_the_commit_and_the_tag",
        "TestGitTagVersion::test_the_version_constant_is_not_behind_the_latest_tag",
        "TestGitTagVersion::test_the_bump_that_produced_this_version_was_tagged",
    ),
    "test_imports": (
        "test_no_private_name_is_imported_from_another_module",
        "test_no_import_cycles",
        "test_imports_point_to_lower_layers",
    ),
    "test_pyproject": (
        "TestPyprojectToml::test_pyproject_toml_exists",
        "TestPyprojectToml::test_pyproject_toml_is_valid_toml",
        "TestPyprojectToml::test_project_table_present",
        "TestProjectFields::test_required_field_present",
        "TestProjectFields::test_name_is_non_empty_string",
        "TestProjectFields::test_a_version_is_declared",
        "TestProjectFields::test_version_follows_semver",
        "TestProjectFields::test_requires_python_is_set",
        "TestProjectFields::test_authors_have_names",
        "TestProjectFields::test_description_is_non_empty_string",
        "TestProjectUrls::test_urls_table_present",
        "TestProjectUrls::test_homepage_configured",
        "TestProjectUrls::test_repository_configured",
        "TestProjectClassifiers::test_python_version_classifier_present",
        "TestProjectClassifiers::test_no_license_classifier",
        "TestDependencyGroups::test_test_group_present",
        "TestDependencyGroups::test_test_group_includes_pytest",
        "TestBumpversionConfigIsDiscoverable::test_a_discoverable_config_exists",
        "TestBumpversionConfigIsDiscoverable::test_pyproject_is_the_config_that_wins",
        "TestBumpversionConfigIsDiscoverable::test_config_does_not_duplicate_the_version",
        "TestBumpversionConfigIsDiscoverable::test_the_release_flow_owns_the_commit_and_the_tag",
        "TestGitTagVersion::test_pyproject_version_is_not_behind_the_latest_tag",
        "TestGitTagVersion::test_the_bump_that_produced_this_version_was_tagged",
    ),
    "test_readme": (
        "TestReadmeExists::test_readme_file_exists_at_root",
        "TestReadmeExists::test_readme_is_readable",
        "TestReadmeBashFragments::test_bash_blocks_basic_syntax",
    ),
    "test_readme_validation": (
        "test_readme_pycon_transcripts_hold",
        "test_readme_runs",
        "TestReadmeTestEdgeCases::test_readme_pycon_fences_parse",
        "TestReadmeTestEdgeCases::test_readme_code_is_syntactically_valid",
    ),
    "test_release_tags": ("test_latest_tag_is_reachable_from_a_branch",),
    "test_public_api": ("test_the_public_api_is_as_recorded",),
    "test_test_suite": ("test_every_test_checks_something", "test_no_test_is_switched_off"),
    "test_workflows": (
        "test_every_action_is_pinned_to_a_commit",
        "test_every_job_has_a_time_limit",
        "test_no_step_may_fail_unnoticed",
        "test_no_script_contains_text_from_outside",
    ),
}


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
    """The modules, and the tests in each, as pytest collects them."""
    modules = sorted(path.stem for path in (PACKAGE / "checks").glob("test_*.py"))
    lines = _pytest("--collect-only", "-q", "--pyargs", *(f"pytest_rhiza.checks.{name}" for name in modules))
    collected: dict[str, list[str]] = {name: [] for name in modules}
    for path, _, test in (line.partition("::") for line in lines.splitlines() if "::" in line):
        collected[Path(path).stem].append(test.split("[")[0])

    assert {name: set(tests) for name, tests in collected.items()} == {
        name: set(tests) for name, tests in CHECKS.items()
    }


def test_the_fixtures_keep_their_names() -> None:
    """Read from the plugin itself, since pytest's own listing mixes in every other plugin's."""
    tree = ast.parse((PACKAGE / "plugin.py").read_text(encoding="utf-8"))
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    fixtures = {node.name for node in functions if any("fixture" in ast.unparse(mark) for mark in node.decorator_list)}

    assert fixtures == FIXTURES


def test_the_options_keep_their_names() -> None:
    """As ``pytest --help`` lists them."""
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

    assert set(re.findall(r"^\| `(test_\w+)`", section, re.MULTILINE)) == set(CHECKS)


# The workflows keep what makes a green run mean something.
#
# ``actionlint`` proves they are valid. It has no opinion on an action that follows a moving
# branch, a job missing from ``ci-gate``, or a system dropped from the matrix, and each of
# those would leave every check green. Read by hand, because a
# YAML parser would be one more dependency.

ROOT = Path(__file__).resolve().parents[1]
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


def test_an_unpinned_action_is_recognised() -> None:
    """A tag, a branch, a commit nobody can put a version to, and a shortened one."""
    refs = ["v7", "main # v7.0.1", "a" * 40, f"{'a' * 39} # v7.0.1"]
    text = "".join(f"      - uses: actions/checkout@{ref}\n" for ref in refs)

    assert [_pinned(use) for use in _uses(text)] == [False] * len(refs)
