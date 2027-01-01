"""Tests for ``checks/test_readme.py``, and for finding fences and a working bash."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from conftest import Subject

from pytest_rhiza import _fences
from pytest_rhiza._fences import (
    SHELL_LABELS,
    PyconFence,
    bash_usable,
    classify_bash_blocks,
    find_fences,
    pycon_doctest,
    skip_reason,
    working_bash,
)

# On POSIX this forces ASCII. Windows ignores the first and uses its own code page.
LEGACY_LOCALE = {"LC_ALL": "C", "PYTHONCOERCECLOCALE": "0", "PYTHONUTF8": "0"}

SOUND = """\
# Demo

Shell that is passed over: skipped, a directory tree, and only comments.

```bash +RHIZA_SKIP
if then fi done esac
```

```bash
src/
├── demo
└── other (
```

```bash
# install the project (
```

Shell that parses, with a character the locale may not have (#160).

~~~bash
echo "a → b"
~~~

Text, not fences (#202).

    ```bash
    if then (
    ```

<!--
```bash
if then (
```
-->

- A fence left open in a list.

  ```bash
  ls

Prose with an (odd paren.
"""


def test_a_sound_readme_passes(subject: Callable[..., Subject]) -> None:
    """Whatever the platform's encoding is (#160)."""
    subject({"README.md": SOUND}).passes("test_readme", f"{3 if bash_usable() else 2} passed", env=LEGACY_LOCALE)


def test_a_readme_that_says_nothing_is_reported(subject: Callable[..., Subject]) -> None:
    """Empty or missing."""
    subject({"README.md": "   \n\n"}).fails("test_readme", "README.md is empty")
    subject({"other.md": "# Not the readme\n"}).fails("test_readme", "README.md not found at project root")


def test_a_syntax_error_beside_a_printed_marker_is_reported(subject: Callable[..., Subject]) -> None:
    """Printing a tree's character does not make the fence a tree (#167)."""
    if not bash_usable():
        pytest.skip("no working `bash -n` on this platform")

    subject({"README.md": '# Demo\n\n```bash\necho "│"\nif then fi\n```\n'}).fails(
        "test_readme", "Bash block 0 has syntax errors"
    )


def test_without_bash_the_check_skips_and_says_so(subject: Callable[..., Subject], tmp_path: Path) -> None:
    """Rather than finding errors that are not there (#45). An empty PATH works on every platform."""
    subject({"README.md": "# Demo\n\n```bash\nmake install\n```\n"}).passes(
        "test_readme", "no working `bash -n` on this platform", "1 skipped", env={"PATH": str(tmp_path)}
    )


def test_the_bash_beside_git_is_used_when_only_git_is_on_the_path(
    subject: Callable[..., Subject], tmp_path: Path
) -> None:
    """As Git for Windows leaves it (#218). Elsewhere its folders are recreated around the system's bash."""
    if sys.platform == "win32":
        found = shutil.which("git")
        assert found is not None
        installed = next(folder for folder in Path(found).parents if (folder / "cmd" / "git.exe").is_file())
    else:
        bash = shutil.which("bash")
        if bash is None:
            pytest.skip("no bash on this machine to put beside git")
        installed = tmp_path / "Git"
        (installed / "cmd").mkdir(parents=True)
        (installed / "bin").mkdir()
        (installed / "cmd" / "git").symlink_to(sys.executable)
        (installed / "bin" / "bash.exe").symlink_to(bash)
    result = subject({"README.md": "# Demo\n\n```bash\nif true; then\n```\n"}).fails(
        "test_readme",
        "Bash block 0 has syntax errors",
        args=("--rhiza-strict",),
        env={"PATH": str(installed / "cmd")},
    )
    assert "no working `bash -n`" not in result, result
    assert "saying nothing" not in result, "bash gave a reason, and it was left out"


def test_why_a_shell_fence_is_not_parsed() -> None:
    """The author's flag is reported first, then what the fence looks like."""
    tree = "src/\n├── demo\n│   └── inner\n└── other"
    assert skip_reason(" other-flag", "make test") is None
    assert skip_reason(" +RHIZA_SKIP other-flag", tree) == "+RHIZA_SKIP flag"
    for code in (tree, "  a\n  └── b", "a\n│ b"):
        assert skip_reason("", code) == "directory tree representation"
    for code in ("# one\n# two\n\n", "\n  \n", ""):
        assert skip_reason("", code) == "only comments"
    # Printing a tree's character does not make a tree (#167), nor a comment beside a command a comment.
    for code in ('echo "│"\nmake test', 'echo "├── demo"', "make test  # runs the suite", "# explain\nmake test"):
        assert skip_reason("", code) is None


def test_every_spelling_is_found() -> None:
    """All in one document, and each with its own body, so a missing one is named."""
    spellings = [
        "```bash\nls\n```",
        "``` bash\nls\n```",
        "```Bash\nls\n```",
        "```bash title=x\nls\n```",
        "```bash{.numbered}\nls\n```",
        "````bash\nls\n````",
        "```bash\nls\n`````",
        "~~~ bash\nls\n~~~",
        "  ```bash\n  ls\n  ```",
        "<!-- a comment -->\n```bash\nls\n```",
        "- ```bash\n  ls\n  ```",
        "- ```bash\n  ls\nprose",
        "-\t```bash\n\tls\n\t```",
        "text\n-\t```bash\n\tls",
        "-\n  ```bash\n  ls\n  ```",
        "- item\n\n  1. nested\n\n     ```bash\n     ls\n     ```",
        "- a paragraph\ngoing on\n  ```bash\n  ls\n  ```",
        "10. a paragraph\ngoing on\n    ```bash\n    ls\n    ```",
        "1. ```bash\n   ls\n   ```",
        "> ```bash\n> ls\n> ```",
        "> ```bash\n> ls",
    ]
    doc = "\n\nText.\n\n".join(text.replace("ls", f"ls {number}") for number, text in enumerate(spellings))

    found = [fence.body.strip() for fence in find_fences(doc, SHELL_LABELS)]

    assert found == [f"ls {number}" for number in range(len(spellings))]


def test_what_is_not_a_shell_fence_is_left_alone() -> None:
    """A mention, another label, or a fence shown inside another one."""
    docs = [
        "Write ```bash in prose, or ` ```sh `.\n",
        "```bash` is inline code\nls\n```\n",
        "``bash\nls\n``\n",
        "```bashrc\nls\n```\n\n```shell-session\n$ ls\n```\n\n```python\nls\n```\n",
        "````markdown\n```bash\nls\n```\n````\n",
        "    ```bash\n    ls\n    ```\n\n- Text:\n\n      ```bash\n      ls\n      ```\n",
        "-     ```bash\n",
        "<!--\n```bash\nls\n```\n-->\n",
        "- <!-- a\n  ```bash\n  ls\n  ```\n",
    ]

    assert [doc for doc in docs if list(find_fences(doc, SHELL_LABELS))] == []


def test_only_a_line_of_the_marker_alone_closes_a_fence() -> None:
    """Fewer characters, the other character, or text after them are all body (#182), whatever the label."""
    doc = "````bash\n```\n~~~~\n```` x\n````\nafter\n"
    assert [fence.body for fence in find_fences(doc, SHELL_LABELS)] == ["```\n~~~~\n```` x\n"]

    doc = "```text\n~~~bash\n```\n\n```sh\nls\n```\n"
    assert [(fence.body, fence.line) for fence in find_fences(doc, SHELL_LABELS)] == [("ls\n", 5)]

    # One left open ends with what holds it: the document, or the list item.
    for doc in ("```bash\nls", "> - ```bash\n>   ls\n> ```text\n"):
        assert [fence.body for fence in find_fences(doc, SHELL_LABELS)] == ["ls\n"], doc


def test_shell_fences_are_numbered_as_a_reader_counts_them() -> None:
    """Those that are not parsed count too, with every label (#175)."""
    doc = "```bash +RHIZA_SKIP\na\n```\n```sh\n# b\n```\n```python\nc\n```\n```shell\nd\ne\n```\n"

    assert classify_bash_blocks(doc) == [
        (0, "a\n", "+RHIZA_SKIP flag"),
        (1, "# b\n", "only comments"),
        (2, "d\ne\n", None),
    ]


@pytest.fixture
def git_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Lay out Git for Windows, whose bash is usually not on the PATH (#218), and leave no cached answer."""
    for name in ("cmd/git.exe", "bin/bash.exe", "mingw64/bin/git.exe"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).touch()
    monkeypatch.setattr(_fences, "BASH", "path-bash")
    working_bash.cache_clear()
    yield tmp_path
    working_bash.cache_clear()


def _answers(monkeypatch: pytest.MonkeyPatch, outcomes: dict[str, int | Exception]) -> None:
    """Fake the child process, since no machine has every kind of bash. One not named fails in silence."""

    def _run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        """Stand in for the probe's child process."""
        outcome = outcomes.get(command[0], 1)
        if isinstance(outcome, Exception):
            raise outcome
        return subprocess.CompletedProcess(command, outcome, stdout="", stderr="")

    monkeypatch.setattr(_fences.subprocess, "run", _run)
    working_bash.cache_clear()


def test_the_first_bash_that_works_is_used(git_folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The one on the PATH is the user's choice (#143). Git may be started from either place."""
    beside = str(git_folder / "bin" / "bash.exe")
    for git, outcomes, used in (
        ("cmd/git.exe", {"path-bash": 0, beside: 0}, "path-bash"),
        ("cmd/git.exe", {beside: 0}, beside),
        ("mingw64/bin/git.exe", {beside: 0}, beside),
        # A stub that fails without a word, one that never comes back (#44), and none.
        ("cmd/git.exe", {}, None),
        ("cmd/git.exe", {"path-bash": subprocess.TimeoutExpired("bash", 1)}, None),
        ("cmd/git.exe", {"path-bash": OSError()}, None),
    ):
        monkeypatch.setattr(_fences, "GIT", str(git_folder / git))
        _answers(monkeypatch, outcomes)
        assert (working_bash(), bash_usable()) == (used, used is not None), outcomes

    (git_folder / "bin" / "bash.exe").unlink()
    _answers(monkeypatch, {beside: 0})
    assert working_bash() is None


def test_the_answer_about_bash_is_kept(git_folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every fence would ask again otherwise."""
    _answers(monkeypatch, {"path-bash": 0})
    assert bash_usable() is True

    monkeypatch.setattr(_fences.subprocess, "run", None)
    assert bash_usable() is True


def test_pycon_doctest_omits_skipped_fences_from_docstring() -> None:
    """Skipped fences neither produce examples nor appear in the assembled docstring."""
    kept = PyconFence(0, 1, ">>> 1 + 1\n2", skipped=False)
    omitted = PyconFence(1, 5, ">>> broken", skipped=True)

    doc = pycon_doctest([kept, omitted], "README.md", {})

    assert len(doc.examples) == 1
    assert doc.docstring == ">>> 1 + 1\n2"
