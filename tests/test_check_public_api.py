"""Subject-repository tests for ``checks/test_public_api.py``."""

from __future__ import annotations

from collections.abc import Callable

from conftest import Subject

from pytest_rhiza._public_api import call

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
        project.passes("test_public_api", "1 passed", args=("--rhiza-strict",), env={"PYTHONHASHSEED": seed})


def test_a_change_is_reported(subject: Callable[..., Subject]) -> None:
    """With the way to record it."""
    subject(_project("def f(b): ...\n", "demo.a.f(a)\n")).fails(
        "test_public_api",
        "1 public name(s) in tests/public_api.txt removed or changed, which can break users' code: "
        "demo.a.f(a). Now new: demo.a.f(b).",
        "RHIZA_UPDATE_API=1",
    )
    subject(_project("def f(a): ...\ndef g(): ...\n", "demo.a.f(a)\n")).fails(
        "test_public_api", "1 public name(s) not in tests/public_api.txt: demo.a.g()."
    )


def test_what_is_public(subject: Callable[..., Subject]) -> None:
    """``__all__`` decides, else what is defined; a package also offers what it imports from itself."""
    modules = {
        "__init__": "from demo._b import f\nfrom os.path import join\n",
        "__main__": "raise SystemExit\n",
        "_b": "def f(): ...\n",
        "_in/__init__": "",
        "_in/c": "def f(): ...\n",
        "a": "__all__ = ['X', 'Y', 'f']\nX = 1\nY = tuple[int, ...]\ndef f(): ...\ndef g(): ...\n",
        "imports": "from demo._b import f\n",
        "odd": "def f(): ...\nf.__signature__ = 'unknown'\n",
    }
    project = subject({f"src/demo/{name}.py": text for name, text in modules.items()})
    project.run("test_public_api", env=UPDATE)

    recorded = (project.path / RECORD).read_text(encoding="utf-8").splitlines()
    assert recorded == ["demo.a.X", "demo.a.Y", "demo.a.f()", "demo.f()", "demo.odd.f(...)"]


def test_a_path_is_recorded_alike_on_every_system(subject: Callable[..., Subject]) -> None:
    """Windows prints its own class, which only exists there: one of that name stands in for it."""
    project = subject(
        _project(
            """\
            from pathlib import Path, PurePosixPath
            class WindowsPath(PurePosixPath): ...
            __all__ = ["real", "windows", "inside"]
            def real(a=Path("x/y")): ...
            def windows(a=WindowsPath("x/y")): ...
            x = WindowsPath("x")
            def inside(a=(x,), b=[x], c={"k": x}, d={x}): ...
            """
        )
    )
    project.run("test_public_api", env=UPDATE)

    path = "PosixPath('x')"
    assert (project.path / RECORD).read_text(encoding="utf-8").splitlines() == [
        f"demo.a.inside(a=({path},), b=[{path}], c={{'k': {path}}}, d={{{path}}})",
        "demo.a.real(a=PosixPath('x/y'))",
        "demo.a.windows(a=PosixPath('x/y'))",
    ]


def test_a_set_inside_a_default_is_recorded_in_order(subject: Callable[..., Subject]) -> None:
    """Its own order differs from run to run. What only looks like a set stays as it is."""
    project = subject(
        _project(
            """\
            import enum
            from dataclasses import dataclass
            letters = {"b", "a", "d", "c"}
            class E(enum.Enum):
                B = "x: {b, a}"
                A = 1
            @dataclass(frozen=True)
            class D:
                s: frozenset = frozenset(letters)
            __all__ = ["inside", "members", "other"]
            def inside(a=(letters,), b=[letters], c={"k": letters}, d=D()): ...
            def members(a=({E.B, E.A},), b={(2, "b"), (2, "a"), (1, "c")}): ...
            def other(a="{b, a}", b={"z": 1, "y": {}}, c="it's {b, a}", d=(set(), frozenset())): ...
            """
        )
    )
    project.run("test_public_api", env={**UPDATE, "PYTHONHASHSEED": "1"})

    letters = "{'a', 'b', 'c', 'd'}"
    assert (project.path / RECORD).read_text(encoding="utf-8").splitlines() == [
        f"demo.a.inside(a=({letters},), b=[{letters}], c={{'k': {letters}}}, d=D(s=frozenset({letters})))",
        "demo.a.members(a=({<E.A: 1>, <E.B: 'x: {b, a}'>},), b={(1, 'c'), (2, 'a'), (2, 'b')})",
        """demo.a.other(a='{b, a}', b={'z': 1, 'y': {}}, c="it's {b, a}", d=(set(), frozenset()))""",
    ]
    for seed in ("2", "3", "4"):
        project.passes("test_public_api", "1 passed", env={"PYTHONHASHSEED": seed})


def test_the_record_can_be_elsewhere(subject: Callable[..., Subject]) -> None:
    """In a folder that does not exist yet. Until it is written, the check says how."""
    project = subject({**_project("def f(): ...\n"), "pyproject.toml": '[tool.pytest-rhiza]\npublic-api = "x/y.txt"\n'})
    project.fails("test_public_api", "run the check once with RHIZA_UPDATE_API=1", args=("--rhiza-strict",))
    project.passes("test_public_api", "1 passed", env=UPDATE)

    assert (project.path / "x" / "y.txt").read_text(encoding="utf-8") == "demo.a.f()\n"


def test_no_record_is_written_with_a_module_missing(subject: Callable[..., Subject]) -> None:
    """Its names would be gone from the record."""
    lacking, broken = (subject(_project(text, "demo.a.f()\n")) for text in ("import not_installed\n", "1 / 0\n"))
    lacking.passes("test_public_api", "unmeasured: third-party import missing: demo.a", env=UPDATE)
    broken.fails("test_public_api", "cannot be imported: demo.a (ZeroDivisionError", env=UPDATE)

    for project in (lacking, broken):
        assert (project.path / RECORD).read_text(encoding="utf-8") == "demo.a.f()\n"


def test_takes_anything_checks_both_init_and_new() -> None:
    """Subclasses overriding either ``__init__`` or ``__new__`` keep their own signature."""

    class Plain:
        """Plain class."""

    class BuiltinError(ValueError):
        """Inherits construction from ``ValueError``."""

    class OwnInitError(ValueError):
        """Defines ``__init__`` only."""

        def __init__(self, code: int) -> None:
            """Store ``code``."""
            super().__init__(code)

    class OwnNewError(ValueError):
        """Defines ``__new__`` only."""

        def __new__(cls, code: int) -> OwnNewError:
            """Construct with ``code``."""
            return super().__new__(cls, code)

    assert (call(Plain), call(BuiltinError), call(OwnInitError), call(OwnNewError)) == (
        "()",
        "(...)",
        "(code)",
        "(code)",
    )
