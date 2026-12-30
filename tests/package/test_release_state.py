"""Unit tests for ``_release_state``: the bound on how long a release may stay in flight.

``_versions`` permits the declared version to lead the newest tag, because that is what a
release in flight looks like (#62). ``_release_state`` bounds how long it may lead for
(#85). Both halves matter here: a release that is genuinely in flight must stay green, and
one that stopped must go red, so most of these tests are about the *quiet* paths.

The git-backed functions are exercised against real throwaway repositories from the
``subject`` factory rather than against a mocked ``git``, for the same reason the checks
are: what is being asserted is what git actually answers.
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
from pytest_rhiza._release_state import (
    DEFAULT_GRACE_DAYS,
    GRACE_DAYS_ENV,
    assert_release_not_stalled,
    default_branch,
    grace_days,
    merged_bump_date,
    stalled_for,
)
from pytest_rhiza._versions import toml_version

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

PYPROJECT = """
[project]
name = "demo"
version = "0.4.1"
"""

READ = partial(toml_version, "project")
"""How the Python layer reads its version, which is the one these unit tests use."""


def _with_origin(repo: Subject) -> Subject:
    """Give a subject an ``origin/HEAD`` without giving it a remote.

    ``default_branch`` reads ``refs/remotes/origin/HEAD``, which a bare ``git init`` never
    writes. Creating the two refs by hand is enough and avoids a second repository: what
    is under test is the lookup, not git's clone machinery.

    Args:
        repo: The subject to annotate.

    Returns:
        The same subject, now with ``origin/HEAD`` pointing at ``origin/main``.
    """
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    repo.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    return repo


class TestGraceDays:
    """The bound is a default with an environment override, like the process timeouts."""

    def test_the_default_applies_when_nothing_is_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """An unset variable means the default rather than no bound at all."""
        monkeypatch.delenv(GRACE_DAYS_ENV, raising=False)
        assert grace_days() == DEFAULT_GRACE_DAYS

    def test_a_slower_cadence_can_raise_it(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A project that genuinely releases less often is the case the knob exists for."""
        monkeypatch.setenv(GRACE_DAYS_ENV, "30")
        assert grace_days() == 30

    def test_a_typo_falls_back_rather_than_removing_the_bound(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A misspelled value must not be able to disable the check silently."""
        monkeypatch.setenv(GRACE_DAYS_ENV, "soon")
        assert grace_days() == DEFAULT_GRACE_DAYS


class TestDefaultBranch:
    """Naming the default branch, and admitting when git cannot."""

    def test_it_reads_origin_head(self, subject: Callable[..., Subject]) -> None:
        """The ordinary case: a clone has origin/HEAD and it names the default branch."""
        repo = _with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0"))

        assert default_branch(repo.path) == "origin/main"

    def test_a_repository_without_a_remote_answers_none(self, subject: Callable[..., Subject]) -> None:
        """`git init` writes no remote-tracking refs at all, and that is unjudgeable."""
        repo = subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0")

        assert default_branch(repo.path) is None

    @pytest.mark.parametrize("name", ["main", "master"])
    def test_a_ci_checkout_without_origin_head_falls_back(self, subject: Callable[..., Subject], name: str) -> None:
        """`actions/checkout` writes `origin/<branch>` but never `origin/HEAD` (#117)."""
        repo = subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0")
        repo.git("update-ref", f"refs/remotes/origin/{name}", "HEAD")

        assert default_branch(repo.path) == f"origin/{name}"

    def test_origin_head_outranks_the_fallback(self, subject: Callable[..., Subject]) -> None:
        """A clone's own answer wins over a guessed name, so a `develop` default holds."""
        repo = subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0")
        repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
        repo.git("update-ref", "refs/remotes/origin/develop", "HEAD")
        repo.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")

        assert default_branch(repo.path) == "origin/develop"

    @pytest.mark.parametrize(("status", "printed"), [(1, "origin/stale\n"), (0, "\n")], ids=["failed", "silent"])
    def test_an_unusable_answer_falls_back(self, monkeypatch: pytest.MonkeyPatch, status: int, printed: str) -> None:
        """Git has to succeed *and* name a branch; either alone is no answer (#216).

        Faked, because no repository makes a real git do either on demand.
        """

        def _git(_root: object, command: str, *_args: str) -> subprocess.CompletedProcess[str]:
            """Answer the lookup of origin/HEAD unusably, and find every ref asked for."""
            if command == "symbolic-ref":
                return subprocess.CompletedProcess([], status, stdout=printed, stderr="")
            return subprocess.CompletedProcess([], 0, stdout="", stderr="")

        monkeypatch.setattr(_release_state, "git", _git)

        assert default_branch(Path()) == "origin/main"


class TestMergedBumpDate:
    """Finding the commit that wrote the declared version into the manifest."""

    def test_it_finds_the_commit_that_introduced_the_version(self, subject: Callable[..., Subject]) -> None:
        """The newest commit whose manifest declares the version when its parent's does not."""
        repo = _with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0"))

        found = merged_bump_date(repo.path, "origin/main", "pyproject.toml", "0.4.1", read_version=READ)

        assert found is not None
        assert stalled_for(found, datetime.now(UTC)) == 0

    def test_a_version_never_written_to_the_manifest_answers_none(self, subject: Callable[..., Subject]) -> None:
        """Nothing on the default branch introduced it, which is phase A still in flight."""
        repo = _with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0"))

        assert merged_bump_date(repo.path, "origin/main", "pyproject.toml", "9.9.9", read_version=READ) is None

    def test_a_ref_git_cannot_resolve_answers_none(self, subject: Callable[..., Subject]) -> None:
        """A branch that does not exist is unjudgeable, not a stalled release."""
        repo = subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0")

        assert merged_bump_date(repo.path, "origin/nope", "pyproject.toml", "0.4.1", read_version=READ) is None

    def test_a_malformed_manifest_answers_none(self, subject: Callable[..., Subject]) -> None:
        """A default branch whose manifest does not parse declares nothing to date."""
        repo = _with_origin(subject({"pyproject.toml": "[project"}, tag="v0.4.0"))

        assert merged_bump_date(repo.path, "origin/main", "pyproject.toml", "0.4.1", read_version=READ) is None

    def test_a_version_written_only_by_a_merge_commit_is_dated(self, subject: Callable[..., Subject]) -> None:
        """Plain ``git log`` shows no diff for a merge, so a bump made inside one went undated."""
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


class TestStalledFor:
    """Reading git's committer date, and refusing the values it cannot have written."""

    def test_whole_days_elapsed(self) -> None:
        """The number in the failure message is whole days, not a fraction."""
        now = datetime(2026, 8, 25, 12, 0, tzinfo=UTC)

        assert stalled_for("2026-08-21T20:16:41+04:00", now) == 3

    def test_an_unparseable_date_is_unjudgeable(self) -> None:
        """Something git could not have written means no verdict, rather than a failure."""
        assert stalled_for("last Tuesday", datetime.now(UTC)) is None

    def test_a_naive_timestamp_is_unjudgeable(self) -> None:
        """Comparing naive to aware raises; a naive stamp also names no actual moment."""
        assert stalled_for("2026-08-21T20:16:41", datetime.now(UTC)) is None


class TestAssertReleaseNotStalled:
    """The assertion itself: quiet in every state but the one it exists to catch."""

    def test_a_bump_merged_long_ago_and_never_tagged_fails(self, subject: Callable[..., Subject]) -> None:
        """The #85 state: phase A merged, phase B never ran, and nothing said so."""
        repo = _with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0"))
        later = datetime.now(UTC) + timedelta(days=10)

        with pytest.raises(AssertionError, match="never tagged and never published"):
            assert_release_not_stalled(
                repo.path, "v0.4.0", "0.4.1", manifest="pyproject.toml", read_version=READ, now=later
            )

    def test_a_release_merged_moments_ago_is_still_in_flight(self, subject: Callable[..., Subject]) -> None:
        """Phase B follows a merge by minutes, and that window must stay green."""
        repo = _with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0"))

        assert_release_not_stalled(repo.path, "v0.4.0", "0.4.1", manifest="pyproject.toml", read_version=READ)

    def test_the_last_day_of_the_grace_period_still_passes(self, subject: Callable[..., Subject]) -> None:
        """A release fails once it is older than the grace period, not when it is as old (#216)."""
        repo = _with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0"))
        check = partial(
            assert_release_not_stalled, repo.path, "v0.4.0", "0.4.1", manifest="pyproject.toml", read_version=READ
        )
        last_day = datetime.now(UTC) + timedelta(days=grace_days(), hours=1)

        check(now=last_day)
        with pytest.raises(AssertionError, match="never tagged and never published"):
            check(now=last_day + timedelta(days=1))

    def test_the_steady_state_is_quiet(self, subject: Callable[..., Subject]) -> None:
        """Declared equals the newest tag: no release in flight, nothing to bound."""
        repo = _with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.1"))
        later = datetime.now(UTC) + timedelta(days=365)

        assert_release_not_stalled(
            repo.path, "v0.4.1", "0.4.1", manifest="pyproject.toml", read_version=READ, now=later
        )

    def test_an_open_release_pr_is_quiet(self, subject: Callable[..., Subject]) -> None:
        """While the bump is only on the PR branch it is not on the default branch."""
        repo = subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0")
        repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
        repo.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        repo.write({"pyproject.toml": PYPROJECT.replace("0.4.1", "0.5.0")})
        repo.commit("chore: release v0.5.0")
        later = datetime.now(UTC) + timedelta(days=10)

        # origin/main still points at the seed commit, so 0.5.0 is not merged.
        assert_release_not_stalled(
            repo.path, "v0.4.0", "0.5.0", manifest="pyproject.toml", read_version=READ, now=later
        )

    def test_a_stall_in_a_ci_checkout_fails(self, subject: Callable[..., Subject]) -> None:
        """The #117 shape: `origin/main` but no `origin/HEAD`, as `actions/checkout` leaves it.

        Until #117 this returned quietly, so the check passed on every CI run while
        pytest-rhiza's own 0.7.1 sat untagged for 24 days.
        """
        repo = subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0")
        repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
        later = datetime.now(UTC) + timedelta(days=10)

        with pytest.raises(AssertionError, match="merged into origin/main for 10 days"):
            assert_release_not_stalled(
                repo.path, "v0.4.0", "0.4.1", manifest="pyproject.toml", read_version=READ, now=later
            )

    def test_no_default_branch_while_in_flight_skips_rather_than_passes(self, subject: Callable[..., Subject]) -> None:
        """Nothing to judge is a skip, which the no-skip guard can see; a return was not (#117)."""
        repo = subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0")
        later = datetime.now(UTC) + timedelta(days=10)

        with pytest.raises(pytest.skip.Exception, match="cannot name the default branch"):
            assert_release_not_stalled(
                repo.path, "v0.4.0", "0.4.1", manifest="pyproject.toml", read_version=READ, now=later
            )

    def test_no_default_branch_in_the_steady_state_is_still_quiet(self, subject: Callable[..., Subject]) -> None:
        """With no release in flight there is nothing to judge, so no skip: most repos live here."""
        repo = subject({"pyproject.toml": PYPROJECT}, tag="v0.4.1")
        later = datetime.now(UTC) + timedelta(days=10)

        assert_release_not_stalled(
            repo.path, "v0.4.1", "0.4.1", manifest="pyproject.toml", read_version=READ, now=later
        )

    def test_a_malformed_version_is_left_to_the_other_assertion(self, subject: Callable[..., Subject]) -> None:
        """`assert_declared_version_not_behind_tag` reports these; two reports is noise."""
        repo = _with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0"))

        assert_release_not_stalled(repo.path, "v0.4.0", "not-a-version", manifest="pyproject.toml", read_version=READ)
        assert_release_not_stalled(repo.path, "vNOPE", "0.4.1", manifest="pyproject.toml", read_version=READ)


class TestMergeCommits:
    """The clock starts when the bump reaches the default branch, not when it was written (#196)."""

    @pytest.mark.parametrize("squash", [False, True], ids=["merge-commit", "squash"])
    @pytest.mark.parametrize(("merged", "stalled"), [("2026-03-01", False), ("2026-02-01", True)])
    def test_the_merge_starts_the_clock(
        self,
        subject: Callable[..., Subject],
        monkeypatch: pytest.MonkeyPatch,
        squash: bool,
        merged: str,
        stalled: bool,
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
        monkeypatch.setenv("GIT_COMMITTER_DATE", f"{merged}T00:00:00+00:00")
        if squash:
            repo.git("merge", "-q", "--squash", "release")
            repo.commit("chore: release v0.4.1 (#1)")
        else:
            repo.git("merge", "-q", "--no-ff", "-m", "Merge the release", "release")
        _with_origin(repo)
        now = datetime(2026, 3, 2, tzinfo=UTC)

        def judge() -> None:
            """Run the assertion as it would run on the second of March."""
            assert_release_not_stalled(
                repo.path, "v0.4.0", "0.4.1", manifest="pyproject.toml", read_version=READ, now=now
            )

        if stalled:
            with pytest.raises(AssertionError, match="merged into origin/main for 29 days"):
                judge()
        else:
            judge()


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
            assert_release_not_stalled(
                repo.path,
                "v0.4.0",
                "0.4.1",
                manifest="pyproject.toml",
                read_version=READ,
                now=datetime.now(UTC) + timedelta(days=10),
            )

    def test_a_date_that_cannot_be_read_is_unmeasured(
        self, subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Whatever else git may print there, it must not read as a pass."""
        repo = _with_origin(subject({"pyproject.toml": PYPROJECT}, tag="v0.4.0"))
        monkeypatch.setattr(_release_state, "merged_bump_date", lambda *_args, **_kwargs: '"git" signature')

        with pytest.raises(pytest.skip.Exception, match=r"unmeasured: .*is not a date"):
            assert_release_not_stalled(repo.path, "v0.4.0", "0.4.1", manifest="pyproject.toml", read_version=READ)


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
class TestTheSameNumberElsewhereInTheManifest:
    """Only the declaration dates a bump, not a pin that happens to match it (#165).

    Run through the installed checks, so each layer's own way of reading its version is
    what gets exercised.
    """

    def test_an_old_pin_does_not_fail_an_open_release_pr(
        self,
        subject: Callable[..., Subject],
        monkeypatch: pytest.MonkeyPatch,
        module: str,
        manifest: str,
        template: str,
    ) -> None:
        """The default branch has long pinned 0.9.0, and only the PR declares it."""
        monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00+00:00")
        repo = _with_origin(subject({manifest: template.format(version="0.8.0", other="0.9.0")}, tag="v0.8.0"))
        repo.write({manifest: template.format(version="0.9.0", other="0.9.0")})
        repo.commit("chore: release v0.9.0")

        result = repo.run(module, args=("-k", "was_tagged"))

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout

    def test_a_new_pin_does_not_restart_the_clock_on_a_stall(
        self,
        subject: Callable[..., Subject],
        monkeypatch: pytest.MonkeyPatch,
        module: str,
        manifest: str,
        template: str,
    ) -> None:
        """The bump merged long ago and was never tagged; today's commit only adds a pin."""
        monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00+00:00")
        repo = subject({manifest: template.format(version="0.8.0", other="0.1.0")}, tag="v0.8.0")
        repo.write({manifest: template.format(version="0.9.0", other="0.1.0")})
        repo.commit("chore: release v0.9.0")
        monkeypatch.delenv("GIT_COMMITTER_DATE")
        repo.write({manifest: template.format(version="0.9.0", other="0.9.0")})
        repo.commit("chore: pin")
        _with_origin(repo)

        result = repo.run(module, args=("-k", "was_tagged"))

        assert result.returncode != 0, result.stdout + result.stderr
        assert "1 failed" in result.stdout, result.stdout
        assert "has been merged into origin/main" in result.stdout, result.stdout
