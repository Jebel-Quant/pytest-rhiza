"""Subject-repository tests for ``checks/test_workflows.py`` (#236).

Each rule is tried on a workflow that breaks it in one place, beside the sound one, so a
failure can only come from that place and has to name its line.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest

from pytest_rhiza._workflows import (
    pasted_values,
    read_lines,
    tolerated_failures,
    unbounded_jobs,
    unpinned_actions,
    violations,
    workflow_files,
)

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from pathlib import Path

    from conftest import Subject

COMMIT = "a" * 40

SOUND = f"""\
name: CI
on: push
defaults:
  run:
    working-directory: ${{{{ inputs.folder }}}}
jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{COMMIT} # v7.0.1
      - name: Test
        run: |
          echo "$TAG"
          make test
        env:
          TAG: ${{{{ github.ref_name }}}}
  other:
    uses: ./.github/workflows/other.yml
"""

ACTION = """\
name: Set up
runs:
  using: composite
  steps:
    - run: echo hello
      shell: bash
"""

BROKEN = {
    "test_every_action_is_pinned_to_a_commit": (f"checkout@{COMMIT} # v7.0.1", "checkout@v7", 11),
    "test_every_job_has_a_time_limit": ("    timeout-minutes: 10\n", "", 7),
    "test_no_step_may_fail_unnoticed": ("      - name: Test\n", "      - continue-on-error: true\n", 12),
    "test_no_script_contains_text_from_outside": ('"$TAG"', '"${{ github.ref_name }}"', 14),
}
"""For each check: what to replace in the sound workflow, with what, and the line reported."""

PATH = ".github/workflows/ci.yml"


class TestTheCheck:
    """The four rules, run the way a project runs them."""

    def test_sound_workflows_pass(self, subject: Callable[..., Subject]) -> None:
        """A workflow and a composite action, which has steps and no jobs."""
        repo = subject({PATH: SOUND, ".github/actions/setup/action.yml": ACTION})

        result = repo.run("test_workflows", args=("--rhiza-strict",))

        assert result.returncode == 0, result.stdout + result.stderr
        assert "4 passed" in result.stdout, result.stdout
        assert "not checked" not in result.stdout, result.stdout

    @pytest.mark.parametrize("name", BROKEN)
    def test_a_broken_rule_names_the_line(self, subject: Callable[..., Subject], name: str) -> None:
        """Only that check fails."""
        before, after, line = BROKEN[name]
        repo = subject({PATH: SOUND.replace(before, after)})

        result = repo.run("test_workflows", args=("-rf",))

        assert "1 failed, 3 passed" in result.stdout, result.stdout
        assert name in result.stdout
        assert f"{PATH}:{line}: " in result.stdout, result.stdout

    def test_files_from_the_template_are_left_out_and_counted(self, subject: Callable[..., Subject]) -> None:
        """The project cannot fix those, and has to see that they were not checked."""
        lock = f"files:\n- {PATH}\nstrategy: merge\n"
        files = {PATH: SOUND.replace("    timeout-minutes: 10\n", ""), ".rhiza/template.lock": lock}

        some = subject({**files, ".github/workflows/own.yaml": SOUND}).run("test_workflows")
        every = subject(files).run("test_workflows", args=("--rhiza-strict",))

        assert some.returncode == 0, some.stdout
        assert "4 passed" in some.stdout, some.stdout
        assert "1 of 2 files not checked" in some.stdout, some.stdout
        assert "4 skipped" in every.stdout, every.stdout
        assert "every workflow comes from the rhiza template" in every.stdout

    def test_a_project_without_workflows_skips(self, subject: Callable[..., Subject]) -> None:
        """Not applicable, so strict mode leaves it alone."""
        result = subject({"README.md": "# Demo\n"}).run("test_workflows", args=("--rhiza-strict",))

        assert result.returncode == 0, result.stdout
        assert "4 skipped" in result.stdout
        assert "no GitHub workflows" in result.stdout


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ("- uses: a/b@v1", True),
        ("- uses: a/b@main # v1.0.0", True),
        (f"- uses: a/b@{'a' * 39}", True),
        (f"- uses: 'a/b@{COMMIT}'", False),
        ("- uses: docker://alpine:3", True),
        (f"- uses: docker://alpine@sha256:{'b' * 64}", False),
        ("- uses: ./.github/actions/setup", False),
        ("- uses:", False),
        ("# - uses: a/b@v1", False),
        ("- run: |\n    uses: a/b@v1", False),
        ("- with: {a: b}\n  uses: a/b@v1", True),
    ],
)
def test_which_actions_are_pinned(line: str, found: bool) -> None:
    """A script that mentions ``uses:`` uses nothing."""
    assert bool(unpinned_actions(line)) is found


@pytest.mark.parametrize(
    ("value", "found"),
    [("true", True), ("'True'", True), ("true # for now", True), ("false", False), ("${{ matrix.new }}", False)],
)
def test_which_failures_are_tolerated(value: str, found: bool) -> None:
    """Only a step that may always fail."""
    assert bool(tolerated_failures(f"- run: a\n  continue-on-error: {value}\n")) is found


@pytest.mark.parametrize(
    ("script", "found"),
    [
        ("- run: echo ${{ github.event.release.tag_name }}", True),
        ("- run: |\n\n    # ${{ github.event.issue.title }}\n", True),
        ("- run: >-\n    echo\n    ${{ inputs.name }}", True),
        ("- run: echo a\n    ${{ github.ref }}", True),
        ("- run: echo ${{ secrets.TOKEN }}", True),
        ("- run: echo ${{ GITHUB.HEAD_REF }}", True),
        ("- run: echo ${{ format('{0}', github.head_ref) }}", True),
        ("- run: echo ${{ github.event.number }}-${{ github.event.pull_request.head.sha }}", False),
        ("- run: echo ${{ github.event.number }} ${{ inputs.name }}", True),
        ("- run: echo ${{ github.event_name }} ${{ github.ref_type }} ${{ github.sha }}", False),
        ("- run: echo ${{ matrix.python }} ${{ needs.inputs.result }}", False),
        ("- run: echo a\n  env:\n    B: ${{ inputs.name }}", False),
        ("- name: ${{ inputs.name }}\n  run: echo a", False),
        ("- if: |\n    ${{ inputs.name }}\n  run: echo a", False),
    ],
)
def test_which_values_come_from_outside(script: str, found: bool) -> None:
    """However the script is written, and only in a script."""
    assert bool(pasted_values(script)) is found


@pytest.mark.parametrize(
    ("job", "found"),
    [
        ("    steps:\n      - run: a", True),
        ("    steps:\n      - run: a\n        timeout-minutes: 5", True),
        ("    # timeout-minutes: 5\n    steps:\n      - run: a", True),
        ("    timeout-minutes: 5\n    steps:\n      - run: a", False),
        ("    steps:\n    - run: a\n    timeout-minutes: ${{ matrix.limit }}", False),
        ("    uses: ./.github/workflows/other.yml", False),
        ("    runs-on: a", False),
    ],
)
def test_which_jobs_have_a_time_limit(job: str, found: bool) -> None:
    """A second job, whose line is the one reported, and a setting after the jobs."""
    text = f"jobs:\n  first:\n    timeout-minutes: 5\n    steps:\n      - run: a\n  second:\n{job}\nenv:\n  steps: a\n"

    assert unbounded_jobs(text) == ([6] if found else [])


@pytest.mark.parametrize("text", ["", "jobs:\n", "jobs:\n  a:\n", ACTION])
def test_a_file_without_jobs_has_none_unbounded(text: str) -> None:
    """An action has steps and no jobs."""
    assert unbounded_jobs(text) == []


@pytest.mark.parametrize(
    ("before", "after", "allowed"),
    [
        ("", "  # rhiza-allow: the service is often down", True),
        ("  # rhiza-allow: the service is often down\n", "", True),
        ("  # rhiza-allow: the service\n  # is often down\n", "", True),
        ("  # rhiza-allow: the shell\n  shell: bash\n", "", False),
        ("", "  # rhiza-allow:", False),
        ("  # the service is often down\n", "", False),
    ],
)
def test_an_exception_needs_a_reason_and_the_right_place(before: str, after: str, allowed: bool) -> None:
    """On the line or directly above it."""
    text = f"- run: a\n{before}  continue-on-error: true{after}\n"

    assert bool(violations(tolerated_failures, text)) is not allowed


def test_a_line_that_is_no_key_is_still_read() -> None:
    """A list of plain values, and a quoted key."""
    assert [(line.key, line.value) for line in read_lines("'on':\n  - push\n")] == [("on", ""), ("", "")]


def test_every_place_for_a_workflow_is_searched(tmp_path: Path) -> None:
    """Both endings, nested actions, and an action the repository itself publishes."""
    names = [".github/workflows/a.yml", ".github/workflows/b.yaml", ".github/actions/c/d/action.yml", "action.yaml"]
    for name in [*names, ".github/dependabot.yml", ".github/actions/c/other.yml"]:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).touch()

    assert [path.relative_to(tmp_path).as_posix() for path in workflow_files(tmp_path)] == names
