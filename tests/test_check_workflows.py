"""Subject-repository tests for ``checks/test_workflows.py`` (#236).

Each rule is tried on a workflow that breaks it in one place, beside the sound one, so a
failure can only come from that place and has to name its line.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from conftest import Subject

from pytest_rhiza._workflows import (
    pasted_values,
    read_lines,
    tolerated_failures,
    unbounded_jobs,
    unpinned_actions,
    violations,
    workflow_files,
)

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

BROKEN = [
    (f"checkout@{COMMIT} # v7.0.1", "checkout@v7", 11),
    ("    timeout-minutes: 10\n", "", 7),
    ("      - name: Test\n", "      - continue-on-error: true\n", 12),
    ('"$TAG"', '"${{ github.ref_name }}"', 14),
]
"""What to replace in the sound workflow, with what, and the line reported: once for each check."""

PATH = ".github/workflows/ci.yml"


def test_sound_workflows_pass(subject: Callable[..., Subject]) -> None:
    """A workflow and a composite action, which has steps and no jobs."""
    result = subject({PATH: SOUND, "setup/action.yml": ACTION}).passes(
        "test_workflows", "4 passed", args=("--rhiza-strict",)
    )
    assert "not checked" not in result, result


def test_a_broken_rule_names_the_line(subject: Callable[..., Subject]) -> None:
    """Each is broken in a file of its own, and only one check reports that."""
    names = [f".github/workflows/{number}.yml" for number in range(len(BROKEN))]
    files = {name: SOUND.replace(before, after) for name, (before, after, _) in zip(names, BROKEN, strict=True)}

    result = subject(files).fails("test_workflows", "4 failed")
    found = re.findall(r"test_workflows\.py:\d+: AssertionError: (\S+:\d+): ", result)
    assert found == [f"{name}:{line}" for name, (*_, line) in zip(names, BROKEN, strict=True)], result


def test_an_action_in_any_folder_is_judged(subject: Callable[..., Subject]) -> None:
    """A repository that publishes several has each in a folder of its own (#297)."""
    broken = ACTION.replace("echo hello", "echo ${{ github.head_ref }}\n    - uses: actions/checkout@v4")

    subject({PATH: SOUND, "setup/action.yml": broken}).fails(
        "test_workflows", "2 failed", "AssertionError: setup/action.yml:5: ", "AssertionError: setup/action.yml:6: "
    )


def test_files_from_the_template_are_left_out_and_counted(subject: Callable[..., Subject]) -> None:
    """The project cannot fix those, and has to see that they were not checked."""
    files = {
        PATH: SOUND.replace("    timeout-minutes: 10\n", ""),
        ".rhiza/template.lock": f"files:\n- {PATH}\nstrategy: merge\n",
    }
    some = subject({**files, ".github/workflows/own.yaml": SOUND})

    some.passes("test_workflows", "4 passed", "1 of 2 files not checked")
    subject(files).passes("test_workflows", "4 skipped", "every workflow comes from the rhiza template")


def test_which_actions_are_pinned() -> None:
    """A script that mentions ``uses:`` uses nothing."""
    unpinned = [
        "- uses: a/b@v1",
        "- uses: a/b@main # v1.0.0",
        f"- uses: a/b@{'a' * 39}",
        "- uses: docker://alpine:3",
        "- with: {a: b}\n  uses: a/b@v1",
    ]
    fine = [
        f"- uses: 'a/b@{COMMIT}'",
        f"- uses: docker://alpine@sha256:{'b' * 64}",
        "- uses: ./.github/actions/setup",
        "- uses:",
        "# - uses: a/b@v1",
        "- run: |\n    uses: a/b@v1",
    ]

    assert [step for step in [*unpinned, *fine] if unpinned_actions(step)] == unpinned


def test_which_failures_are_tolerated() -> None:
    """Only a step that may always fail."""
    always = ["true", "'True'", "true # for now"]
    values = [*always, "false", "${{ matrix.new }}"]

    assert [value for value in values if tolerated_failures(f"- run: a\n  continue-on-error: {value}\n")] == always


def test_which_values_come_from_outside() -> None:
    """However the script is written, and only in a script."""
    outside = [
        "- run: echo ${{ github.event.release.tag_name }}",
        "- run: |\n\n    # ${{ github.event.issue.title }}\n",
        "- run: >-\n    echo\n    ${{ inputs.name }}",
        "- run: echo a\n    ${{ github.ref }}",
        "- run: echo ${{ secrets.TOKEN }}",
        "- run: echo ${{ GITHUB.HEAD_REF }}",
        "- run: echo ${{ format('{0}', github.head_ref) }}",
        "- run: echo ${{ github.event.number }} ${{ inputs.name }}",
        "- run: echo ${{ vars.NAME }}",
    ]
    safe = [
        "- run: echo ${{ github.event.number }}-${{ github.event.pull_request.head.sha }}",
        "- run: echo ${{ github.event_name }} ${{ github.ref_type }} ${{ github.sha }}",
        "- run: echo ${{ matrix.python }} ${{ needs.inputs.result }}",
        "- run: echo a\n  env:\n    B: ${{ inputs.name }}",
        "- name: ${{ inputs.name }}\n  run: echo a",
        "- if: |\n    ${{ inputs.name }}\n  run: echo a",
        "- run: echo ${{ needs.a.outputs.ref }} ${{ steps.b.outputs.ref }}",
    ]

    assert [script for script in [*outside, *safe] if pasted_values(script)] == outside


def test_a_variable_pasted_into_a_script_is_found() -> None:
    """If its value comes from outside. Read by the shell, as ``$A``, it stays text (#289)."""
    title = "env:\n  A: ${{ github.event.pull_request.title }}\n"
    outside = [
        f"{title}jobs:\n- run: echo ${{{{ env.A }}}}",
        f"{title}jobs:\n- run: echo ${{{{ env['a'] }}}}",
        f"{title}jobs:\n- run: echo ${{{{ toJSON(env) }}}}",
        f"{title}jobs:\n- run: echo ${{{{ join(env.*) }}}}",
        f"{title}jobs:\n- env:\n    B: x-${{{{ env.A }}}}\n  run: echo ${{{{ env.B }}}}",
        "- run: echo ${{ env.A }}\n  env:\n    B: b\n    A: |\n      a\n      ${{ inputs.a }}",
        "env: {B: b, 'A': '${{ inputs.a }}'}\njobs:\n- run: echo ${{ env.A }}",
        "- {env: {A: '${{ inputs.a }}'}, run: 'echo ${{ env.A }}'}",
        "- env:\n    A: ${{ inputs.a }}\n- env:\n    A: a\n- run: echo ${{ env.A }}",
    ]
    safe = [
        f"{title}jobs:\n- run: echo $A",
        f"{title}jobs:\n- run: echo ${{{{ env.A == 'a' }}}} ${{{{ env.AB }}}} ${{{{ env.A-B }}}} ${{{{ my.env.A }}}}",
        "env:\n  A: a\n  B: ${{ inputs.a == 'a' }}\njobs:\n- run: echo ${{ env.A }} ${{ env.B }} ${{ toJSON(env) }}",
        "- env:\n    B: b\n  with:\n    A: ${{ inputs.a }}\n- run: echo ${{ env.A }}",
        "- run: |\n    env:\n      A: $A\n    echo ${{ env.A }}",
    ]

    assert [text for text in [*outside, *safe] if pasted_values(text)] == outside


def test_every_way_to_paste_a_value_is_found() -> None:
    """With the line the expression starts on. ``script:`` is code for one action alone."""
    script = (
        "- uses: actions/{}\n  with:\n    script: |\n      // ${{{{ inputs.a }}}}\n      log('${{{{ inputs.b }}}}')\n"
    )
    cases = [
        ("- run: echo ${{ github['head_ref'] }}", [1]),
        ("- run: echo ${{ inputs[ 'name' ] }}", [1]),
        ("- run: echo ${{ github['event']['number'] }}", []),
        ("- run: |\n    echo a\n\n    echo ${{\n      github.head_ref\n    }} ${{ inputs.a }}", [4, 6]),
        ("- run: |\n    echo ${{\n      github.ref == 'a' }}", []),
        ("- run: echo ${{\n- run: echo }} ${{ matrix.a }} inputs.a", []),
        (script.format("github-script@v8"), [4, 5]),
        ("- with:\n    script: log('${{ inputs.a }}')\n  uses: actions/github-script@v8", [2]),
        (script.format("other@v8"), []),
        (script.format("github-script@v8").replace("script:", "text:"), []),
        (f"- uses: actions/github-script@v8\n{script.format('other@v8')}", []),
        ("- run: |\n    echo\n  with:\n    script: |\n      ${{ inputs.a }}", []),
    ]

    for text, lines in cases:
        assert pasted_values(text) == lines, text


def test_a_comment_below_a_value_is_no_part_of_it() -> None:
    """Unless it is inside a block or an open quote, where GitHub fills in expressions too (#283)."""
    comment = "\n    # ${{ inputs.a }}"
    cases = [
        (f"- run: echo a{comment}", []),
        (f"- run: echo a{comment}\n    ${{{{ inputs.b }}}}", [3]),
        (f"- run: 'echo a'{comment}", []),
        (f'- run: "echo \\" a"{comment}', []),
        (f"- run: 'echo a{comment}'", [2]),
        (f"- run: 'it''s{comment}'", [2]),
        (f'- run: "echo \\" a{comment}"', [2]),
        (f"- run: |{comment}", [2]),
        (f"- run: >-{comment}", [2]),
    ]

    for text, lines in cases:
        assert pasted_values(text) == lines, text


def test_a_step_on_one_line_is_read() -> None:
    """Every key in it. What only looks like a key, in a text or a comment, is none (#283)."""
    commit = "a" * 40
    text = "\n".join(
        [
            "- {run: 'echo ${{ inputs.a }}'}",
            '- {"run":"echo ${{ inputs.a }}"}',
            "- {name: a, run: 'it''s ${{ inputs.a }}', shell: bash}",
            "- {uses: actions/github-script@v8, with: {script: 'log(${{ inputs.a }})'}}",
            "- {uses: a/b@v1}",
            f"- {{uses: a/b@{commit}}} # uses: a/b@v1",
            "- {name: 'uses: a/b@v1, run: ${{ inputs.a }}', run: echo, continue-on-error: true}",
            "- {run: echo, env: {A: '${{ inputs.a }}'}, args: ['uses: a/b@v1']}",
            "- {uses: a/b@v1, with: {script: '${{ inputs.a }}'}}",
            "- {}",
        ]
    )

    assert pasted_values(text) == [1, 2, 3, 4]
    assert unpinned_actions(text) == [4, 5, 9]
    assert tolerated_failures(text) == [7]
    assert violations(unpinned_actions, "- {uses: a/b@v1} # rhiza-allow: why") == []


def test_an_expression_that_only_compares_is_fine() -> None:
    """Its result is ``true``, ``false`` or a fixed text. Whatever can give the value itself is not."""
    outside = [
        "github.head_ref",
        "inputs.name || 'x'",
        "toJSON(github.event)",
        "inputs.dry_run && inputs.name",
        "github.ref == 'a' && github.ref_name || 'b'",
        "'a' || (inputs.name)",
        "(inputs.a || inputs.b) && (inputs.name || 'x')",
        "format('{0} == {1}', github.head_ref, 'a')",
        "fromJSON(inputs.list)[0]",
        "github.event.inputs[inputs.a == 'b' && 'c' || 'd']",
        "github.event.commits[0].message",
        "toJSON(inputs)",
        "toJSON(github)",
        "toJSON( GitHub )",
        "inputs[matrix.name]",
        "github[matrix.name]",
        "github[matrix.name].title",
        "join(github.*, ' ')",
        "join(inputs.*, ' ')",
    ]
    safe = [
        "github.ref == 'refs/heads/main'",
        "inputs.dry_run && '--dry-run' || ''",
        "!inputs.dry_run",
        "inputs.count >= 3 && 'many' || 'few'",
        "(github.ref == 'a' || inputs.b) && 'c' || 'd'",
        "startsWith(github.ref, 'refs/tags/') && contains(toJSON(github.event.commits), 'x')",
        "format('{0}', github.ref == 'a')",
        "'inputs.name || (github.ref'",
        "toJSON(inputs) == '{}'",
        "contains(toJSON(github), 'x')",
        "github.sha",
        "github.repository",
        "github['run_id']",
        "env.github",
        "steps.github.outputs.inputs",
        "matrix.github-token",
        "env[github.job]",
    ]

    found = [text for text in [*outside, *safe] if pasted_values(f"- run: echo ${{{{ {text} }}}}")]
    assert found == outside


def test_which_jobs_have_a_time_limit() -> None:
    """A second job, whose line is the one reported, and a setting after the jobs."""
    first = "jobs:\n  first:\n    timeout-minutes: 5\n    steps:\n      - run: a\n  second:\n"
    unbounded = [
        "    steps:\n      - run: a",
        "    steps:\n      - run: a\n        timeout-minutes: 5",
        "    # timeout-minutes: 5\n    steps:\n      - run: a",
    ]
    fine = [
        "    timeout-minutes: 5\n    steps:\n      - run: a",
        "    steps:\n    - run: a\n    timeout-minutes: ${{ matrix.limit }}",
        "    uses: ./.github/workflows/other.yml",
        "    runs-on: a",
    ]

    for job in [*unbounded, *fine]:
        assert unbounded_jobs(f"{first}{job}\nenv:\n  a:\n    steps: b\n") == ([6] if job in unbounded else []), job
    assert not any(unbounded_jobs(text) for text in ("", "jobs:\n", "jobs:\n  a:\n", ACTION))


def test_an_exception_needs_a_reason_and_the_right_place() -> None:
    """On the line or directly above it."""
    cases = [
        ("", "  # rhiza-allow: the service is often down", True),
        ("  # rhiza-allow: the service is often down\n", "", True),
        ("  # rhiza-allow: the service\n  # is often down\n", "", True),
        ("  # rhiza-allow: the shell\n  shell: bash\n", "", False),
        ("", "  # rhiza-allow:", False),
        ("  # the service is often down\n", "", False),
    ]

    for before, after, allowed in cases:
        text = f"- run: a\n{before}  continue-on-error: true{after}\n"
        assert bool(violations(tolerated_failures, text)) is not allowed, text


def test_a_line_that_is_no_key_is_still_read() -> None:
    """A list of plain values, and a quoted key."""
    assert [(line.key, line.value) for line in read_lines("'on':\n  - push\n")] == [("on", ""), ("", "")]


def test_every_place_for_a_workflow_is_searched(subject: Callable[..., Subject], tmp_path: Path) -> None:
    """Both endings, and an action in any folder, once each. Git knows which files are installed (#297)."""
    workflows = [".github/workflows/a.yml", ".github/workflows/action.yml", ".github/workflows/b.yaml"]
    actions = [".github/actions/c/d/action.yml", "action.yaml", "new/action.yml", "setup/action.yml"]
    others = [".github/dependabot.yml", ".github/actions/c/other.yml", ".venv/a/action.yml", "setup/my-action.yml"]
    files = dict.fromkeys([*workflows, *actions, *others], "a: b\n")
    repo = subject({**files, "gone/action.yml": "", "node_modules/a/action.yml": "", ".gitignore": "node_modules/\n"})
    repo.git("rm", "-q", "--cached", "new/action.yml")
    (repo.path / "gone" / "action.yml").unlink()
    plain = subject({**files, "node_modules/a/action.yml": ""}, git=False)

    def found(root: Path) -> list[str]:
        """Return what is found in a folder."""
        return [path.relative_to(root).as_posix() for path in workflow_files(root)]

    assert found(repo.path) == [*workflows, *actions]
    assert sorted(found(plain.path)) == sorted([*workflows, *actions, "node_modules/a/action.yml"])
    assert found(tmp_path) == []
