"""Tests for ``checks/test_release_tags.py``: the newest tag is on a commit that some branch contains."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject


def test_a_tag_no_branch_contains_is_reported(subject: Callable[..., Subject]) -> None:
    """As a squash merge leaves it. Checking the tag out does not make it a branch (#195)."""
    repo = subject({"README.md": "# Demo\n"})
    repo.commit("release", tag="v2.0.0")
    repo.git("reset", "--hard", "HEAD~1")

    for ref in ("HEAD", "v2.0.0"):
        repo.git("checkout", "--quiet", ref)
        result = repo.run("test_release_tags")

        assert result.returncode != 0, result.stdout + result.stderr
        assert "which no branch contains" in result.stdout, result.stdout


def test_a_sound_tag_passes_from_a_detached_head(subject: Callable[..., Subject]) -> None:
    """With a local branch, then with a remote one only. With none nothing says where the tag is."""
    repo = subject({"README.md": "# Demo\n"}, tag="v1.2.3")
    branch = repo.git("branch", "--show-current").stdout.strip()
    repo.git("checkout", "--quiet", "v1.2.3")
    local = repo.run("test_release_tags")
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    repo.git("branch", "--quiet", "-D", branch)
    remote = repo.run("test_release_tags")
    repo.git("update-ref", "-d", "refs/remotes/origin/main")
    neither = repo.run("test_release_tags")

    assert "1 passed" in local.stdout, local.stdout
    assert "1 passed" in remote.stdout, remote.stdout
    assert "unmeasured: no branch is present locally" in neither.stdout, neither.stdout


def test_a_tag_that_does_not_resolve_to_a_commit_skips(subject: Callable[..., Subject]) -> None:
    """A tag on something else, here a tree, cannot be judged (#45)."""
    repo = subject({"README.md": "# Demo\n"})
    tree = repo.git("rev-parse", "HEAD^{tree}").stdout.strip()
    repo.git("tag", "v3.0.0", tree)

    result = repo.run("test_release_tags")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "tagged commit for v3.0.0 is not present locally" in result.stdout, result.stdout


def test_a_shallow_clone_skips_because_the_graph_is_incomplete(subject: Callable[..., Subject]) -> None:
    """CI clones shallowly by default, and every such run would fail."""
    origin = subject({"README.md": "# Demo\n"}, tag="v1.2.3")
    clone = subject(git=False)
    clone.git("clone", "--quiet", "--depth", "1", "--branch", "v1.2.3", origin.path.as_uri(), ".")

    result = clone.run("test_release_tags")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "shallow clone" in result.stdout, result.stdout
