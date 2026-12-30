"""Unit tests for :mod:`pytest_rhiza._discovery`, called directly.

``tests/checks/test_check_docstrings.py`` runs the whole check in a subprocess and reads its
verdict. That is the path consumers use, but a verdict cannot say which modules were found,
in what order, or what the walk left behind in the interpreter. These tests ask the walk
itself, on small trees, and need no git repository or child process.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from pytest_rhiza._discovery import iter_doctest_modules

LOGGER = logging.getLogger(__name__)


@dataclass
class Found:
    """What one walk returned and recorded."""

    names: list[str]
    broken: dict[str, str] = field(default_factory=dict)
    uninstalled: dict[str, str] = field(default_factory=dict)
    path: list[str] = field(default_factory=list)
    files: list[Path] = field(default_factory=list)


Walk = Callable[..., Found]


@pytest.fixture
def tree(tmp_path: Path) -> Callable[..., Path]:
    """Return a function writing files, given as path to content, below ``tmp_path``."""

    def write(files: dict[str, str]) -> Path:
        """Write ``files`` and return the directory holding them."""
        for name, content in files.items():
            target = tmp_path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return tmp_path

    return write


@pytest.fixture
def walk() -> Iterator[Walk]:
    """Return a function walking folders, and forget every module it imported afterwards.

    The walk's own cleanup goes through ``monkeypatch``, which is undone before the function
    returns, so a test can look at what is left.
    """
    before = dict(sys.modules)

    def run(*folders: Path) -> Found:
        """Walk ``folders`` and return what was found."""
        broken: list[tuple[str, str]] = []
        uninstalled: list[tuple[str, str]] = []
        with pytest.MonkeyPatch.context() as patch:
            modules = list(iter_doctest_modules(LOGGER, patch, list(folders), broken, uninstalled))
            path = list(sys.path)
        return Found(
            names=[module.__name__ for module in modules],
            broken=dict(broken),
            uninstalled=dict(uninstalled),
            path=path,
            files=[Path(str(module.__file__)) for module in modules],
        )

    yield run
    for name in set(sys.modules) - set(before):
        del sys.modules[name]
    sys.modules.update(before)


class TestWhatIsFound:
    """Which files the walk returns, under which names, and in what order."""

    def test_packages_come_first_then_loose_files_each_sorted(self, tree: Callable[..., Path], walk: Walk) -> None:
        """The order is fixed, so a failure on one machine is the same failure on another."""
        root = tree(
            {
                "disc_a_script.py": "",
                "disc_pkg_b/__init__.py": "",
                "disc_pkg_a/__init__.py": "",
                "disc_pkg_a/mod.py": "",
                "disc_pkg_a/inner/__init__.py": "",
            }
        )

        assert walk(root).names == ["disc_pkg_a", "disc_pkg_a.inner", "disc_pkg_a.mod", "disc_pkg_b", "disc_a_script"]

    def test_a_package_below_a_namespace_keeps_its_full_name(self, tree: Callable[..., Path], walk: Walk) -> None:
        """Both halves of a namespace directory are found: its package and its loose file."""
        root = tree({"disc_ns/pkg/__init__.py": "", "disc_ns/loose.py": ""})

        assert walk(root).names == ["disc_ns.pkg", "disc_ns.loose"]

    def test_a_folder_that_is_a_package_is_named_from_its_parent(self, tree: Callable[..., Path], walk: Walk) -> None:
        """A flat layout names its package as the folder, and each module is found once."""
        root = tree({"disc_flat/__init__.py": "", "disc_flat/mod.py": ""})

        assert walk(root / "disc_flat").names == ["disc_flat", "disc_flat.mod"]

    @pytest.mark.parametrize("hidden", [".venv/dep/__init__.py", ".venv/loose.py", "disc_pkg/.cache/mod.py"])
    def test_hidden_directories_are_never_imported(self, tree: Callable[..., Path], walk: Walk, hidden: str) -> None:
        """A file below one would raise if it were imported (#174, #185)."""
        root = tree({"disc_pkg/__init__.py": "", hidden: "raise RuntimeError"})

        found = walk(root)

        assert found.names == ["disc_pkg"]
        assert found.broken == {}

    def test_same_named_scripts_in_two_folders_are_both_found(self, tree: Callable[..., Path], walk: Walk) -> None:
        """The second must not be answered with the first one's module."""
        root = tree({"one/disc_same.py": "", "two/disc_same.py": ""})

        assert walk(root / "one", root / "two").files == [root / "one/disc_same.py", root / "two/disc_same.py"]

    def test_a_script_imported_by_its_neighbour_runs_once(self, tree: Callable[..., Path], walk: Walk) -> None:
        """Loading it again would repeat whatever it does on import."""
        root = tree(
            {
                "disc_a.py": "import disc_b",
                "disc_b.py": "from pathlib import Path\nwith Path(__file__).with_suffix('.log').open('a') as f:\n"
                "    f.write('x')\n",
            }
        )

        assert walk(root).names == ["disc_a", "disc_b"]
        assert (root / "disc_b.log").read_text(encoding="utf-8") == "x"


class TestImportFailures:
    """Whose fault a failed import is decides which list it lands in."""

    @pytest.mark.parametrize("name", ["disc_pkg/mod.py", "disc_script.py"], ids=["package", "script"])
    @pytest.mark.parametrize(
        ("content", "error"),
        [
            ("raise ValueError('boom')", "ValueError: boom"),
            ("raise SystemExit(3)", "SystemExit: 3"),
            ("import disc_pkg.gone", "ModuleNotFoundError: No module named 'disc_pkg.gone'"),
            ("from disc_pkg import gone", "ImportError: cannot import name 'gone'"),
        ],
        ids=["raises", "exits", "missing-local", "missing-name"],
    )
    def test_the_projects_own_failure_is_broken(
        self, tree: Callable[..., Path], walk: Walk, name: str, content: str, error: str
    ) -> None:
        """Its examples went unrun, and the modules beside it are still found."""
        root = tree({"disc_pkg/__init__.py": "", "disc_pkg/other.py": "", name: content})

        found = walk(root)

        assert found.names == ["disc_pkg", "disc_pkg.other"]
        assert [message.startswith(error) for message in found.broken.values()] == [True]
        assert found.uninstalled == {}

    @pytest.mark.parametrize("name", ["disc_pkg/mod.py", "disc_script.py"], ids=["package", "script"])
    def test_an_uninstalled_third_party_module_is_set_aside(
        self, tree: Callable[..., Path], walk: Walk, name: str
    ) -> None:
        """An optional extra the environment lacks is a warning, not a defect."""
        root = tree({"disc_pkg/__init__.py": "", name: "import disc_not_installed"})

        with pytest.warns(UserWarning, match="disc_not_installed"):
            found = walk(root)

        assert found.names == ["disc_pkg"]
        assert found.broken == {}
        assert list(found.uninstalled.values()) == ["No module named 'disc_not_installed'"]

    def test_a_module_missing_from_another_tested_folder_is_broken(self, tree: Callable[..., Path], walk: Walk) -> None:
        """It has another top-level name, but it is this project's all the same (#176)."""
        root = tree({"one/disc_one/__init__.py": "import disc_two.gone", "two/disc_two/__init__.py": ""})

        found = walk(root / "one", root / "two")

        assert list(found.broken) == ["disc_one"]
        assert found.uninstalled == {}


class TestTheInterpreterAfterwards:
    """The walk changes ``sys.path`` and ``sys.modules``, which the rest of a session shares."""

    def test_sys_path_is_restored(self, tree: Callable[..., Path], walk: Walk) -> None:
        """A tested folder goes first, a subfolder of scripts last, and neither stays."""
        root = tree({"sub/disc_tool.py": ""})
        before = list(sys.path)

        found = walk(root)

        assert found.path == [str(root), *before, str(root / "sub")]
        assert sys.path == before

    def test_a_script_leaves_no_module_behind(self, tree: Callable[..., Path], walk: Walk) -> None:
        """Nor does it replace a loaded module of the same name, here the standard library's."""
        root = tree({"disc_script.py": "", "json.py": ""})
        loaded = sys.modules["json"]

        assert walk(root).names == ["disc_script", "_rhiza_loose_json"]

        assert "disc_script" not in sys.modules
        assert "_rhiza_loose_json" not in sys.modules
        assert sys.modules["json"] is loaded

    def test_a_same_named_package_from_elsewhere_is_replaced_then_restored(
        self, tree: Callable[..., Path], walk: Walk, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The folder's own copy is what gets measured, submodules included."""
        root = tree(
            {
                "installed/disc_dup/__init__.py": "",
                "installed/disc_dup/mod.py": "",
                "src/disc_dup/__init__.py": "",
                "src/disc_dup/mod.py": "",
            }
        )
        with monkeypatch.context() as patch:
            patch.syspath_prepend(str(root / "installed"))
            installed = __import__("disc_dup.mod")

        found = walk(root / "src")

        assert found.files == [root / "src/disc_dup/__init__.py", root / "src/disc_dup/mod.py"]
        assert sys.modules["disc_dup"] is installed
