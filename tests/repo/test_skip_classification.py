"""Every skip in the package is one of two kinds, on purpose (#138).

*Not applicable* is ``pytest.skip``: there was nothing to judge. *Unmeasured* is ``unmeasured()``:
something was missing, and strict mode fails it (#133). The first is easier to write, so a new skip
that should be the second would go unnoticed, as in #34. It needs an entry here instead, with the reason.
"""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "pytest_rhiza"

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
"""For each module, where it skips, how, and why that kind is right."""


def _calls(node: ast.AST, scope: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    """Return the scope and the name of everything called below a node."""
    if isinstance(node, ast.FunctionDef | ast.ClassDef):
        scope = (*scope, node.name)
    found = [(".".join(scope), ast.unparse(node.func))] if isinstance(node, ast.Call) else []
    return found + [call for child in ast.iter_child_nodes(node) for call in _calls(child, scope)]


def test_every_skip_is_classified_and_every_entry_still_exists() -> None:
    """Compared as multisets, since a function may skip twice for different reasons."""
    found = Counter(
        (path.relative_to(PACKAGE).as_posix(), scope, name)
        for path in PACKAGE.rglob("*.py")
        for scope, name in _calls(ast.parse(path.read_text(encoding="utf-8")))
        if name in (NOT_APPLICABLE, UNMEASURED)
    )
    listed = Counter((module, scope, kind) for module, skips in CLASSIFIED.items() for scope, kind, _ in skips)

    assert not found - listed, "Decide which kind each of these is, and add it to CLASSIFIED."
    assert not listed - found, "These entries match no skip in the package any more."


def test_no_other_way_to_skip_is_used() -> None:
    """One that is not found is one that is not classified."""
    texts = [ast.unparse(ast.parse(path.read_text(encoding="utf-8"))) for path in PACKAGE.rglob("*.py")]

    assert not [text for text in texts for word in ("pytest.importorskip(", "@pytest.mark.skip") if word in text]
