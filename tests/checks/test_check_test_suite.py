"""Subject-repository tests for ``checks/test_test_suite.py``."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

CONFTEST = """\
import pytest


def _same(a, b):
    assert a == b


def same_twice(a, b):
    _same(a, b)
    _same(b, a)


@pytest.fixture
def quiet():
    yield
    assert True
"""


def _suite(body: str) -> dict[str, str]:
    """Return a project whose only test file holds ``body``."""
    return {"tests/conftest.py": CONFTEST, "tests/test_a.py": body}


@pytest.mark.parametrize(
    "body",
    [
        "def test_a():\n    assert 1\n",
        "async def test_a():\n    assert 1\n",
        "def test_a():\n    with pytest.raises(ValueError):\n        f()\n",
        "def test_a():\n    np.testing.assert_allclose(1, 1)\n",
        "class TestA:\n    def test_a(self):\n        self.assertEqual(1, 1)\n",
        "def test_a():\n    same_twice(1, 1)\n",
        "def test_a(quiet):\n    f()\n",
        "def test_a(*, quiet):\n    f()\n",
        "def test_a():\n    warnings.simplefilter('error', UserWarning)\n    f()\n",
        "def test_a():\n    subprocess.run(['a'], check=True)\n",
        "def helper():\n    f()\n",
        "class A:\n    def test(self):\n        raise AssertionError\n",
    ],
)
def test_a_test_that_checks_something_passes(subject: Callable[..., Subject], body: str) -> None:
    """Itself, through a helper that calls a helper, or through a fixture."""
    result = subject(_suite(body)).run("test_test_suite", args=("--rhiza-strict",))

    assert "2 passed" in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("body", "place"),
    [
        ("def test_a():\n    f()\n", "tests/test_a.py::test_a (line 1)"),
        ("async def test_a():\n    f()\n", "tests/test_a.py::test_a (line 1)"),
        (
            "class TestA:\n    class TestB:\n        def test_c(self):\n            f()\n",
            "TestA::TestB::test_c (line 3)",
        ),
        ("def test_a():\n    warnings.simplefilter('ignore')\n", "tests/test_a.py::test_a (line 1)"),
        ("def test_a():\n    subprocess.run(['a'], check=False)\n", "tests/test_a.py::test_a (line 1)"),
        ("def helper():\n    f()\n\n\ndef test_a():\n    helper()\n", "tests/test_a.py::test_a (line 5)"),
    ],
)
def test_a_test_that_checks_nothing_is_reported(subject: Callable[..., Subject], body: str, place: str) -> None:
    """By the name pytest gives it."""
    result = subject(_suite(body)).run("test_test_suite")

    assert "1 failed, 1 passed" in result.stdout, result.stdout
    assert "1 test(s) that check nothing" in result.stdout, result.stdout
    assert place in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("body", "place"),
    [
        ("def test_a():\n    assert 1\n    pytest.skip('x')\n", "tests/test_a.py::test_a (line 3)"),
        ("@pytest.mark.skipif(True, reason='x')\ndef test_a():\n    assert 1\n", "tests/test_a.py::test_a (line 1)"),
        ("from pytest import mark\n@mark.xfail\ndef test_a():\n    assert 1\n", "tests/test_a.py::test_a (line 2)"),
        ("from pytest import skip as leave\ndef test_a():\n    assert leave()\n", "tests/test_a.py::test_a (line 3)"),
        ("import unittest\n@unittest.skip('x')\nclass TestA:\n    x = 1\n", "tests/test_a.py::TestA (line 2)"),
        ("class TestA:\n    def test_a(self):\n        assert self.skipTest('x')\n", "TestA::test_a (line 3)"),
        ("pytestmark = pytest.mark.skip\n", "tests/test_a.py (line 1)"),
        ("np = pytest.importorskip('numpy')\n", "tests/test_a.py (line 1)"),
    ],
)
def test_a_test_that_is_switched_off_is_reported(subject: Callable[..., Subject], body: str, place: str) -> None:
    """However it is done, by the innermost name around it."""
    result = subject(_suite(body)).run("test_test_suite")

    assert "1 place(s) that switch a test off" in result.stdout, result.stdout
    assert place in result.stdout, result.stdout


def test_what_only_mentions_a_skip_passes(subject: Callable[..., Subject]) -> None:
    """Its exception, a method of the same name, and text."""
    body = "def test_a():\n    'pytest.skip()'\n    with pytest.raises(pytest.skip.Exception):\n        reader.skip()\n"
    result = subject(_suite(body)).run("test_test_suite")

    assert "2 passed" in result.stdout, result.stdout


@pytest.mark.parametrize(
    "name", ["tests", "tests/test_a.py", "tests/test_a.py::TestA", "tests/test_a.py::TestA::test_a"]
)
def test_an_exception_covers_all_it_holds(subject: Callable[..., Subject], name: str) -> None:
    """A folder, a file, a class or a test."""
    body = "class TestA:\n    def test_a(self):\n        pytest.skip()\n"
    settings = f'[tool.pytest-rhiza]\ntests-may-skip = ["{name}"]\ntests-without-assertion = ["{name}"]\n'
    result = subject({**_suite(body), "pyproject.toml": settings}).run("test_test_suite")

    assert "2 passed" in result.stdout, result.stdout


def test_an_exception_nothing_needs_has_to_go(subject: Callable[..., Subject]) -> None:
    """Otherwise it would cover the next test of that name."""
    settings = '[tool.pytest-rhiza]\ntests-without-assertion = ["tests/test_a.py::test_b"]\n'
    result = subject({**_suite("def test_a():\n    assert 1\n"), "pyproject.toml": settings}).run("test_test_suite")

    assert "remove from tests-without-assertion" in result.stdout, result.stdout
    assert "tests/test_a.py::test_b." in result.stdout, result.stdout


def test_template_files_are_left_out(subject: Callable[..., Subject]) -> None:
    """The project cannot fix those."""
    files = {**_suite("def test_a():\n    assert 1\n"), "tests/test_b.py": "def test_b():\n    pytest.skip()\n"}
    result = subject({**files, ".rhiza/template.lock": "files:\n- tests/test_b.py\n"}).run("test_test_suite")

    assert "2 passed" in result.stdout, result.stdout


def test_a_project_without_tests_is_unmeasured(subject: Callable[..., Subject]) -> None:
    """It asked for its tests to be judged, so strict mode does not let it pass."""
    project = subject({"src/a.py": ""})

    assert "2 skipped" in project.run("test_test_suite").stdout
    assert project.run("test_test_suite", args=("--rhiza-strict",)).returncode == 1
