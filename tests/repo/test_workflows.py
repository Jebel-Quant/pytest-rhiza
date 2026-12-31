"""The workflows keep what makes a green run mean something.

``actionlint`` proves they are valid. It has no opinion on an action that follows a moving
branch, a job missing from ``ci-gate``, or a system dropped from the matrix, and each of
those would leave every check green. Read by hand, because a
YAML parser would be one more dependency.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from scripts.gates import GATES

ROOT = Path(__file__).resolve().parents[2]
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


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_every_action_is_pinned_to_a_commit(workflow: Path) -> None:
    """A tag or branch can be moved to other code after it was reviewed."""
    uses = _uses(workflow.read_text(encoding="utf-8"))

    assert uses, "no action found, so nothing was checked"
    assert [use for use in uses if not _pinned(use)] == []


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_every_job_has_a_time_limit(workflow: Path) -> None:
    """GitHub's own is six hours."""
    jobs = _jobs(workflow.read_text(encoding="utf-8"))
    unbounded = [name for name, job in jobs.items() if not re.search(r"^    timeout-minutes: \d+", job, re.MULTILINE)]

    assert jobs
    assert bool(unbounded) == (workflow.name in UNBOUNDED), unbounded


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


@pytest.mark.parametrize(
    "use",
    [
        "actions/checkout@v7",
        "actions/checkout@main # v7.0.1",
        f"actions/checkout@{'a' * 40}",
        f"actions/checkout@{'a' * 39} # v7.0.1",
    ],
)
def test_an_unpinned_action_is_recognised(use: str) -> None:
    """A tag, a branch, a commit nobody can put a version to, and a shortened one."""
    text = f"jobs:\n  lint:\n    steps:\n      - uses: {use}\n"

    assert [_pinned(found) for found in _uses(text)] == [False]
