"""Tests for ``checks/test_readme_validation.py``, and for turning ``pycon`` fences into one doctest."""

from __future__ import annotations

import doctest
import json
from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest

from pytest_rhiza._fences import (
    PyconFence,
    TranscriptError,
    classify_pycon_blocks,
    pycon_doctest,
)

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

from test_check_readme import LEGACY_LOCALE

SOUND = """\
# Demo

A fence in a list, with a character the locale may not have (#160).

- item

  ```python
  if True:
      print("a \\u2192 b")
  ```

Its output:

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
    result = subject({"README.md": SOUND, "data.txt": "from the repository\n"}).run(
        "test_readme_validation", env=LEGACY_LOCALE
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "4 passed" in result.stdout, result.stdout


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
