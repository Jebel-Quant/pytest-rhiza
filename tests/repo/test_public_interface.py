"""What consumers can name, written down, so that changing any of it is a visible decision.

A repository names check modules in its gate, may deselect a single check by its test's
name, asks for the fixtures, and sets the options and variables. Renaming or removing one
breaks that repository, not this one, so nothing here would fail without these lists. To
change the interface on purpose, change the list in the same pull request.
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

from pytest_rhiza._settings import KNOWN

ROOT = Path(__file__).resolve().parents[2]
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
