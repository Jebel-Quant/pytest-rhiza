"""Tests for ``checks/test_code_size.py``."""

from __future__ import annotations

import sys
from collections.abc import Callable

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
    subject({"pyproject.toml": LIMITS, "src/a.py": AT_THE_LIMIT}).passes("test_code_size", "3 passed")


def test_one_more_is_reported(subject: Callable[..., Subject]) -> None:
    """With its place and its size."""
    end = "        return 2\n"
    files = {
        "src/a.py": AT_THE_LIMIT.replace("        x = 1\n", "        # why\n        x = 1\n"),
        "src/b.py": AT_THE_LIMIT.replace(end, f"{end}\n    async def h(self): ...\n").replace("        x = 1\n", ""),
        "src/c.py": AT_THE_LIMIT.replace(end, f"{end}\n\nx = 1\n"),
    }
    subject({"pyproject.toml": LIMITS, **files}).fails(
        "test_code_size",
        "1 above the limit of 3 lines in a function, documentation not counted: src/a.py:10: f has 4.",
        "1 above the limit of 2 methods in a class, documentation not counted: src/b.py:4: A has 3.",
        "of 6 statements in a module, documentation not counted: ",
        "src/c.py:1: the module has 7",
    )


def test_a_property_is_one_method(subject: Callable[..., Subject]) -> None:
    """Its setter shares the name, and so do the overloads of a function."""
    source = "class A:\n" + "    @overload\n    def f(self): ...\n" * 3 + "    def g(self): ...\n"
    limits = "[tool.pytest-rhiza]\nmax-class-methods = 2\n"
    subject({"pyproject.toml": limits, "src/a.py": source}).passes("test_code_size", "3 passed")


def test_only_the_projects_own_source_is_measured(subject: Callable[..., Subject]) -> None:
    """Tests may be longer, and a template file cannot be split. The default limit is 70 lines."""
    fits, long = ("def f():\n" + "    f()\n" * lines for lines in (69, 70))
    files = {"src/a.py": fits, "src/b.py": long, "src/c.py": long, "tests/test_a.py": long}
    subject({**files, ".rhiza/template.lock": "files:\n- src/c.py\n"}).fails(
        "test_code_size", "1 above the limit of 70 lines in a function", "src/b.py:1: f has 71."
    )


def test_a_file_that_is_not_valid_python_is_named(subject: Callable[..., Subject]) -> None:
    """In all three checks that parse files. Strict mode fails, unless the project says it is data (#287)."""
    checks = "test_code_size test_imports test_test_suite"
    test = "def test_a():\n    assert 1\n"
    project = subject(
        {"src/a.py": "x = 1\n", "src/job.py": "import {{ a }}\n", "tests/test_a.py": test, "tests/b.py": "def f(:\n"}
    )
    version = f"not valid for Python {sys.version_info.major}.{sys.version_info.minor}: "
    strict, one, both = (
        ("--rhiza-strict",),
        *({"RHIZA_DOCTEST_EXCLUDE": data} for data in ("src/job.py", "src/job.py tests/b.py")),
    )

    project.passes(checks, "8 passed, 1 skipped", f"are {version}src/job.py, tests/b.py")
    output = project.fails(checks, f"{version}src/job.py, tests/b.py. Name files that are data", args=strict)
    assert f"{version}src/job.py. " in output, output
    assert f"{version}tests/b.py. " in output, output
    assert "passed" not in output, output
    project.fails("test_imports", f"{version}tests/b.py. ", args=strict, env=one)
    project.passes(checks, "8 passed, 1 skipped", f"are {version}src/job.py, tests/b.py", args=strict, env=both)


def test_code_for_a_newer_python_is_not_called_invalid(subject: Callable[..., Subject]) -> None:
    """The message names the Python that could not read it, since the project may need a newer one."""
    project = subject({"src/a.py": "x = 1\n", "src/new.py": "type Number = int | float\n"})
    output = project.passes("test_code_size", "3 passed")

    unread = "not checked, because they are not valid for Python 3.11: src/new.py"
    assert (unread in output) == (sys.version_info < (3, 12)), output
    assert "not valid Python" not in output, output


def test_a_missing_source_folder_is_named(subject: Callable[..., Subject]) -> None:
    """In all three checks that read the source this way: strict mode fails, and otherwise it is a warning."""
    checks = "test_code_size test_imports test_public_api"
    files = {"lib/a.py": "", "tests/test_a.py": "", "tests/public_api.txt": ""}
    default, misspelt = subject(files), subject({**files, ".rhiza/.env": "SOURCE_FOLDER=lbi\n"})
    several = {"RHIZA_DOCTEST_FOLDERS": "lib typo"}

    for project, env, name, lenient in (
        (default, None, "src", "3 passed, 5 skipped"),
        (misspelt, None, "lbi", "3 passed, 5 skipped"),
        (default, several, "typo", "7 passed, 1 skipped"),
    ):
        said = f"source folder(s) not found: {name}"
        strict = project.fails(checks, said, args=("--rhiza-strict",), env=env)
        assert "passed" not in strict, strict
        assert "skipped" not in strict, strict
        project.passes(checks, said, lenient, env=env)
