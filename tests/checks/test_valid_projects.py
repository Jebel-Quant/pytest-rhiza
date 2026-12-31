"""Valid projects pass every check, however unusual they or their surroundings are.

A check that fails a correct project costs more trust than one that misses a defect, and
nearly every such case found so far was a combination no single check's tests had tried: a
Flit project (#227), tags printed in columns (#228), a run from a git hook (#222), warnings
turned into errors (#224). So all the Python checks run together here, in strict mode, over
whole projects.

Every setting has a twin: the same surroundings with a broken project, which must still fail
in each of the ways it is broken. Otherwise a setting that switched the checks off would pass.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest
from conftest import RHIZA_MANAGED
from test_check_docs import SOUND as SOUND_DOCS
from test_check_pyproject import SOUND_PYPROJECT
from test_check_workflows import SOUND as SOUND_WORKFLOW

from pytest_rhiza._fences import bash_usable

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

ALL = (
    "test_readme",
    "test_readme_validation",
    "test_pyproject",
    "test_docstrings",
    "test_release_tags",
    "test_workflows",
    "test_docs",
    "test_imports",
    "test_test_suite",
    "test_code_size",
    "test_public_api",
)

EXAMPLE = '"""A package.\n\n>>> 1 + 1\n2\n"""\n'
FUNCTION = '\n\ndef scale(value: int, by: int = 2) -> int:\n    """Scale a value."""\n    return value * by\n'
SHELL = "```bash\nls\n```\n\n" if bash_usable() else ""

SOUND = {
    **SOUND_DOCS,
    ".github/workflows/ci.yml": SOUND_WORKFLOW,
    "pyproject.toml": SOUND_PYPROJECT,
    "README.md": f"# Demo\n\n{SHELL}```pycon\n>>> 1 + 1\n2\n```\n",
    "src/demo/__init__.py": EXAMPLE + FUNCTION,
    "src/demo/template.py": "import {{ name }}\n",
    "tests/test_demo.py": "def test_demo():\n    assert True\n",
    "tests/public_api.txt": "demo.scale(value, by=2)\n",
    **RHIZA_MANAGED,
}

EXCLUDE = {"RHIZA_DOCTEST_EXCLUDE": "src/demo/template.py"}
"""The project ships a template and says so, which makes the doctest check give a warning."""


def _written(line: str, instead: str) -> dict[str, str]:
    """Return the sound project with one line of its manifest replaced."""
    assert line in SOUND_PYPROJECT
    return {**SOUND, "pyproject.toml": SOUND_PYPROJECT.replace(line, instead)}


PROJECTS: dict[str, tuple[dict[str, str], tuple[tuple[str, ...], ...]]] = {
    "version-from-git": (_written('version = "1.2.3"', 'dynamic = ["version"]'), ()),
    "description-from-the-module": (
        _written('description = "A demonstration project"', 'dynamic = ["description"]'),
        (),
    ),
    "two-packages": (
        {**SOUND, "src/other/__init__.py": EXAMPLE, "src/other/part.py": "from demo import __doc__\n"},
        (),
    ),
    "annotated-tag": (SOUND, (("tag", "-d", "v1.2.3"), ("tag", "-a", "v1.2.3", "-m", "release"))),
    "detached-head": (SOUND, (("checkout", "-q", "--detach"),)),
    "branch-named-like-the-tag": (SOUND, (("branch", "v1.2.3"),)),
}
"""Files, and the git commands to run once they are committed and tagged ``v1.2.3``."""

SETTINGS = ("tags-in-columns", "signatures-in-the-log", "inside-another-repositorys-hook", "warnings-are-errors")

BROKEN = {
    **SOUND,
    "pyproject.toml": SOUND_PYPROJECT.replace('license = "MIT"\n', "")
    + '\n[tool.pytest-rhiza]\nimport-layers = [["low", "part"], ["high"]]\nmax-module-statements = 1\n',
    "README.md": SOUND["README.md"].replace("2\n", "3\n"),
    "src/demo/__init__.py": EXAMPLE.replace("2\n", "3\n"),
    ".github/workflows/ci.yml": SOUND_WORKFLOW.replace("    timeout-minutes: 10\n", ""),
    "docs/lost.md": "[a](#gone)\n",
    "src/demo/part.py": "from demo import _hidden\n",
    "src/demo/low.py": "from demo import high\nx = 1\n",
    "tests/test_demo.py": "import pytest\n\n\ndef test_demo():\n    pytest.skip()\n",
    "src/demo/high.py": "from demo import low\n",
}

BROKEN_WAYS = (
    "test_required_field_present[license]",
    "test_pyproject_version_is_not_behind_the_latest_tag",
    "test_readme_pycon_transcripts_hold",
    "test_doctests",
    "test_every_job_has_a_time_limit",
    "test_every_page_is_in_the_menu",
    "test_every_link_to_a_heading_finds_it",
    "test_no_private_name_is_imported_from_another_module",
    "test_no_import_cycles",
    "test_imports_point_to_lower_layers",
    "test_every_test_checks_something",
    "test_no_test_is_switched_off",
    "test_modules_stay_small",
    "test_the_public_api_is_as_recorded",
)


def _surround(
    setting: str, project: Subject, subject: Callable[..., Subject]
) -> tuple[tuple[str, ...], dict[str, str]]:
    """Apply one setting.

    Args:
        setting: A name from :data:`SETTINGS`.
        project: The project about to be checked.
        subject: Builds the other repository, for the setting that needs one.

    Returns:
        Arguments and environment variables for the run.
    """
    if setting == "tags-in-columns":
        project.git("config", "column.ui", "always")
    if setting == "signatures-in-the-log":
        project.git("config", "log.showSignature", "true")
    if setting == "inside-another-repositorys-hook":
        return (), {"GIT_DIR": str(subject({"README.md": "# Caller\n"}).path / ".git")}
    return (("-W", "error") if setting == "warnings-are-errors" else ()), {}


@pytest.mark.parametrize("name", PROJECTS)
def test_an_unusual_project_passes(subject: Callable[..., Subject], name: str) -> None:
    """In strict mode, so a check that could not measure anything fails here too."""
    files, commands = PROJECTS[name]
    project = subject(files, tag="v1.2.3")
    for command in commands:
        project.git(*command)

    result = project.run(*ALL, args=("--rhiza-strict",), env=EXCLUDE)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("setting", SETTINGS)
def test_a_setting_changes_nothing(subject: Callable[..., Subject], setting: str) -> None:
    """The sound project passes and the broken one fails in every way it is broken."""
    sound, broken = subject(SOUND, tag="v1.2.3"), subject(BROKEN, tag="v1.2.3")
    sound.git("tag", "v0.9.0")
    broken.git("tag", "v2.0.0")

    args, env = _surround(setting, sound, subject)
    passing = sound.run(*ALL, args=("--rhiza-strict", *args), env={**EXCLUDE, **env})
    args, env = _surround(setting, broken, subject)
    failing = broken.run(*ALL, args=("--rhiza-strict", "-rf", *args), env={**EXCLUDE, **env})

    assert passing.returncode == 0, passing.stdout + passing.stderr
    summary = [line for line in failing.stdout.splitlines() if line.startswith("FAILED")]
    assert [way for way in BROKEN_WAYS if not any(way in line for line in summary)] == [], failing.stdout
    assert f"{len(BROKEN_WAYS)} failed" in failing.stdout, failing.stdout
