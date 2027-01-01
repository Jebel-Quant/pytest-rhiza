"""Tests for ``checks/test_release_tags.py``, and for the other rules about versions and tags.

Those are in ``_release_state``, how long a release may stay in flight (#85), and in ``_versions``.
The checks of Python, Rust and Go projects share them.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest
from conftest import Subject

from pytest_rhiza import _release_state
from pytest_rhiza._release_state import (
    DEFAULT_GRACE_DAYS,
    GRACE_DAYS_ENV,
    assert_release_not_stalled,
    default_branch,
    grace_days,
    merged_bump_date,
    stalled_for,
)
from pytest_rhiza._versions import assert_declared_version_not_behind_tag, newest_tag, toml_version


def test_a_tag_no_branch_contains_is_reported(subject: Callable[..., Subject]) -> None:
    """As a squash merge leaves it. Checking the tag out does not make it a branch (#195)."""
    repo = subject({"README.md": "# Demo\n"})
    repo.commit("release", tag="v2.0.0")
    repo.git("reset", "--hard", "HEAD~1")
    repo.fails("test_release_tags", "which no branch contains")

    repo.git("checkout", "--quiet", "v2.0.0")
    repo.fails("test_release_tags", "which no branch contains")


def test_a_sound_tag_passes_from_a_detached_head(subject: Callable[..., Subject]) -> None:
    """With a local branch, then with a remote one only. With none nothing says where the tag is."""
    repo = subject({"README.md": "# Demo\n"}, tag="v1.2.3")
    branch = repo.git("branch", "--show-current").stdout.strip()
    repo.git("checkout", "--quiet", "v1.2.3")
    repo.passes("test_release_tags", "1 passed")

    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    repo.git("branch", "--quiet", "-D", branch)
    repo.passes("test_release_tags", "1 passed")

    repo.git("update-ref", "-d", "refs/remotes/origin/main")
    repo.passes("test_release_tags", "unmeasured: no branch is present locally")


def test_a_tag_that_does_not_resolve_to_a_commit_skips(subject: Callable[..., Subject]) -> None:
    """A tag on something else, here a tree, cannot be judged (#45)."""
    repo = subject({"README.md": "# Demo\n"})
    tree = repo.git("rev-parse", "HEAD^{tree}").stdout.strip()
    repo.git("tag", "v3.0.0", tree)

    repo.passes("test_release_tags", "tagged commit for v3.0.0 is not present locally")


PYPROJECT = """
[project]
name = "demo"
version = "0.4.1"
"""

READ = partial(toml_version, "project")
"""How the Python layer reads its version, which is the one these unit tests use."""


def _with_origin(repo: Subject) -> Subject:
    """Give a repository the ``origin/HEAD`` that a clone has, without a remote."""
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    repo.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    return repo


def _judge(repo: Subject, tag: str = "v0.4.0", declared: str = "0.4.1", *, days: float = 0) -> None:
    """Run the assertion as it would run in some days."""
    now = datetime.now(UTC) + timedelta(days=days)
    assert_release_not_stalled(repo.path, tag, declared, manifest="pyproject.toml", read_version=READ, now=now)


def test_origin_head_outranks_the_fallback(subject: Callable[..., Subject]) -> None:
    """``actions/checkout`` writes ``origin/<branch>`` but never ``origin/HEAD`` (#117)."""
    repo = subject({"pyproject.toml": PYPROJECT})
    assert default_branch(repo.path) is None

    for name in ("master", "main", "develop"):
        repo.git("update-ref", f"refs/remotes/origin/{name}", "HEAD")
        assert default_branch(repo.path) == ("origin/main" if name == "develop" else f"origin/{name}")

    repo.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
    assert default_branch(repo.path) == "origin/develop"


def test_an_unusable_answer_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """Git has to succeed *and* name a branch (#216). Faked, since no repository makes it do either."""
    for status, printed in ((1, "origin/stale\n"), (0, "\n")):
        answers = {"symbolic-ref": subprocess.CompletedProcess([], status, printed, "")}
        found = subprocess.CompletedProcess([], 0, "", "")
        monkeypatch.setattr(
            _release_state, "git", lambda _root, command, *_, known=answers, other=found: known.get(command, other)
        )

        assert default_branch(Path()) == "origin/main"


def test_without_such_a_commit_there_is_no_date(subject: Callable[..., Subject]) -> None:
    """A version not merged yet, a branch that is not there, and a manifest that cannot be read."""
    repo = _with_origin(subject({"pyproject.toml": PYPROJECT, "broken.toml": "[project"}))

    for ref, manifest, version in (
        ("origin/main", "pyproject.toml", "9.9.9"),
        ("origin/nope", "pyproject.toml", "0.4.1"),
        ("origin/main", "broken.toml", "0.4.1"),
    ):
        assert merged_bump_date(repo.path, ref, manifest, version, read_version=READ) is None


def test_a_version_written_only_by_a_merge_commit_is_dated(subject: Callable[..., Subject]) -> None:
    """Plain ``git log`` shows no diff for a merge."""
    repo = subject({"pyproject.toml": PYPROJECT.replace("0.4.1", "0.4.0")}, tag="v0.4.0")
    repo.git("checkout", "-q", "-b", "side")
    repo.commit("side work")
    repo.git("checkout", "-q", "-")
    repo.git("merge", "-q", "--no-ff", "--no-commit", "side")
    repo.write({"pyproject.toml": PYPROJECT})
    repo.commit("merge side, and bump")
    _with_origin(repo)

    found = merged_bump_date(repo.path, "origin/main", "pyproject.toml", "0.4.1", read_version=READ)

    assert found == repo.git("log", "-1", "--format=%cI").stdout.strip()


def test_a_version_adopted_without_writing_it_is_dated(subject: Callable[..., Subject]) -> None:
    """A crate starting to inherit its workspace's version never touches the number (#196)."""

    def read(text: str) -> str | None:
        """Read the version as the Rust layer does."""
        return toml_version("package", text) or toml_version("workspace.package", text)

    shared = '[package]\n{version}\n\n[workspace.package]\nversion = "0.4.1"\n'
    repo = subject({"Cargo.toml": shared.format(version='version = "0.4.0"')}, tag="v0.4.0")
    repo.write({"Cargo.toml": shared.format(version="version.workspace = true")})
    repo.commit("inherit the version")
    _with_origin(repo)

    found = merged_bump_date(repo.path, "origin/main", "Cargo.toml", "0.4.1", read_version=read)

    assert found == repo.git("log", "-1", "--format=%cI").stdout.strip()


def test_the_days_since_a_date_are_whole_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    """What is no date, or has no time zone, has no answer. A typo in the grace period changes nothing."""
    now = datetime(2026, 8, 25, 12, 0, tzinfo=UTC)
    dates = ("2026-08-21T20:16:41+04:00", "last Tuesday", "2026-08-21T20:16:41")
    assert [stalled_for(date, now) for date in dates] == [3, None, None]

    for value, days in (("30", 30), ("soon", DEFAULT_GRACE_DAYS), ("", DEFAULT_GRACE_DAYS)):
        monkeypatch.setenv(GRACE_DAYS_ENV, value)
        assert grace_days() == days


def test_a_release_fails_once_the_grace_period_is_over(subject: Callable[..., Subject]) -> None:
    """Not on its last day (#216). Without a default branch it is a skip, not a pass (#117)."""
    repo = subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0")
    with pytest.raises(pytest.skip.Exception, match="cannot name the default branch"):
        _judge(repo, days=10)
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")

    _judge(repo, days=grace_days() + 0.1)
    with pytest.raises(AssertionError, match=r"for 4 days.*never tagged and never published"):
        _judge(repo, days=grace_days() + 1.1)


def test_nothing_in_flight_is_quiet(subject: Callable[..., Subject]) -> None:
    """Neither is an open release PR, nor a malformed version, which another assertion reports."""
    # The last one has no default branch: a skip for it earlier would hide a failure.
    repo = _with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0"))
    _judge(repo, tag="v0.4.1", days=365)
    _judge(repo, declared="0.5.0", days=10)
    _judge(repo, declared="not-a-version", days=10)
    _judge(repo, tag="vNOPE", days=10)
    _judge(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.1"), tag="v0.4.1", days=365)


def test_the_merge_starts_the_clock(subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch) -> None:
    """Not the day the bump was written (#196)."""
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00+00:00")
    repo = subject({"pyproject.toml": PYPROJECT.replace("0.4.1", "0.4.0")}, tag="v0.4.0")
    repo.git("checkout", "-q", "-b", "release")
    repo.write({"pyproject.toml": PYPROJECT})
    repo.commit("chore: release v0.4.1")
    repo.git("checkout", "-q", "-")
    repo.commit("work on the default branch")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-02-01T00:00:00+00:00")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge the release", "release")
    _with_origin(repo)

    merged = merged_bump_date(repo.path, "origin/main", "pyproject.toml", "0.4.1", read_version=READ)

    assert merged is not None
    assert merged.startswith("2026-02-01")


def test_a_stall_is_found_with_signatures_shown(subject: Callable[..., Subject], tmp_path: Path) -> None:
    """The first signature line was read as the commit's date, and the check passed."""
    keygen = shutil.which("ssh-keygen")
    if keygen is None:
        pytest.skip("no ssh-keygen on this machine to sign a commit with")
    key = tmp_path / "key"
    subprocess.run([keygen, "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)  # nosec B603
    repo = subject({"pyproject.toml": PYPROJECT.replace("0.4.1", "0.4.0")}, tag="v0.4.0")
    for name, value in (
        ("gpg.format", "ssh"),
        ("user.signingkey", key.as_posix()),
        ("commit.gpgsign", "true"),
        ("log.showSignature", "true"),
    ):
        repo.git("config", name, value)
    repo.write({"pyproject.toml": PYPROJECT})
    repo.commit("bump")
    assert "gpgsig" in repo.git("cat-file", "commit", "HEAD").stdout
    _with_origin(repo)

    # The skip is caught as well, so that it fails to match: on its own it would skip this test.
    with pytest.raises((AssertionError, pytest.skip.Exception), match="never tagged and never published"):
        _judge(repo, days=10)


def test_a_date_that_cannot_be_read_is_unmeasured(
    subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever else git may print there, it must not read as a pass."""
    repo = _with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0"))
    monkeypatch.setattr(_release_state, "merged_bump_date", lambda *_args, **_kwargs: '"git" signature')

    with pytest.raises(pytest.skip.Exception, match=r"unmeasured: .*is not a date"):
        _judge(repo)


def _clone(subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch, depth: int) -> Subject:
    """Clone a stalled release: a tag, then an old bump, then one recent commit.

    Args:
        subject: The subject factory.
        monkeypatch: Used to date the bump long ago.
        depth: How many commits to fetch. The bump is the second newest.

    Returns:
        The clone, with every tag fetched as ``fetch-tags: true`` would.
    """
    origin = subject({"pyproject.toml": PYPROJECT.replace("0.4.1", "0.3.0")})
    origin.write({"pyproject.toml": PYPROJECT.replace("0.4.1", "0.4.0")})
    origin.commit("chore: release v0.4.0", tag="v0.4.0")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00+00:00")
    origin.write({"pyproject.toml": PYPROJECT})
    origin.commit("chore: release v0.4.1")
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    origin.commit("later work")
    clone = subject(git=False)
    clone.git("clone", "--quiet", "--depth", str(depth), origin.path.as_uri(), ".")
    clone.git("fetch", "--quiet", "--depth", "1", "origin", "refs/tags/*:refs/tags/*")
    return clone


def test_a_history_ending_before_the_bump_is_dated_is_unmeasured(
    subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither the bump alone nor less than it shows what the version was before. One commit more does."""
    said = "unmeasured: shallow clone"
    for depth in (1, 2):
        clone = _clone(subject, monkeypatch, depth)
        clone.passes("test_pyproject", "1 skipped", said, args=("-k", "was_tagged"))
        clone.fails("test_pyproject", said, args=("-k", "was_tagged", "--rhiza-strict"))
        # CI clones shallowly by default, and whether a branch has the tag cannot be seen either.
        clone.passes("test_release_tags", said)

    clone = _clone(subject, monkeypatch, 3)
    assert clone.git("rev-parse", "--is-shallow-repository").stdout.strip() == "true"
    clone.fails("test_pyproject", "never tagged and never published", args=("-k", "was_tagged"))


# Each layer's manifest with a version, and a second number: a dependency pin, or another constant.
LAYERS = [
    ("test_pyproject", "pyproject.toml", '[project]\nversion = "{version}"\ndependencies = ["dep=={other}"]\n'),
    ("test_cargo_toml", "Cargo.toml", '[package]\nversion = "{version}"\n\n[dependencies]\ndep = "{other}"\n'),
    (
        "test_go_module",
        "internal/version/version.go",
        'package version\n\nconst Version = "{version}"\n\nconst Protocol = "{other}"\n',
    ),
]


@pytest.mark.parametrize(("module", "manifest", "template"), LAYERS, ids=["python", "rust", "go"])
def test_only_the_declaration_dates_a_bump(
    subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch, module: str, manifest: str, template: str
) -> None:
    """Not a pin that happens to match it (#165). Each layer reads its version in its own way."""
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00+00:00")
    # The default branch has long pinned 0.9.0, and only the open release PR declares it.
    is_open = _with_origin(subject({manifest: template.format(version="0.8.0", other="0.9.0")}, tag="v0.8.0"))
    is_open.write({manifest: template.format(version="0.9.0", other="0.9.0")})
    is_open.commit("chore: release v0.9.0")
    # The bump merged long ago and was never tagged; today's commit only adds the pin.
    stalled = subject({manifest: template.format(version="0.8.0", other="0.1.0")}, tag="v0.8.0")
    stalled.write({manifest: template.format(version="0.9.0", other="0.1.0")})
    stalled.commit("chore: release v0.9.0")
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    stalled.write({manifest: template.format(version="0.9.0", other="0.9.0")})
    stalled.commit("chore: pin")
    _with_origin(stalled)

    is_open.passes(module, "1 passed", args=("-k", "was_tagged"))
    stalled.fails(module, "1 failed", "has been merged into origin/main", args=("-k", "was_tagged"))


CONTEXT = {"location": "[project].version in pyproject.toml", "consequence": "the next release would misfire."}


def test_a_declared_version_may_not_be_behind_the_tag() -> None:
    """``0.10.0`` is newer than ``0.9.0``. What is no version fails too, instead of raising."""
    for tag, declared in (("v0.2.2", "0.3.0"), ("v0.3.0", "0.3.0"), ("v0.9.0", "0.10.0")):
        assert_declared_version_not_behind_tag(tag, declared, **CONTEXT)

    for tag, declared, said in (
        ("v0.10.0", "0.9.0", "'0.9.0' .*is behind the newest git tag"),
        ("v-not-a-version", "0.3.0", "'v-not-a-version' is not a valid version"),
        ("v0.3.0", "not-a-version", "'not-a-version'.* not a valid version"),
    ):
        with pytest.raises(AssertionError, match=said):
            assert_declared_version_not_behind_tag(tag, declared, **CONTEXT)


def test_newest_tag_picks_highest_valid_version_or_falls_back() -> None:
    """Non-version tags are ignored while any valid version tag exists, else the first tag is kept."""
    assert newest_tag(["v1.0.0-rc1", "v1.0.0", "vendored"]) == "v1.0.0"
    assert newest_tag(["vendored", "v-next"]) == "vendored"
