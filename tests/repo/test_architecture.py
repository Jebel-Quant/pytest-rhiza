"""Rules about the source that hold today and that nothing else would notice being broken.

Each was measured by hand in a quality run and could have slipped the day after. A rule here
is a function over parsed source, so that a planted violation can show it is able to fail:
one that found nothing because it looked in the wrong place would read as a pass.
"""

from __future__ import annotations

import ast
import re
import tomllib
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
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

    assert [source for rule, source in cases if not rule(ast.parse(source))] == []


def test_what_is_allowed_is_not_reported() -> None:
    """Bytes need no encoding, and a named one is enough."""
    source = "path.open('rb')\nopen(p, mode='wb')\nsubprocess.run(argv)\npath.read_text(encoding='utf-8')\n"

    assert not _unnamed_encodings(ast.parse(source))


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
