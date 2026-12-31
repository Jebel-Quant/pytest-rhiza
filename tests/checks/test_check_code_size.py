"""Subject-repository tests for ``checks/test_code_size.py``."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

LIMITS = "[tool.pytest-rhiza]\nmax-function-lines = 3\nmax-class-methods = 2\nmax-module-statements = 6\n"

AT_THE_LIMIT = '''\
"""What the module is for."""


class A:
    """What the class is for.

    At length, and with an example.
    """

    async def f(self):
        """What the method does.

        At length.
        """
        x = 1
        return x

    def g(self):
        return 2
'''


def test_what_is_at_the_limit_passes(subject: Callable[..., Subject]) -> None:
    """Three lines, two methods and six statements, however long the docstrings are."""
    result = subject({"pyproject.toml": LIMITS, "src/a.py": AT_THE_LIMIT}).run("test_code_size")

    assert "3 passed" in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("before", "after", "said"),
    [
        (
            "        x = 1\n",
            "        # why\n        x = 1\n",
            "1 above the limit of 3 lines in a function, documentation not counted: src/a.py:10: f has 4.",
        ),
        (
            "        return 2\n",
            "        return 2\n\n    async def h(self): ...\n",
            "1 above the limit of 2 methods in a class, documentation not counted: src/a.py:4: A has 3.",
        ),
        (
            "        return 2\n",
            "        return 2\n\n\nx = 1\n",
            "1 above the limit of 6 statements in a module, documentation not counted: src/a.py:1: the module has 7.",
        ),
    ],
)
def test_one_more_is_reported(subject: Callable[..., Subject], before: str, after: str, said: str) -> None:
    """With its place and its size."""
    source = AT_THE_LIMIT.replace(before, after)
    result = subject({"pyproject.toml": LIMITS, "src/a.py": source}).run("test_code_size")

    assert said in result.stdout, result.stdout


def test_a_property_is_one_method(subject: Callable[..., Subject]) -> None:
    """Its setter shares the name, and so do the overloads of a function."""
    source = "class A:\n" + "    @overload\n    def f(self): ...\n" * 3 + "    def g(self): ...\n"
    limits = "[tool.pytest-rhiza]\nmax-class-methods = 2\n"
    result = subject({"pyproject.toml": limits, "src/a.py": source}).run("test_code_size")

    assert "3 passed" in result.stdout, result.stdout


@pytest.mark.parametrize(("lines", "outcome"), [(69, "3 passed"), (70, "1 failed, 2 passed")])
def test_the_default_limit_of_a_function(subject: Callable[..., Subject], lines: int, outcome: str) -> None:
    """Seventy, its ``def`` line included."""
    result = subject({"src/a.py": "def f():\n" + "    f()\n" * lines}).run("test_code_size")

    assert outcome in result.stdout, result.stdout


def test_only_the_projects_own_source_is_measured(subject: Callable[..., Subject]) -> None:
    """Tests may be longer, and a template file cannot be split."""
    long = "def f():\n" + "    f()\n" * 80
    files = {"src/a.py": "", "src/b.py": long, "tests/test_a.py": long, ".rhiza/template.lock": "files:\n- src/b.py\n"}
    result = subject(files).run("test_code_size")

    assert "3 passed" in result.stdout, result.stdout


def test_a_project_without_python_skips(subject: Callable[..., Subject]) -> None:
    """There is nothing to judge, also in strict mode."""
    result = subject({"README.md": "# Demo\n"}).run("test_code_size", args=("--rhiza-strict",))

    assert "3 skipped" in result.stdout, result.stdout
