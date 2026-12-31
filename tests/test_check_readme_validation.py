"""Tests for ``checks/test_readme_validation.py``, and for turning ``pycon`` fences into one doctest."""

from __future__ import annotations

import doctest
import json
from collections.abc import Callable

import pytest
from conftest import Subject
from test_check_readme import LEGACY_LOCALE

from pytest_rhiza._fences import (
    PyconFence,
    TranscriptError,
    classify_pycon_blocks,
    pycon_doctest,
)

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
    subject({"README.md": SOUND, "data.txt": "from the repository\n"}).passes(
        "test_readme_validation", "4 passed", env=LEGACY_LOCALE
    )


def test_a_script_may_contain_what_the_locale_cannot_encode(subject: Callable[..., Subject]) -> None:
    """It travels as an argument, which an ASCII locale cannot carry at all, so this keeps the platform's (#160)."""
    subject({"README.md": '# Demo\n\n```python\nprint("a → b")\n```\n\n```result\na → b\n```\n'}).passes(
        "test_readme_validation", env={"PYTHONUTF8": "0"}
    )


def test_a_readme_without_examples_passes(subject: Callable[..., Subject]) -> None:
    """Without a skip, which a no-skip gate would fail."""
    result = subject({"README.md": "# Demo\n\nProse only.\n"}).passes("test_readme_validation", "4 passed")
    assert "skipped" not in result, result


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
def test_a_wrong_example_is_reported(subject: Callable[..., Subject], fences: str, said: list[str]) -> None:
    """However its fence is written (#182, #194)."""
    subject({"README.md": f"# Demo\n\n{fences}"}).fails("test_readme_validation", *said)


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
    subject: Callable[..., Subject], body: str, failed: int, said: list[str]
) -> None:
    """Each as a line of its own, since pytest also prints the child process's repr."""
    result = subject({"README.md": f"# Demo\n\n```pycon\n{body}\n```\n"}).fails(
        "test_readme_validation", f"{failed} failed", args=("--tb=long",)
    )
    shown = [line.removeprefix("E").strip() for line in result.splitlines()]
    assert set(said) <= set(shown), result
    located = "not a valid doctest transcript: pycon fence 0 (README.md line 6)"
    assert (located in result) is (failed == 2), result


def test_a_script_with_the_wrong_output_is_shown_as_a_diff(subject: Callable[..., Subject]) -> None:
    """All fences run as one script, so the diff is what finds the wrong one (#46)."""
    pairs = "".join(
        f'```python\nprint("{word}")\n```\n\n```result\n{shown}\n```\n\n'
        for word, shown in [("first", "first"), ("second", "SECOND")]
    )
    subject({"README.md": f"# Demo\n\n```pycon\n>>> 6 * 7\n42\n```\n\n{pairs}"}).fails(
        "test_readme_validation",
        *("1 failed, 3 passed", "2 python fence(s)", "2 ```result``` fence(s)", "-SECOND", "+second"),
        args=("--tb=long",),
    )


def test_an_example_that_never_ends_is_killed(subject: Callable[..., Subject]) -> None:
    """And the message says how to leave it out (#44)."""
    sleeps = "```python\nimport time\n\ntime.sleep(60)\n```\n\n```pycon\n>>> import time\n>>> time.sleep(60)\n```\n"

    hints = [f"```{label} +RHIZA_SKIP```" for label in ("python", "pycon")]

    subject({"README.md": f"# Demo\n\n{sleeps}"}).fails(
        "test_readme_validation", "2 failed", "Killed after 2s", *hints, env={"RHIZA_EXECUTE_TIMEOUT": "2"}
    )


def test_pycon_fences_are_numbered_and_placed() -> None:
    """The line is where the body starts, counted from zero. Skipped fences count, and a list may hold one."""
    skipped, shown = "```pycon +RHIZA_SKIP\n>>> no()\n```\n", "- one:\n\n  ```pycon\n  >>> 1\n  1\n  ```\n"

    fences = classify_pycon_blocks(f"Use ` ```pycon `.\n\n{skipped}```python\n1\n```\n{shown}")

    assert fences == [PyconFence(0, 3, ">>> no()\n", True), PyconFence(1, 11, ">>> 1\n1\n", False)]
    # The check sends them to its child process as JSON.
    assert [PyconFence(*row) for row in json.loads(json.dumps(fences))] == fences


def test_fences_share_one_namespace() -> None:
    """Each keeps its line, ends its last output, and a skipped one is not even parsed."""
    first, skipped = "```pycon\n>>> x = 21\n>>> x\n21\n```\n", "```pycon +RHIZA_SKIP\n>>>no\n```\n"
    doc = f"# T\n\n{first}{skipped}```pycon\n>>> x * 2\n4...\n```\n"

    test = pycon_doctest(classify_pycon_blocks(doc), "README.md", {})
    run = doctest.DocTestRunner(verbose=False, optionflags=doctest.ELLIPSIS).run(test, out=lambda _text: None)

    assert (test.filename, test.lineno) == ("README.md", 0)
    shown = [(doc.splitlines()[example.lineno], example.want) for example in test.examples]
    assert shown == [(">>> x = 21", ""), (">>> x", "21\n"), (">>> x * 2", "4...\n")]
    assert run == doctest.TestResults(failed=0, attempted=3)


def test_an_unrecognised_parse_message_points_at_the_fence_start() -> None:
    """In case doctest rewords its own."""
    error = TranscriptError(PyconFence(3, 10, "", False), "README.md", ValueError("reworded"))
    assert str(error) == "pycon fence 3 (README.md line 11): reworded"
