"""Tests for the GitHub workflows and composite actions, whatever the project is written in.

Each rule is about a mistake that leaves the run green, so neither the run nor ``actionlint``
reports it: a step allowed to fail, an action that can change under its tag, a job that hangs
for hours, or a branch name run as part of a script. The release workflow runs only on a
release, so there nothing else would report them earlier.

Moved here from ``rhiza-task``, which wrote them for its own repository (#236). Collected by
name: ``pytest --pyargs pytest_rhiza.checks.test_workflows``.

Files the rhiza template owns are left out, since a project cannot fix those. To allow one
place on purpose, give the reason in a comment on the line or directly above it::

    continue-on-error: true  # rhiza-allow: the badge service is often down
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from pytest_rhiza._findings import Places
from pytest_rhiza._template import own_files
from pytest_rhiza._workflows import (
    pasted_values,
    tolerated_failures,
    unbounded_jobs,
    unpinned_actions,
    violations,
    workflow_files,
)


@pytest.fixture(scope="module")
def workflows(root: Path) -> dict[str, str]:
    """Return the text of each workflow and action the project owns, by its path."""
    found = workflow_files(root)
    if not found:
        pytest.skip("no GitHub workflows or composite actions")
    own = own_files(root, found)
    if not own:
        pytest.skip("every workflow comes from the rhiza template")
    return {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8") for path in own}


def _assert_none(rule: Callable[[str], list[int]], workflows: dict[str, str], advice: str) -> None:
    """Fail with every line that breaks a rule, as ``file:line``.

    Args:
        rule: The rule, from :mod:`pytest_rhiza._workflows`.
        workflows: The files, from the :func:`workflows` fixture.
        advice: What is wrong with those lines, and what to write instead.
    """
    found = [f"{path}:{number}" for path, text in workflows.items() for number in violations(rule, text)]
    assert not found, Places(
        "",
        found,
        f": {advice} To keep one on purpose, add `# rhiza-allow: <reason>` on that line or directly above it.",
    )


def test_every_action_is_pinned_to_a_commit(workflows: dict[str, str]) -> None:
    """A tag or a branch can be moved to other code after it was reviewed; a commit cannot."""
    _assert_none(
        unpinned_actions,
        workflows,
        "this action is not pinned, so its owner can change what runs here. "
        "Write the full commit, with the version in a comment: `uses: owner/name@<commit> # v1.2.3`.",
    )


def test_every_job_has_a_time_limit(workflows: dict[str, str]) -> None:
    """A job that hangs is otherwise stopped only after GitHub's six hours."""
    _assert_none(unbounded_jobs, workflows, "this job has no time limit. Give it `timeout-minutes:`.")


def test_no_step_may_fail_unnoticed(workflows: dict[str, str]) -> None:
    """With ``continue-on-error: true`` the run is green whether or not the step did its work."""
    _assert_none(
        tolerated_failures,
        workflows,
        "`continue-on-error: true` hides a failure. Remove it, or give the step an `if:` for when it applies.",
    )


def test_no_script_contains_text_from_outside(workflows: dict[str, str]) -> None:
    """A value pasted into a script is run as part of it."""
    _assert_none(
        pasted_values,
        workflows,
        "this script has a tag, a branch, an input, event text, a secret or one of `vars` pasted into it, "
        "which runs as code. Set it as a variable under `env:` and write `$NAME` in the script, "
        "not `${{ env.NAME }}`, which pastes it as well.",
    )
