"""Tests for ``checks/test_readme.py`` and ``checks/test_readme_validation.py``.

How a fence may be written is tested in ``tests/package/test_fences.py``.
"""

from __future__ import annotations

import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from pytest_rhiza._fences import bash_usable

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

- A fence in a list, and one left open there.

  ```python
  if True:
      print("a \\u2192 b")
  ```

- ```bash
  ls

Prose with an (odd paren.

```result
a → b
```

One doctest, run in the repository, with names that carry over and ELLIPSIS on (#182).

```pycon
>>> from pathlib import Path
>>> arrow = "→"
>>> object()
<object object at 0x...>
```

~~~pycon +RHIZA_SKIP
>>>arrow = this cannot even be parsed
~~~

~~~pycon
>>> for word in [arrow, Path("data.txt").read_text().strip(), __name__]:
...     print(word)
→
from the repository
__main__
~~~

Skipped sketches need not be valid, and their output is skipped with them (#194, #225).

~~~python +RHIZA_SKIP
def sketch(...:
~~~

```result +RHIZA_SKIP
1
```
"""


def test_a_sound_readme_passes(subject: Callable[..., Subject]) -> None:
    """Whatever the platform's encoding is (#160)."""
    repo = subject({"README.md": SOUND, "data.txt": "from the repository\n"})

    result = repo.run("test_readme", "test_readme_validation", env=LEGACY_LOCALE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"{7 if bash_usable() else 6} passed" in result.stdout, result.stdout


def test_a_script_may_contain_what_the_locale_cannot_encode(subject: Callable[..., Subject]) -> None:
    """It travels as an argument, which an ASCII locale cannot carry at all, so this keeps the platform's (#160)."""
    repo = subject({"README.md": '# Demo\n\n```python\nprint("a → b")\n```\n\n```result\na → b\n```\n'})

    result = repo.run("test_readme_validation", env={"PYTHONUTF8": "0"})

    assert result.returncode == 0, result.stdout + result.stderr


def test_a_readme_without_examples_passes(subject: Callable[..., Subject]) -> None:
    """Without a skip, which a no-skip gate would fail."""
    result = subject({"README.md": "# Demo\n\nProse only.\n"}).run("test_readme_validation")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "4 passed" in result.stdout, result.stdout
    assert "skipped" not in result.stdout, result.stdout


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


class TestPython:
    """``pycon`` fences run as one doctest, and ``python`` fences as one script."""

    @pytest.mark.parametrize(
        ("fences", "said"),
        [
            (
                "~~~ pycon\n>>> 1 + 1\n3\n~~~\n\n``` python\nraise SystemExit(3)\n```\n",
                ["README pycon fences failed as a doctest", "README code exited with 3"],
            ),
            (
                "```pycon\n1 + 1\n3\n```\n\n~~~python\nx = (\n~~~\n",
                ["pycon fence 0 (README.md line 4): no line starts with `>>>`", "Code block 0 has syntax error"],
            ),
            (
                "```pycon\n>>> def broken(:\n```\n\n~~~python\nprint(1)\n~~~\n\n~~~result\n2\n~~~\n",
                ["README.md line 4 (pycon example) has syntax error", "README output does not match"],
            ),
        ],
        ids=["output-and-exit", "no-prompt-and-syntax", "syntax-and-output"],
    )
    def test_a_wrong_example_is_reported(self, subject: Callable[..., Subject], fences: str, said: list[str]) -> None:
        """However its fence is written (#182, #194)."""
        result = subject({"README.md": f"# Demo\n\n{fences}"}).run("test_readme_validation")

        assert result.returncode != 0
        assert all(text in result.stdout for text in said), result.stdout

    @pytest.mark.parametrize(
        ("body", "failed", "said"),
        [
            (
                ">>> x = 2\n>>> x * 21\n41",
                1,
                ['File "README.md", line 5, in README.md', "x * 21", "Expected:", "41", "Got:", "42"],
            ),
            # Without a report, the error of the run that died (#216).
            (">>> import os\n>>> _ = os.write(2, b'gone' + b' early'); os._exit(3)", 1, ["gone early"]),
            (">>> 1\n1\n>>>2", 2, []),
        ],
        ids=["doctest-reports", "runner-dies", "malformed-prompt"],
    )
    def test_the_failure_says_what_is_wrong(
        self, subject: Callable[..., Subject], body: str, failed: int, said: list[str]
    ) -> None:
        """Each as a line of its own, since pytest also prints the child process's repr."""
        repo = subject({"README.md": f"# Demo\n\n```pycon\n{body}\n```\n"})

        result = repo.run("test_readme_validation", args=("--tb=long",))

        assert f"{failed} failed" in result.stdout, result.stdout
        shown = [line.removeprefix("E").strip() for line in result.stdout.splitlines()]
        assert set(said) <= set(shown), result.stdout
        located = "not a valid doctest transcript: pycon fence 0 (README.md line 6)"
        assert (located in result.stdout) is (failed == 2), result.stdout

    def test_a_script_with_the_wrong_output_is_shown_as_a_diff(self, subject: Callable[..., Subject]) -> None:
        """All fences run as one script, so the diff is what finds the wrong one (#46)."""
        pairs = "".join(
            f'```python\nprint("{word}")\n```\n\n```result\n{shown}\n```\n\n'
            for word, shown in [("first", "first"), ("second", "SECOND")]
        )
        repo = subject({"README.md": f"# Demo\n\n```pycon\n>>> 6 * 7\n42\n```\n\n{pairs}"})

        result = repo.run("test_readme_validation", args=("--tb=long",))

        assert "1 failed, 3 passed" in result.stdout, result.stdout
        for said in ("2 python fence(s)", "2 ```result``` fence(s)", "-SECOND", "+second"):
            assert said in result.stdout, result.stdout

    def test_an_example_that_never_ends_is_killed(self, subject: Callable[..., Subject]) -> None:
        """And the message says how to leave it out (#44)."""
        sleeps = "```python\nimport time\n\ntime.sleep(60)\n```\n\n```pycon\n>>> import time\n>>> time.sleep(60)\n```\n"

        result = subject({"README.md": f"# Demo\n\n{sleeps}"}).run(
            "test_readme_validation", env={"RHIZA_EXECUTE_TIMEOUT": "2"}
        )

        assert "2 failed" in result.stdout, result.stdout
        assert "Killed after 2s" in result.stdout, result.stdout
        assert all(f"```{label} +RHIZA_SKIP```" in result.stdout for label in ("python", "pycon")), result.stdout
