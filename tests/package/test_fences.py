"""Tests for the shared fence parsing.

They call the helpers directly, so a new way to write a fence costs no pytest process.
"""

from __future__ import annotations

import doctest
import json
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from pytest_rhiza import _fences
from pytest_rhiza._fences import (
    SHELL_LABELS,
    PyconFence,
    TranscriptError,
    bash_usable,
    classify_bash_blocks,
    classify_pycon_blocks,
    find_fences,
    pycon_doctest,
    skip_reason,
    working_bash,
)


def test_why_a_shell_fence_is_not_parsed() -> None:
    """The author's flag is reported first, then what the fence looks like."""
    tree = "src/\n├── demo\n│   └── inner\n└── other"
    assert skip_reason(" other-flag", "make test") is None
    assert skip_reason(" +RHIZA_SKIP other-flag", tree) == "+RHIZA_SKIP flag"
    for code in (tree, "  a\n  └── b", "a\n│ b"):
        assert skip_reason("", code) == "directory tree representation"
    for code in ("# one\n# two\n\n", "\n  \n", ""):
        assert skip_reason("", code) == "only comments"


def test_a_fence_with_a_command_is_parsed() -> None:
    """Also one that prints a tree's character (#167), or has a comment beside the command."""
    for code in ('echo "│"\nmake test', 'echo "├── demo"', "make test  # runs the suite", "# explain\nmake test"):
        assert skip_reason("", code) is None


class TestFindFences:
    """Every way Markdown lets a fence be written is found by the one parser (#175, #182, #194, #202)."""

    def test_every_spelling_is_found(self) -> None:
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

    @pytest.mark.parametrize("doc", ["```bash\nls", "> - ```bash\n>   ls\n> ```text\n"])
    def test_a_fence_left_open_ends_with_what_holds_it(self, doc: str) -> None:
        """The document, or the list item."""
        assert [fence.body for fence in find_fences(doc, SHELL_LABELS)] == ["ls\n"]

    @pytest.mark.parametrize(
        "doc",
        [
            "Write ```bash in prose, or ` ```sh `.\n",
            "```bash` is inline code\nls\n```\n",
            "``bash\nls\n``\n",
            "```bashrc\nls\n```\n\n```shell-session\n$ ls\n```\n\n```python\nls\n```\n",
            "````markdown\n```bash\nls\n```\n````\n",
            "    ```bash\n    ls\n    ```\n\n- Text:\n\n      ```bash\n      ls\n      ```\n",
            "-     ```bash\n",
            "<!--\n```bash\nls\n```\n-->\n",
            "- <!-- a\n  ```bash\n  ls\n  ```\n",
        ],
    )
    def test_what_is_not_a_shell_fence_is_left_alone(self, doc: str) -> None:
        """A mention, another label, or a fence shown inside another one."""
        assert list(find_fences(doc, SHELL_LABELS)) == []

    def test_only_a_line_of_the_marker_alone_closes_a_fence(self) -> None:
        """Fewer characters, the other character, or text after them are all body (#182)."""
        doc = "````bash\n```\n~~~~\n```` x\n````\nafter\n"
        assert [fence.body for fence in find_fences(doc, SHELL_LABELS)] == ["```\n~~~~\n```` x\n"]

    def test_a_fence_after_an_unwanted_one_is_still_found(self) -> None:
        """A fence with another label is read past, not into."""
        doc = "```text\n~~~bash\n```\n\n```sh\nls\n```\n"
        assert [(fence.body, fence.line) for fence in find_fences(doc, SHELL_LABELS)] == [("ls\n", 5)]


def test_shell_fences_are_numbered_as_a_reader_counts_them() -> None:
    """Those that are not parsed count too, with every label (#175)."""
    doc = "```bash +RHIZA_SKIP\na\n```\n```sh\n# b\n```\n```python\nc\n```\n```shell\nd\ne\n```\n"

    assert classify_bash_blocks(doc) == [
        (0, "a\n", "+RHIZA_SKIP flag"),
        (1, "# b\n", "only comments"),
        (2, "d\ne\n", None),
    ]


class TestClassifyPyconBlocks:
    """The ``pycon`` fences, which hold the README's runnable examples."""

    def test_the_line_is_where_the_body_starts(self) -> None:
        """Counted from zero, and skipped fences are numbered too."""
        doc = "Use ` ```pycon `.\n\n```pycon +RHIZA_SKIP\n>>> no()\n```\n```python\n1\n```\n```pycon\n>>> 1\n1\n```\n"

        fences = classify_pycon_blocks(doc)

        assert fences == [PyconFence(0, 3, ">>> no()\n", True), PyconFence(1, 9, ">>> 1\n1\n", False)]
        assert doc.splitlines()[9] == ">>> 1"
        # The check sends them to its child process as JSON.
        assert [PyconFence(*row) for row in json.loads(json.dumps(fences))] == fences

    def test_an_indented_fence_inside_a_list_item_is_collected(self) -> None:
        """Without the indentation of the list."""
        [fence] = classify_pycon_blocks("- step one:\n\n  ```pycon\n  >>> 1 + 1\n  2\n  ```\n")
        test = pycon_doctest([fence], "README.md", {})
        assert [(e.source, e.want) for e in test.examples] == [("1 + 1\n", "2\n")]


class TestPyconDoctest:
    """All fences become one doctest."""

    def test_fences_share_one_namespace(self) -> None:
        """Each keeps its line, ends its last output, and a skipped one is not even parsed."""
        first, skipped = "```pycon\n>>> x = 21\n>>> x\n21\n```\n", "```pycon +RHIZA_SKIP\n>>>no\n```\n"
        doc = f"# T\n\n{first}{skipped}```pycon\n>>> x * 2\n4...\n```\n"

        test = pycon_doctest(classify_pycon_blocks(doc), "README.md", {})
        run = doctest.DocTestRunner(verbose=False, optionflags=doctest.ELLIPSIS).run(test, out=lambda _text: None)

        assert (test.filename, test.lineno) == ("README.md", 0)
        lines = doc.splitlines()
        assert [(lines[e.lineno], e.want) for e in test.examples] == [
            (">>> x = 21", ""),
            (">>> x", "21\n"),
            (">>> x * 2", "4...\n"),
        ]
        assert run == doctest.TestResults(failed=0, attempted=3)

    def test_a_malformed_prompt_names_fence_and_line(self) -> None:
        """As a ``ValueError``, which doctest raises itself."""
        doc = "# T\n\n```pycon\n>>> 1\n1\n>>>2\n```\n"
        with pytest.raises(ValueError, match=r"^pycon fence 0 \(README\.md line 6\): .*lacks blank after >>>"):
            pycon_doctest(classify_pycon_blocks(doc), "README.md", {})

    def test_an_unrecognised_parse_message_points_at_the_fence_start(self) -> None:
        """In case doctest rewords its own."""
        error = TranscriptError(PyconFence(3, 10, "", False), "README.md", ValueError("reworded"))
        assert str(error) == "pycon fence 3 (README.md line 11): reworded"


class TestBashUsable:
    """On Windows ``bash`` may be a stub that fails without a word, as if every fence were wrong."""

    @pytest.fixture(autouse=True)
    def _forget_the_answer(self, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
        """Leave no answer of a faked bash behind, and find none beside git."""
        monkeypatch.setattr(_fences, "GIT", "no-git-anywhere")
        working_bash.cache_clear()
        yield
        working_bash.cache_clear()

    def test_agrees_with_the_real_interpreter(self) -> None:
        """Whatever that is on this machine."""
        try:
            direct = subprocess.run([_fences.BASH, "-n"], input=":\n", capture_output=True, encoding="utf-8")
        except OSError:
            expected = False
        else:
            expected = direct.returncode == 0

        assert bash_usable() is expected

    @pytest.mark.parametrize(
        "outcome",
        [subprocess.CompletedProcess([], 1, "", ""), subprocess.TimeoutExpired("bash", 1), OSError("no such file")],
        ids=["silent", "hangs", "missing"],
    )
    def test_a_bash_that_does_not_work_is_not_usable(self, monkeypatch: pytest.MonkeyPatch, outcome: object) -> None:
        """Nor one that never comes back (#44). Faked, since no machine has all three."""

        def _run(*_args: object, **_kwargs: object) -> object:
            """Stand in for the probe's child process."""
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        monkeypatch.setattr(_fences.subprocess, "run", _run)

        assert bash_usable() is False

    def test_the_answer_is_kept(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Every fence would ask again otherwise."""
        monkeypatch.setattr(
            _fences.subprocess, "run", lambda *_args, **_kwargs: subprocess.CompletedProcess([], 0, "", "")
        )
        assert bash_usable() is True

        monkeypatch.setattr(_fences.subprocess, "run", None)
        assert bash_usable() is True


class TestGitBash:
    """Git for Windows ships a bash that is usually not on the PATH (#218).

    The layout is recreated with empty files and the child process is faked, so the choice
    is tested on every platform. ``test_check_readme.py`` runs the check for real.
    """

    @pytest.fixture
    def installed(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
        """Lay out ``<Git>``, put its ``cmd`` git in use, and forget the cached answer around it."""
        for name in ("cmd/git.exe", "bin/bash.exe", "mingw64/bin/git.exe"):
            (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / name).touch()
        monkeypatch.setattr(_fences, "BASH", "path-bash")
        monkeypatch.setattr(_fences, "GIT", str(tmp_path / "cmd" / "git.exe"))
        working_bash.cache_clear()
        yield tmp_path
        working_bash.cache_clear()

    @staticmethod
    def _only_works(monkeypatch: pytest.MonkeyPatch, *working: str) -> None:
        """Let just these commands parse the probe; any other exits non-zero in silence."""

        def _run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            """Stand in for the probe's child process."""
            return subprocess.CompletedProcess(command, 0 if command[0] in working else 1, stdout="", stderr="")

        monkeypatch.setattr(_fences.subprocess, "run", _run)

    @pytest.mark.parametrize("git", ["cmd/git.exe", "mingw64/bin/git.exe"])
    def test_it_is_used_when_the_one_on_the_path_does_not_work(
        self, installed: Path, monkeypatch: pytest.MonkeyPatch, git: str
    ) -> None:
        """From either place Git may be started from."""
        bash = str(installed / "bin" / "bash.exe")
        monkeypatch.setattr(_fences, "GIT", str(installed / git))
        self._only_works(monkeypatch, bash)

        assert working_bash() == bash

    def test_a_working_one_on_the_path_is_preferred(self, installed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """The PATH is the user's choice (#143)."""
        self._only_works(monkeypatch, "path-bash", str(installed / "bin" / "bash.exe"))

        assert working_bash() == "path-bash"

    def test_neither_working_is_no_bash(self, installed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Whether Git's own is broken or missing."""
        self._only_works(monkeypatch)
        assert working_bash() is None

        (installed / "bin" / "bash.exe").unlink()
        working_bash.cache_clear()
        assert working_bash() is None
