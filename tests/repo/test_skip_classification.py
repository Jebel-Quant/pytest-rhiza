"""Every skip under ``src/pytest_rhiza/`` is classified on purpose, never by default (#138).

#133 split skips into two kinds. *Not applicable* is a plain ``pytest.skip``: nothing was
there to judge, and strict mode leaves it alone. *Unmeasured* is
``_skips.unmeasured()``: the inputs were missing, so a green run says nothing, and
``--rhiza-strict`` fails it. CLAUDE.md says a new "inputs were missing" skip **must** use
``unmeasured()``. Before this test nothing enforced that, and the default is the lenient
kind, so a new skip written the obvious way would have been one strict mode ignores. That
is the #34 failure mode coming back through the one door #133 left open.

So :data:`CLASSIFIED` records every call site's module, enclosing scope and kind, with a
one-line reason for the kind. The tests compare it with an AST walk over the source in
both directions:

* a call site with no entry fails, so a new skip needs a decision someone can review;
* an entry with no call site fails, so the table cannot go stale.

Sites are keyed by scope rather than line number, so an edit elsewhere in a module does
not churn the table. The skip's own message is left out of the key for the same reason:
rewording one should not need a table edit. Moving a skip to another kind or another
function does change the key, and that is a change worth a second look.

The walk recognises ``pytest.skip(...)`` and ``unmeasured(...)``, the only two spellings
the package uses. :func:`test_no_other_skip_spelling_is_used` closes the obvious ways
around it (``pytest.importorskip``, ``pytest.mark.skip`` and ``pytest.mark.skipif``),
since a skip the walk cannot see is a skip this table cannot classify.
"""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path
from typing import NamedTuple

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "pytest_rhiza"

NOT_APPLICABLE = "not applicable"
UNMEASURED = "unmeasured"

MECHANISM = ("_skips.py", "unmeasured")
"""The ``pytest.skip`` inside ``unmeasured()`` itself. It is how an unmeasured skip is
raised, not a site of either kind, so the walk leaves it out. The tests assert that it
still exists, so this exemption cannot outlive the code it describes."""


class Site(NamedTuple):
    """One classified skip: where it is raised, its kind, and why that kind is right."""

    module: str
    scope: str
    kind: str
    why: str


CLASSIFIED: tuple[Site, ...] = (
    # The bumpversion base class (#14). Each defers to the sibling test that reports the gap.
    Site(
        "_bumpversion.py",
        "SyncedBumpversionConfig.bumpversion",
        NOT_APPLICABLE,
        "TestBumpversionConfig reports the missing config",
    ),
    Site(
        "_bumpversion.py",
        "SyncedBumpversionConfig.test_no_other_config_shadows_the_synced_one",
        NOT_APPLICABLE,
        "test_a_discoverable_config_exists reports it",
    ),
    Site(
        "_bumpversion.py",
        "SyncedBumpversionConfig.test_the_search_is_anchored_to_the_version_declaration",
        NOT_APPLICABLE,
        "test_the_config_targets_the_version_file reports it",
    ),
    # The commit-and-tag rule describes /rhiza:release, so it needs that workflow declared (#144).
    Site(
        "_bumpversion.py",
        "require_rhiza_release_flow",
        NOT_APPLICABLE,
        "rhiza release workflow not declared: nothing to judge",
    ),
    # A release in flight with no nameable default branch (#117).
    Site(
        "_release_state.py",
        "_stalled_release",
        UNMEASURED,
        "no default branch to search, so a stall cannot be judged",
    ),
    # A line from git that is no date (#223).
    Site("_release_state.py", "_stalled_release", UNMEASURED, "an unreadable date dates nothing"),
    # A shallow clone whose history ends before the bump (#173).
    Site(
        "_release_state.py",
        "merged_bump_date",
        UNMEASURED,
        "the commit that introduced the version was not fetched, so a stall cannot be judged",
    ),
    # Cargo.
    Site("checks/test_cargo_toml.py", "cargo_toml", NOT_APPLICABLE, "not a Rust repo"),
    Site("checks/test_cargo_toml.py", "package", NOT_APPLICABLE, "a virtual workspace has no [package]"),
    Site("checks/test_cargo_toml.py", "declared_version", NOT_APPLICABLE, "the workspace shares no version"),
    Site("checks/test_cargo_toml.py", "declared_version", NOT_APPLICABLE, "version inherited from another manifest"),
    Site(
        "checks/test_cargo_toml.py",
        "TestPackageFields.test_description_is_non_empty_string",
        NOT_APPLICABLE,
        "description inherited from the workspace",
    ),
    # Code size.
    Site("checks/test_code_size.py", "source", NOT_APPLICABLE, "not a Python project"),
    # Documentation pages.
    Site("checks/test_docs.py", "test_every_page_is_in_the_menu", NOT_APPLICABLE, "no mkdocs site"),
    Site("checks/test_docs.py", "test_every_page_is_in_the_menu", NOT_APPLICABLE, "mkdocs makes the menu itself"),
    Site("checks/test_docs.py", "test_every_page_is_in_the_menu", NOT_APPLICABLE, "no pages of the project's own"),
    Site("checks/test_docs.py", "test_every_link_to_a_heading_finds_it", NOT_APPLICABLE, "no such links"),
    # Doctests.
    Site(
        "checks/test_docstrings.py",
        "_report_unmeasured",
        UNMEASURED,
        "a configured folder or a third-party import is missing: those examples were not run",
    ),
    Site("checks/test_docstrings.py", "test_doctests", UNMEASURED, "no doctest folder: nothing was run"),
    Site("checks/test_docstrings.py", "test_doctests", UNMEASURED, "no doctests found: nothing was run"),
    # Go.
    Site("checks/test_go_module.py", "go_mod", NOT_APPLICABLE, "not a Go repo"),
    # Imports.
    Site(
        "checks/test_imports.py",
        "trees",
        NOT_APPLICABLE,
        "not a Python project",
    ),
    Site(
        "checks/test_imports.py",
        "test_imports_point_to_lower_layers",
        NOT_APPLICABLE,
        "layers are optional: the project lists none",
    ),
    # pyproject.toml.
    Site("checks/test_pyproject.py", "pyproject", NOT_APPLICABLE, "not a Python repo"),
    Site("checks/test_pyproject.py", "static_version", NOT_APPLICABLE, "dynamic version: nothing written to compare"),
    Site("checks/test_pyproject.py", "static_version", NOT_APPLICABLE, "dynamic version: nothing written to compare"),
    Site("checks/test_pyproject.py", "_skip_when_supplied", NOT_APPLICABLE, "dynamic field: no written value to judge"),
    Site("checks/test_pyproject.py", "TestProjectUrls.urls", NOT_APPLICABLE, "optional table not declared"),
    Site(
        "checks/test_pyproject.py", "TestProjectClassifiers.classifiers", NOT_APPLICABLE, "optional field not declared"
    ),
    Site(
        "checks/test_pyproject.py",
        "TestDependencyGroups.dependency_groups",
        NOT_APPLICABLE,
        "test_test_group_present reports it",
    ),
    Site(
        "checks/test_pyproject.py",
        "TestBumpversionConfigIsDiscoverable.test_config_does_not_duplicate_the_version",
        NOT_APPLICABLE,
        "test_a_discoverable_config_exists reports it",
    ),
    Site(
        "checks/test_pyproject.py",
        "TestBumpversionConfigIsDiscoverable.test_the_release_flow_owns_the_commit_and_the_tag",
        NOT_APPLICABLE,
        "test_a_discoverable_config_exists reports it",
    ),
    # README fences.
    Site(
        "checks/test_readme.py",
        "TestReadmeBashFragments.test_bash_blocks_basic_syntax",
        UNMEASURED,
        "no working bash -n: fences unchecked",
    ),
    # Release tags.
    Site(
        "checks/test_release_tags.py",
        "test_latest_tag_is_reachable_from_a_branch",
        UNMEASURED,
        "shallow clone: graph incomplete",
    ),
    Site(
        "checks/test_release_tags.py",
        "test_latest_tag_is_reachable_from_a_branch",
        UNMEASURED,
        "tagged commit not fetched",
    ),
    Site(
        "checks/test_release_tags.py",
        "test_latest_tag_is_reachable_from_a_branch",
        UNMEASURED,
        "no branch fetched",
    ),
    # The public API.
    Site("checks/test_public_api.py", "_current", NOT_APPLICABLE, "not a Python project"),
    Site(
        "checks/test_public_api.py", "_current", UNMEASURED, "a module could not be imported, so its names are unknown"
    ),
    Site("checks/test_public_api.py", "test_the_public_api_is_as_recorded", UNMEASURED, "nothing to compare with"),
    # The project's own tests.
    Site("checks/test_test_suite.py", "suite", UNMEASURED, "no tests found: nothing was judged"),
    # Workflows.
    Site("checks/test_workflows.py", "workflows", NOT_APPLICABLE, "the repository has no workflows"),
    Site("checks/test_workflows.py", "workflows", NOT_APPLICABLE, "the template owns every one of them"),
    # The fixture every tag-comparing check depends on.
    Site("plugin.py", "latest_tag", UNMEASURED, "no tags: nothing to compare against"),
    Site("plugin.py", "latest_tag", UNMEASURED, "git failed: whether there are tags is unknown"),
)


def _call_kind(node: ast.Call) -> str | None:
    """Return the kind a call raises, or None if it is not a skip.

    Examples:
        >>> _call_kind(ast.parse('pytest.skip("x")').body[0].value)
        'not applicable'
        >>> _call_kind(ast.parse('unmeasured("x")').body[0].value)
        'unmeasured'
        >>> _call_kind(ast.parse('print("x")').body[0].value) is None
        True
    """
    func = node.func
    if (
        isinstance(func, ast.Attribute)
        and func.attr == "skip"
        and isinstance(func.value, ast.Name)
        and func.value.id == "pytest"
    ):
        return NOT_APPLICABLE
    if isinstance(func, ast.Name) and func.id == "unmeasured":
        return UNMEASURED
    return None


def skip_sites(module: str, source: str) -> list[tuple[str, str, str]]:
    """Return ``(module, scope, kind)`` for every skip call in ``source``.

    The scope is the dotted chain of enclosing classes and functions, as in
    :class:`Site`. Calls inside docstrings are text, not code, so a doctest that
    demonstrates a skip is not a site. :func:`test_the_walk_finds_a_planted_site` and
    :func:`test_a_doctest_skip_is_not_a_site` pin both properties.
    """
    sites: list[tuple[str, str, str]] = []
    scope: list[str] = []

    def visit(node: ast.AST) -> None:
        """Record ``node`` if it is a skip call, then recurse with the scope kept current."""
        named = isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        if named:
            scope.append(node.name)
        if isinstance(node, ast.Call) and (kind := _call_kind(node)):
            sites.append((module, ".".join(scope), kind))
        for child in ast.iter_child_nodes(node):
            visit(child)
        if named:
            scope.pop()

    visit(ast.parse(source))
    return sites


def _package_sources() -> dict[str, str]:
    """Map each module under ``src/pytest_rhiza/`` (POSIX path) to its source."""
    return {path.relative_to(PACKAGE).as_posix(): path.read_text(encoding="utf-8") for path in PACKAGE.rglob("*.py")}


def _found() -> Counter[tuple[str, str, str]]:
    """Every skip site in the package, the mechanism excepted, as a multiset."""
    found: Counter[tuple[str, str, str]] = Counter()
    for module, source in _package_sources().items():
        for site in skip_sites(module, source):
            if site[:2] != MECHANISM:
                found[site] += 1
    return found


def _classified() -> Counter[tuple[str, str, str]]:
    """Every entry in :data:`CLASSIFIED`, keyed the way :func:`skip_sites` keys a site."""
    return Counter((site.module, site.scope, site.kind) for site in CLASSIFIED)


def test_every_skip_site_is_classified() -> None:
    """A new skip, or one that changed kind or scope, needs an entry in the table."""
    unclassified = _found() - _classified()
    assert not unclassified, (
        "Skip sites with no entry in CLASSIFIED. Decide whether each is not applicable "
        "(nothing to judge) or unmeasured (inputs missing, use unmeasured()), then add it: "
        f"{sorted(unclassified.elements())}"
    )


def test_every_classified_entry_still_exists() -> None:
    """An entry whose call site was removed, moved or reclassified must go too."""
    stale = _classified() - _found()
    assert not stale, f"CLASSIFIED entries that match no skip call in src: {sorted(stale.elements())}"


def test_the_mechanism_exemption_still_matches_the_code() -> None:
    """The one exempt call has to exist, or the exemption is hiding nothing on purpose."""
    sources = _package_sources()
    module, scope = MECHANISM
    assert (module, scope, NOT_APPLICABLE) in skip_sites(module, sources[module])


def test_the_walk_finds_a_planted_site() -> None:
    """The comparison is only as good as the walk, so it must see a skip in a nested scope."""
    source = "class T:\n    def test_x(self):\n        if True:\n            unmeasured('no input')\n"
    assert skip_sites("checks/test_new.py", source) == [("checks/test_new.py", "T.test_x", UNMEASURED)]


def test_a_doctest_skip_is_not_a_site() -> None:
    """``_skips.py`` demonstrates skips in its docstrings; those are text, not call sites."""
    source = "def g():\n    '''>>> pytest.skip(1)'''\n"
    assert skip_sites("m.py", source) == []


def test_no_other_skip_spelling_is_used() -> None:
    """A skip the walk cannot recognise is one the table cannot classify."""
    banned = ("importorskip", "mark.skip", "mark.skipif")
    offenders = [
        f"{module}: {spelling}"
        for module, source in _package_sources().items()
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Attribute)
        for spelling in banned
        if ast.unparse(node).endswith(spelling)
    ]
    assert not offenders, f"Skip spellings outside pytest.skip/unmeasured: {offenders}"
