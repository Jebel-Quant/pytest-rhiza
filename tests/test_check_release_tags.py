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
from typing import TYPE_CHECKING

import pytest

from pytest_rhiza import _release_state
from pytest_rhiza._bumpversion import bumpversion_table, has_bumpversion_section
from pytest_rhiza._release_state import (
    DEFAULT_GRACE_DAYS,
    GRACE_DAYS_ENV,
    assert_release_not_stalled,
    default_branch,
    grace_days,
    merged_bump_date,
    stalled_for,
)
from pytest_rhiza._versions import assert_declared_version_not_behind_tag, toml_version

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


def test_the_grace_period_can_be_changed_but_not_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A typo falls back to the default."""
    for value, days in (("30", 30), ("soon", DEFAULT_GRACE_DAYS), ("", DEFAULT_GRACE_DAYS)):
        monkeypatch.setenv(GRACE_DAYS_ENV, value)
        assert grace_days() == days


class TestDefaultBranch:
    """Naming the default branch, and admitting when git cannot."""

    def test_origin_head_outranks_the_fallback(self, subject: Callable[..., Subject]) -> None:
        """``actions/checkout`` writes ``origin/<branch>`` but never ``origin/HEAD`` (#117)."""
        repo = subject({"pyproject.toml": PYPROJECT})
        assert default_branch(repo.path) is None

        for name in ("master", "main", "develop"):
            repo.git("update-ref", f"refs/remotes/origin/{name}", "HEAD")
            assert default_branch(repo.path) == ("origin/main" if name == "develop" else f"origin/{name}")

        repo.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
        assert default_branch(repo.path) == "origin/develop"

    def test_an_unusable_answer_falls_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Git has to succeed *and* name a branch (#216). Faked, since no repository makes it do either."""
        for status, printed in ((1, "origin/stale\n"), (0, "\n")):
            answers = {"symbolic-ref": subprocess.CompletedProcess([], status, printed, "")}
            found = subprocess.CompletedProcess([], 0, "", "")
            monkeypatch.setattr(
                _release_state, "git", lambda _root, command, *_, known=answers, other=found: known.get(command, other)
            )

            assert default_branch(Path()) == "origin/main"


class TestMergedBumpDate:
    """Finding the commit that wrote the declared version into the manifest."""

    def test_without_such_a_commit_there_is_no_date(self, subject: Callable[..., Subject]) -> None:
        """A version not merged yet, a branch that is not there, and a manifest that cannot be read."""
        repo = _with_origin(subject({"pyproject.toml": PYPROJECT, "broken.toml": "[project"}))

        for ref, manifest, version in (
            ("origin/main", "pyproject.toml", "9.9.9"),
            ("origin/nope", "pyproject.toml", "0.4.1"),
            ("origin/main", "broken.toml", "0.4.1"),
        ):
            assert merged_bump_date(repo.path, ref, manifest, version, read_version=READ) is None

    def test_a_version_written_only_by_a_merge_commit_is_dated(self, subject: Callable[..., Subject]) -> None:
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

    def test_a_version_adopted_without_writing_it_is_dated(self, subject: Callable[..., Subject]) -> None:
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


def test_the_days_since_a_date_are_whole_ones() -> None:
    """What is no date, or names no moment because it has no time zone, has no answer."""
    now = datetime(2026, 8, 25, 12, 0, tzinfo=UTC)

    assert stalled_for("2026-08-21T20:16:41+04:00", now) == 3
    assert stalled_for("last Tuesday", now) is None
    assert stalled_for("2026-08-21T20:16:41", now) is None


class TestAssertReleaseNotStalled:
    """Quiet in every state but the one it exists to catch."""

    def test_a_release_fails_once_the_grace_period_is_over(self, subject: Callable[..., Subject]) -> None:
        """Not on its last day (#216). ``origin/HEAD`` is missing here, as it is in CI (#117)."""
        repo = subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0")
        repo.git("update-ref", "refs/remotes/origin/main", "HEAD")

        _judge(repo, days=grace_days() + 0.1)
        with pytest.raises(AssertionError, match=r"never tagged and never published"):
            _judge(repo, days=grace_days() + 1.1)
        with pytest.raises(AssertionError, match="merged into origin/main for 10 days"):
            _judge(repo, days=10)

    def test_nothing_in_flight_is_quiet(self, subject: Callable[..., Subject]) -> None:
        """Also where git cannot name the default branch, which most local repositories are."""
        # The clone comes first: a skip for the other one would end this test, and hide a failure.
        _judge(_with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.1")), tag="v0.4.1", days=365)
        _judge(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.1"), tag="v0.4.1", days=365)

    def test_an_open_release_pr_is_quiet(self, subject: Callable[..., Subject]) -> None:
        """The bump is not on the default branch yet."""
        repo = _with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0"))
        repo.write({"pyproject.toml": PYPROJECT.replace("0.4.1", "0.5.0")})
        repo.commit("chore: release v0.5.0")

        _judge(repo, declared="0.5.0", days=10)

    def test_no_default_branch_while_in_flight_is_a_skip(self, subject: Callable[..., Subject]) -> None:
        """A quiet return would read as a pass (#117)."""
        repo = subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0")

        with pytest.raises(pytest.skip.Exception, match="cannot name the default branch"):
            _judge(repo, days=10)

    def test_a_malformed_version_is_left_to_the_other_assertion(self, subject: Callable[..., Subject]) -> None:
        """Which reports it already."""
        repo = _with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0"))

        _judge(repo, declared="not-a-version", days=10)
        _judge(repo, tag="vNOPE", days=10)


class TestMergeCommits:
    """The clock starts when the bump reaches the default branch, not when it was written (#196)."""

    @pytest.mark.parametrize("squash", [False, True], ids=["merge-commit", "squash"])
    def test_the_merge_starts_the_clock(
        self,
        subject: Callable[..., Subject],
        monkeypatch: pytest.MonkeyPatch,
        squash: bool,
    ) -> None:
        """A bump from January is judged by the day it merged, with work on both sides."""
        monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00+00:00")
        repo = subject({"pyproject.toml": PYPROJECT.replace("0.4.1", "0.4.0")}, tag="v0.4.0")
        repo.git("checkout", "-q", "-b", "release")
        repo.write({"pyproject.toml": PYPROJECT})
        repo.commit("chore: release v0.4.1")
        repo.git("checkout", "-q", "-")
        repo.write({"other.txt": "work on the default branch\n"})
        repo.commit("other work")
        monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-02-01T00:00:00+00:00")
        if squash:
            repo.git("merge", "-q", "--squash", "release")
            repo.commit("chore: release v0.4.1 (#1)")
        else:
            repo.git("merge", "-q", "--no-ff", "-m", "Merge the release", "release")
        _with_origin(repo)

        def judge(month: int) -> None:
            """Run the assertion as it would run on the second of that month."""
            now = datetime(2026, month, 2, tzinfo=UTC)
            assert_release_not_stalled(
                repo.path, "v0.4.0", "0.4.1", manifest="pyproject.toml", read_version=READ, now=now
            )

        judge(2)
        with pytest.raises(AssertionError, match="merged into origin/main for 29 days"):
            judge(3)


class TestSignedCommits:
    """``log.showSignature`` makes git print lines nobody's ``--format`` asked for (#223)."""

    @pytest.mark.parametrize("shown", ["true", "false"])
    def test_a_stall_is_found_whether_or_not_signatures_are_shown(
        self, subject: Callable[..., Subject], tmp_path: Path, shown: str
    ) -> None:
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
            ("log.showSignature", shown),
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
        self, subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Whatever else git may print there, it must not read as a pass."""
        repo = _with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0"))
        monkeypatch.setattr(_release_state, "merged_bump_date", lambda *_args, **_kwargs: '"git" signature')

        with pytest.raises(pytest.skip.Exception, match=r"unmeasured: .*is not a date"):
            _judge(repo)


class TestShallowClones:
    """A shallow clone's oldest commit seems to have written everything in it (#173)."""

    @staticmethod
    def _clone(subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch, depth: int) -> Subject:
        """Clone a stalled release: a tag, then an old bump, then one recent commit.

        Args:
            subject: The subject factory.
            monkeypatch: Used to date the bump long ago.
            depth: How many commits to fetch. The bump is the second newest.

        Returns:
            The clone, with every tag fetched as ``fetch-tags: true`` would.
        """
        origin = subject({"pyproject.toml": PYPROJECT.replace("0.4.1", "0.4.0")}, tag="v0.4.0")
        monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00+00:00")
        origin.write({"pyproject.toml": PYPROJECT})
        origin.commit("chore: release v0.4.1")
        monkeypatch.delenv("GIT_COMMITTER_DATE")
        origin.commit("later work")
        clone = subject(git=False)
        clone.git("clone", "--quiet", "--depth", str(depth), origin.path.as_uri(), ".")
        clone.git("fetch", "--quiet", "--depth", "1", "origin", "refs/tags/*:refs/tags/*")
        return clone

    @pytest.mark.parametrize("depth", [1, 2])
    def test_a_history_ending_before_the_bump_is_dated_is_unmeasured(
        self, subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch, depth: int
    ) -> None:
        """Neither the bump alone nor less than it shows what the version was before."""
        clone = self._clone(subject, monkeypatch, depth)

        lenient = clone.run("test_pyproject", args=("-k", "was_tagged"))
        strict = clone.run("test_pyproject", args=("-k", "was_tagged", "--rhiza-strict"))

        assert "1 skipped" in lenient.stdout, lenient.stdout
        assert "unmeasured: shallow clone" in lenient.stdout, lenient.stdout
        assert strict.returncode != 0, strict.stdout + strict.stderr

    def test_an_open_release_pr_in_a_shallow_clone_is_quiet(self, subject: Callable[..., Subject]) -> None:
        """The default branch's tip alone settles that the bump has not merged."""
        origin = subject({"pyproject.toml": PYPROJECT.replace("0.4.1", "0.4.0")}, tag="v0.4.0")
        clone = subject(git=False)
        clone.git("clone", "--quiet", "--depth", "1", origin.path.as_uri(), ".")
        branch = default_branch(clone.path)

        assert branch is not None
        assert merged_bump_date(clone.path, branch, "pyproject.toml", "0.4.1", read_version=READ) is None

    def test_a_shallow_clone_that_reaches_past_the_bump_still_fails(
        self, subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With the bump's parent fetched the date is known, so the stall is reported."""
        origin = subject({"pyproject.toml": PYPROJECT.replace("0.4.1", "0.3.0")})
        origin.write({"pyproject.toml": PYPROJECT.replace("0.4.1", "0.4.0")})
        origin.commit("chore: release v0.4.0", tag="v0.4.0")
        monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00+00:00")
        origin.write({"pyproject.toml": PYPROJECT})
        origin.commit("chore: release v0.4.1")
        monkeypatch.delenv("GIT_COMMITTER_DATE")
        clone = subject(git=False)
        clone.git("clone", "--quiet", "--depth", "2", origin.path.as_uri(), ".")

        assert clone.git("rev-parse", "--is-shallow-repository").stdout.strip() == "true"
        result = clone.run("test_pyproject", args=("-k", "was_tagged"))

        assert result.returncode != 0, result.stdout + result.stderr
        assert "never tagged and never published" in result.stdout, result.stdout


# Each layer's manifest with a version declaration and, on another line, a second number:
# a dependency pin, or for Go another constant.
LAYERS = [
    pytest.param(
        "test_pyproject",
        "pyproject.toml",
        '[project]\nname = "demo"\nversion = "{version}"\ndependencies = ["dep=={other}"]\n',
        id="python",
    ),
    pytest.param(
        "test_cargo_toml",
        "Cargo.toml",
        '[package]\nname = "demo"\nversion = "{version}"\n\n[dependencies]\ndep = "{other}"\n',
        id="rust",
    ),
    pytest.param(
        "test_go_module",
        "internal/version/version.go",
        'package version\n\nconst Version = "{version}"\n\nconst Protocol = "{other}"\n',
        id="go",
    ),
]


@pytest.mark.parametrize(("module", "manifest", "template"), LAYERS)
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

    quiet, reported = (repo.run(module, args=("-k", "was_tagged")) for repo in (is_open, stalled))

    assert "1 passed" in quiet.stdout, quiet.stdout
    assert "1 failed" in reported.stdout, reported.stdout
    assert "has been merged into origin/main" in reported.stdout, reported.stdout


CONTEXT = {"location": "[project].version in pyproject.toml", "consequence": "the next release would misfire."}


def test_ahead_of_the_tag_or_equal_is_fine() -> None:
    """A release in flight, and the time between two. ``0.10.0`` is newer than ``0.9.0``."""
    for tag, declared in (("v0.2.2", "0.3.0"), ("v0.3.0", "0.3.0"), ("v0.9.0", "0.10.0")):
        assert_declared_version_not_behind_tag(tag, declared, **CONTEXT)


def test_behind_the_tag_is_reported() -> None:
    """With both versions, the place, and what would happen."""
    with pytest.raises(AssertionError, match="is behind the newest git tag") as failure:
        assert_declared_version_not_behind_tag("v0.10.0", "0.9.0", **CONTEXT)

    assert all(text in str(failure.value) for text in ("'0.9.0'", "'v0.10.0'", *CONTEXT.values()))


def test_unparseable_versions_fail_as_assertions() -> None:
    """An ``InvalidVersion`` would read as an error in the check."""
    for tag, declared in (("v-not-a-version", "0.3.0"), ("v0.3.0", "not-a-version")):
        with pytest.raises(AssertionError, match="not a valid version"):
            assert_declared_version_not_behind_tag(tag, declared, **CONTEXT)


def test_only_a_table_is_a_bumpversion_config(tmp_path: Path) -> None:
    """The two functions agree on that."""
    path = tmp_path / "pyproject.toml"
    cases: dict[str, dict[str, object]] = {
        "[tool.bumpversion]\ncommit = false\n": {"commit": False},
        '[project]\nname = "x"\n': {},
        '[tool]\nbumpversion = "yes"\n': {},
    }

    for body, table in cases.items():
        path.write_text(body, encoding="utf-8")
        assert bumpversion_table(path) == table
        assert has_bumpversion_section(path) is bool(table)
