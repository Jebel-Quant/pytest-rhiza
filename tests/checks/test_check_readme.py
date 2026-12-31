"""Tests for ``checks/test_readme.py``, and for finding fences and a working bash."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from pytest_rhiza import _fences
from pytest_rhiza._fences import (
    SHELL_LABELS,
    bash_usable,
    classify_bash_blocks,
    find_fences,
    skip_reason,
    working_bash,
)

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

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
    result = subject({"README.md": SOUND}).run("test_readme", env=LEGACY_LOCALE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"{3 if bash_usable() else 2} passed" in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("files", "said"),
    [
        ({"README.md": "   \n\n"}, "README.md is empty"),
        ({"other.md": "# Not the readme\n"}, "README.md not found at project root"),
    ],
)
def test_a_readme_that_says_nothing_is_reported(
    subject: Callable[..., Subject], files: dict[str, str], said: str
) -> None:
    """Empty or missing."""
    result = subject(files).run("test_readme")

    assert result.returncode != 0
    assert said in result.stdout, result.stdout


class TestShell:
    """``bash -n`` on every shell fence."""

    def test_a_syntax_error_beside_a_printed_marker_is_reported(self, subject: Callable[..., Subject]) -> None:
        """Printing a tree's character does not make the fence a tree (#167)."""
        if not bash_usable():
            pytest.skip("no working `bash -n` on this platform")

        result = subject({"README.md": '# Demo\n\n```bash\necho "│"\nif then fi\n```\n'}).run("test_readme")

        assert result.returncode != 0
        assert "Bash block 0 has syntax errors" in result.stdout, result.stdout

    def test_without_bash_the_check_skips_and_says_so(self, subject: Callable[..., Subject], tmp_path: Path) -> None:
        """Rather than finding errors that are not there (#45). An empty PATH works on every platform."""
        repo = subject({"README.md": "# Demo\n\n```bash\nmake install\n```\n"})

        result = repo.run("test_readme", env={"PATH": str(tmp_path)})

        assert result.returncode == 0, result.stdout + result.stderr
        assert "no working `bash -n` on this platform" in result.stdout, result.stdout
        assert "1 skipped" in result.stdout, result.stdout

    def test_the_bash_beside_git_is_used_when_only_git_is_on_the_path(
        self, subject: Callable[..., Subject], tmp_path: Path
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
        repo = subject({"README.md": "# Demo\n\n```bash\nif true; then\n```\n"})

        result = repo.run("test_readme", args=("--rhiza-strict",), env={"PATH": str(installed / "cmd")})

        assert result.returncode != 0
        assert "no working `bash -n`" not in result.stdout, result.stdout
        assert "Bash block 0 has syntax errors" in result.stdout, result.stdout
        assert "saying nothing" not in result.stdout, "bash gave a reason, and it was left out"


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

    def test_a_fence_left_open_ends_with_what_holds_it(self) -> None:
        """The document, or the list item."""
        for doc in ("```bash\nls", "> - ```bash\n>   ls\n> ```text\n"):
            assert [fence.body for fence in find_fences(doc, SHELL_LABELS)] == ["ls\n"], doc

    def test_what_is_not_a_shell_fence_is_left_alone(self) -> None:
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

    def test_only_a_line_of_the_marker_alone_closes_a_fence(self) -> None:
        """Fewer characters, the other character, or text after them are all body (#182), whatever the label."""
        doc = "````bash\n```\n~~~~\n```` x\n````\nafter\n"
        assert [fence.body for fence in find_fences(doc, SHELL_LABELS)] == ["```\n~~~~\n```` x\n"]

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

    def test_a_bash_that_does_not_work_is_not_usable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """It fails in silence, never comes back (#44), or is missing. Faked, since no machine has all three."""

        def _run(*_args: object, **_kwargs: object) -> object:
            """Stand in for the probe's child process."""
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        monkeypatch.setattr(_fences.subprocess, "run", _run)
        outcomes = (subprocess.CompletedProcess([], 1, "", ""), subprocess.TimeoutExpired("bash", 1), OSError())
        for outcome in outcomes:
            working_bash.cache_clear()
            assert bash_usable() is False, outcome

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

    def test_it_is_used_when_the_one_on_the_path_does_not_work(
        self, installed: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """From either place Git may be started from."""
        bash = str(installed / "bin" / "bash.exe")
        self._only_works(monkeypatch, bash)
        for git in ("cmd/git.exe", "mingw64/bin/git.exe"):
            monkeypatch.setattr(_fences, "GIT", str(installed / git))
            working_bash.cache_clear()

            assert working_bash() == bash, git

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
