"""Subject-repository tests for ``checks/test_public_api.py``."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

RECORD = "tests/public_api.txt"
UPDATE = {"RHIZA_UPDATE_API": "1"}

# Every kind of name, with what has made a record differ between runs or Python versions.
SOURCE = """\
import enum
import functools
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from elsewhere import Thing

MARK = object()


def load(path: Path, *, strict: "bool" = True, mark=MARK, only=frozenset({"b", "a", "c"})) -> dict: ...
async def fetch(thing: "Thing", /, *rest, **options): ...
def _private(): ...


class Base:
    def shared(self, x=1): ...
    def replaced(self): ...
    def _hidden(self): ...


class Prices(Base):
    limit = 3
    def __init__(self, values): ...
    def replaced(self, y): ...
    @property
    def size(self): ...
    @functools.cached_property
    def total(self): ...
    @classmethod
    def empty(cls, n=0): ...
    @staticmethod
    def parse(text): ...


@dataclass
class Point:
    x: int
    tags: list = field(default_factory=list)


class Pair(NamedTuple):
    a: int
    b: int = 2


class Colour(enum.Enum):
    RED = 1
    def shade(self): ...


class Wrong(ValueError): ...
"""

LINES = """\
demo.a.Base()
demo.a.Base.replaced(self)
demo.a.Base.shared(self, x=1)
demo.a.Colour
demo.a.Colour.RED
demo.a.Colour.shade(self)
demo.a.Pair(a, b=2)
demo.a.Point(x, tags=<factory>)
demo.a.Prices(values)
demo.a.Prices.empty(n=0)
demo.a.Prices.parse(text)
demo.a.Prices.replaced(self, y)
demo.a.Prices.shared(self, x=1)
demo.a.Prices.size
demo.a.Prices.total
demo.a.Wrong(...)
demo.a.fetch(thing, /, *rest, **options)
demo.a.load(path, *, strict=True, mark=<object object>, only=frozenset({'a', 'b', 'c'}))
"""


def _project(source: str, record: str | None = None, **modules: str) -> dict[str, str]:
    """Return a project with a module ``demo.a``, more modules, and a record if there is one."""
    files = {f"src/demo/{name}.py": text for name, text in modules.items()}
    recorded = {} if record is None else {RECORD: record}
    return {"src/demo/__init__.py": "", "src/demo/a.py": source, **files, **recorded}


def test_the_record_holds_every_public_name(subject: Callable[..., Subject]) -> None:
    """Written on request, and equal in the next run."""
    project = subject(_project(SOURCE))

    assert "1 passed" in project.run("test_public_api", env=UPDATE).stdout
    assert (project.path / RECORD).read_text(encoding="utf-8") == LINES
    for seed in ("1", "2"):
        result = project.run("test_public_api", args=("--rhiza-strict",), env={"PYTHONHASHSEED": seed})
        assert "1 passed" in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("source", "said"),
    [
        (
            "def f(b): ...\n",
            "1 public name(s) in tests/public_api.txt removed or changed, which can break users' code: "
            "demo.a.f(a). Now new: demo.a.f(b).",
        ),
        ("", "demo.a.f(a). Now new: nothing."),
        ("def f(a): ...\ndef g(): ...\n", "1 public name(s) not in tests/public_api.txt: demo.a.g()."),
    ],
)
def test_a_change_is_reported(subject: Callable[..., Subject], source: str, said: str) -> None:
    """With the way to record it."""
    result = subject(_project(source, "demo.a.f(a)\n")).run("test_public_api")

    assert said in result.stdout, result.stdout
    assert "RHIZA_UPDATE_API=1" in result.stdout


def test_a_change_of_types_is_none(subject: Callable[..., Subject]) -> None:
    """No call breaks by it."""
    result = subject(_project("def f(a: int) -> str: ...\n", "demo.a.f(a)\n")).run("test_public_api")

    assert "1 passed" in result.stdout, result.stdout


@pytest.mark.parametrize(
    ("modules", "record"),
    [
        (
            {"a": "__all__ = ['X', 'Y', 'f']\nX = 1\nY = tuple[int, ...]\ndef f(): ...\ndef g(): ...\n"},
            "demo.a.X\ndemo.a.Y\ndemo.a.f()\n",
        ),
        ({"__init__": "from demo._b import f\nfrom os.path import join\n", "_b": "def f(): ...\n"}, "demo.f()\n"),
        ({"a": "def f(): ...\nf.__signature__ = 'unknown'\n"}, "demo.a.f(...)\n"),
        ({"a": "from demo._b import f\n", "_b": "def f(): ...\n"}, ""),
        ({"_in/__init__": "", "_in/c": "def f(): ...\n", "__main__": "raise SystemExit\n"}, ""),
    ],
)
def test_what_is_public(subject: Callable[..., Subject], modules: dict[str, str], record: str) -> None:
    """``__all__`` decides, else what is defined; a package also offers what it imports from itself."""
    result = subject({**_project("", record), **{f"src/demo/{name}.py": text for name, text in modules.items()}}).run(
        "test_public_api"
    )

    assert "1 passed" in result.stdout, result.stdout


def test_the_record_can_be_elsewhere(subject: Callable[..., Subject]) -> None:
    """In a folder that does not exist yet."""
    project = subject({**_project("def f(): ...\n"), "pyproject.toml": '[tool.pytest-rhiza]\npublic-api = "x/y.txt"\n'})
    project.run("test_public_api", env=UPDATE)

    assert (project.path / "x" / "y.txt").read_text(encoding="utf-8") == "demo.a.f()\n"


def test_no_record_is_unmeasured(subject: Callable[..., Subject]) -> None:
    """A skip that says what to do, and a failure in strict mode."""
    project = subject(_project("def f(): ...\n"))
    result = project.run("test_public_api")

    assert "1 skipped" in result.stdout, result.stdout
    assert "run the check once with RHIZA_UPDATE_API=1" in result.stdout
    assert project.run("test_public_api", args=("--rhiza-strict",)).returncode == 1


@pytest.mark.parametrize(
    ("source", "outcome", "said"),
    [
        ("import not_installed\n", "1 skipped", "unmeasured: third-party import missing: demo.a"),
        ("1 / 0\n", "1 failed", "cannot be imported: demo.a (ZeroDivisionError"),
    ],
)
def test_no_record_is_written_with_a_module_missing(
    subject: Callable[..., Subject], source: str, outcome: str, said: str
) -> None:
    """Its names would be gone from the record."""
    project = subject(_project(source, "demo.a.f()\n"))
    result = project.run("test_public_api", env=UPDATE)

    assert outcome in result.stdout, result.stdout
    assert said in result.stdout, result.stdout
    assert (project.path / RECORD).read_text(encoding="utf-8") == "demo.a.f()\n"


def test_a_project_without_source_folders_skips(subject: Callable[..., Subject]) -> None:
    """There is nothing to record, also in strict mode."""
    result = subject({"README.md": "# Demo\n"}).run("test_public_api", args=("--rhiza-strict",))

    assert "1 skipped" in result.stdout, result.stdout
