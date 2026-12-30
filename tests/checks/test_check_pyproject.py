"""Subject-repository tests for ``checks/test_pyproject.py``.

Every test here builds a throwaway repository, runs the installed check against it with
the command line a consumer uses, and asserts what the check *said*. The pairing is
deliberate and is what issue #10 asked for: a sound subject proves the check passes
something legitimate, and a broken subject proves it would have caught the defect. A
check that only ever meets a sound subject is indistinguishable from one that asserts
nothing.

The count assertions matter as much as the exit statuses, for the reason
``test_checks.py`` gives: a check module whose collection silently produced nothing
reports success, and "0 passed" is the shape that failure takes.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest
from conftest import RHIZA_MANAGED

if TYPE_CHECKING:  # pragma: no cover - import only for the fixture's type
    from conftest import Subject

# A manifest that satisfies every assertion in the module. Deliberately spelled out in
# full rather than built from the sound copy by mutation: the broken subjects below are
# each one edit away from this, and that edit is the point of the test.
SOUND_PYPROJECT = """
[project]
name = "demo"
version = "1.2.3"
description = "A demonstration project"
readme = "README.md"
requires-python = ">=3.11"
license = "MIT"
authors = [{ name = "Demo Author" }]
classifiers = ["Programming Language :: Python :: 3.11"]

[project.urls]
Homepage = "https://example.com/demo"
Repository = "https://example.com/demo"

[dependency-groups]
test = ["pytest>=8.1"]

[tool.bumpversion]
allow_dirty = false
commit = false
tag = false
"""

# Every test in the module, for the sound case. Asserted as a number so that a check
# lost to a collection change shows up here rather than passing quietly.
TOTAL_CHECKS = 28

# How many of those are about a *written* version and therefore skip on a project that
# derives it from the VCS: the semver shape, the three bump-config assertions, and the two
# tag-agreement ones. Asserted as a number for the same reason as TOTAL_CHECKS, and
# separately from it so that a new assertion taking the `static_version` fixture is visible
# as a change to this line rather than absorbed into the total.
DYNAMIC_VERSION_SKIPS = 6


class TestSoundSubject:
    """A manifest carrying everything the check asks for passes all of it."""

    def test_a_complete_manifest_passes_every_check(self, subject: Callable[..., Subject]) -> None:
        """The reference case: nothing skipped, nothing failed."""
        repo = subject({"pyproject.toml": SOUND_PYPROJECT, "README.md": "# Demo\n", **RHIZA_MANAGED}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode == 0, result.stdout + result.stderr
        assert f"{TOTAL_CHECKS} passed" in result.stdout, result.stdout


class TestMissingManifest:
    """With no pyproject.toml the check reports its absence rather than skipping away."""

    def test_a_repository_without_a_manifest_is_reported(self, subject: Callable[..., Subject]) -> None:
        """The existence assertion fires, and the rest skip on the missing file."""
        repo = subject({"README.md": "# Demo\n"}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "pyproject.toml not found at project root" in result.stdout, result.stdout

    def test_a_manifest_without_a_project_table_fails_loudly(self, subject: Callable[..., Subject]) -> None:
        """``[project]`` missing is a failure, not a skip — the fixture calls fail()."""
        repo = subject({"pyproject.toml": '[tool.other]\nkey = "value"\n'}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "missing a [project] table" in result.stdout, result.stdout


class TestFieldsTheBackendSupplies:
    """PEP 621 lets a manifest list a field in ``dynamic`` instead of writing it (#227)."""

    # The lines of the sound manifest to drop, and how many tests of their values then skip.
    WRITTEN = {
        "description": ('description = "A demonstration project"\n', 1),
        "readme": ('readme = "README.md"\n', 0),
        "requires-python": ('requires-python = ">=3.11"\n', 1),
        "license": ('license = "MIT"\n', 0),
        "authors": ('authors = [{ name = "Demo Author" }]\n', 1),
    }

    @pytest.mark.parametrize("field", WRITTEN)
    def test_a_listed_field_counts_as_declared(self, subject: Callable[..., Subject], field: str) -> None:
        """Flit does this for the description, which failed as missing."""
        line, skips = self.WRITTEN[field]
        manifest = SOUND_PYPROJECT.replace(line, f'dynamic = ["{field}"]\n')
        repo = subject({"pyproject.toml": manifest, **RHIZA_MANAGED}, tag="v1.2.3")

        result = repo.run("test_pyproject", args=("--rhiza-strict",))

        assert result.returncode == 0, result.stdout + result.stderr
        assert f"{TOTAL_CHECKS - skips} passed" in result.stdout, result.stdout

    def test_urls_may_be_listed_too(self, subject: Callable[..., Subject]) -> None:
        """The table is required as well, though not in the same list of fields."""
        start, end = SOUND_PYPROJECT.index("[project.urls]"), SOUND_PYPROJECT.index("[dependency-groups]")
        manifest = (SOUND_PYPROJECT[:start] + SOUND_PYPROJECT[end:]).replace(
            "[project]\n", '[project]\ndynamic = ["urls"]\n'
        )
        repo = subject({"pyproject.toml": manifest, **RHIZA_MANAGED}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode == 0, result.stdout + result.stderr

    @pytest.mark.parametrize("field", WRITTEN)
    def test_a_field_neither_written_nor_listed_still_fails(self, subject: Callable[..., Subject], field: str) -> None:
        """Listing another field excuses nothing."""
        manifest = SOUND_PYPROJECT.replace(self.WRITTEN[field][0], 'dynamic = ["keywords"]\n')
        repo = subject({"pyproject.toml": manifest, **RHIZA_MANAGED}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert f"missing required field '{field}'" in result.stdout, result.stdout
        # The test of its value fails as well, for a field that has one.
        assert f"{1 + self.WRITTEN[field][1]} failed" in result.stdout, result.stdout

    def test_the_name_has_to_be_written(self, subject: Callable[..., Subject]) -> None:
        """The standard does not allow a dynamic name."""
        manifest = SOUND_PYPROJECT.replace('name = "demo"\n', 'dynamic = ["name"]\n', 1)
        repo = subject({"pyproject.toml": manifest, **RHIZA_MANAGED}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "missing required field 'name'" in result.stdout, result.stdout


class TestRequiredFields:
    """The field assertions have to fail on a manifest that omits them."""

    def test_a_manifest_missing_required_fields_reports_each_one(self, subject: Callable[..., Subject]) -> None:
        """One failure per absent field, so the report names all of them at once."""
        repo = subject({"pyproject.toml": '[project]\nname = "demo"\n'}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        for field in ("description", "readme", "requires-python", "license", "authors"):
            assert f"missing required field '{field}'" in result.stdout, result.stdout
        # `version` is not in that list, because it is required *either* way. It is
        # reported by its own assertion, in the words a reader can act on -- write one, or
        # derive it.
        assert "[project] declares no version" in result.stdout, result.stdout

    def test_a_non_semver_version_is_rejected(self, subject: Callable[..., Subject]) -> None:
        """``1.2`` is not MAJOR.MINOR.PATCH, whatever pip makes of it."""
        repo = subject({"pyproject.toml": SOUND_PYPROJECT.replace('version = "1.2.3"', 'version = "1.2"')})

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "does not follow semver" in result.stdout, result.stdout

    def test_blank_strings_do_not_count_as_present(self, subject: Callable[..., Subject]) -> None:
        """A key whose value is whitespace is the same defect as a missing key."""
        manifest = (
            SOUND_PYPROJECT.replace('name = "demo"', 'name = "   "')
            .replace('description = "A demonstration project"', 'description = "  "')
            .replace('requires-python = ">=3.11"', 'requires-python = " "')
            .replace('authors = [{ name = "Demo Author" }]', 'authors = [{ email = "nobody@example.com" }]')
        )
        repo = subject({"pyproject.toml": manifest})

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "must be a non-empty string" in result.stdout, result.stdout
        assert "must have a non-empty 'name'" in result.stdout, result.stdout


class TestAbsentTables:
    """What a manifest leaves out is a failure when it is required and a skip when not."""

    def test_absent_tables_are_reported_once(self, subject: Callable[..., Subject]) -> None:
        """A missing required table is one failure, and the tests of its content skip.

        The asymmetry is the check's design, not an accident: ``[project.urls]`` being
        absent is reported by ``test_urls_table_present`` while the two entry assertions
        skip, because "no table" and "table without Homepage" are different defects.
        """
        manifest = """
        [project]
        name = "demo"
        version = "1.2.3"
        description = "A demonstration project"
        readme = "README.md"
        requires-python = ">=3.11"
        license = "MIT"
        authors = [{ name = "Demo Author" }]

        [tool.bumpversion]
        commit = false
        tag = false
        """
        repo = subject({"pyproject.toml": manifest, **RHIZA_MANAGED}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "missing a [project.urls] table" in result.stdout, result.stdout
        assert "missing a [dependency-groups] table" in result.stdout, result.stdout
        assert "2 failed" in result.stdout, result.stdout
        # Homepage + Repository, the Python classifier, and pytest in the test group.
        # Classifiers are optional, so nothing fails for them (#204).
        assert "4 skipped" in result.stdout, result.stdout

    def test_empty_url_entries_are_rejected(self, subject: Callable[..., Subject]) -> None:
        """A present-but-blank Homepage is worse than an absent one — it looks configured."""
        manifest = SOUND_PYPROJECT.replace('Homepage = "https://example.com/demo"', 'Homepage = "  "')
        repo = subject({"pyproject.toml": manifest}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "'Homepage' must be non-empty" in result.stdout, result.stdout

    def test_a_deprecated_license_classifier_is_rejected(self, subject: Callable[..., Subject]) -> None:
        """PyPI deprecated the trove classifiers in favour of the SPDX expression."""
        manifest = SOUND_PYPROJECT.replace(
            'classifiers = ["Programming Language :: Python :: 3.11"]',
            'classifiers = ["Programming Language :: Python :: 3.11", "License :: OSI Approved :: MIT License"]',
        )
        repo = subject({"pyproject.toml": manifest}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "must not include any deprecated 'License :: ' entry" in result.stdout, result.stdout

    @pytest.mark.parametrize(
        ("groups", "expected"),
        [
            ('base = ["pytest>=8"]\ntest = [{include-group = "base"}]', None),
            ('a = ["pytest"]\nb = [{include-group = "a"}]\ntest = ["ruff", {include-group = "b"}]', None),
            ('Base_Deps = ["pytest"]\ntest = [{include-group = "base-deps"}]', None),
            ('base = ["ruff"]\ntest = [{include-group = "base"}]', "must list pytest as a dependency"),
            ('test = ["pytest", {include-group = "gone"}]', "'gone' is included but not declared"),
            (
                'a = [{include-group = "test"}]\ntest = ["pytest", {include-group = "a"}]',
                "test -> a -> test is a cycle",
            ),
            ('test = "pytest"', "'test' is not a list"),
            ('test = [{other = "ruff"}]', "must list pytest as a dependency"),
        ],
        ids=["direct", "nested", "normalised-name", "no-pytest", "unknown", "cycle", "not-a-list", "unknown-table"],
    )
    def test_included_groups_are_followed(
        self, subject: Callable[..., Subject], groups: str, expected: str | None
    ) -> None:
        """PEP 735 lets a group include another, which read as a group without pytest (#197)."""
        manifest = f'[project]\nname = "demo"\nversion = "1.2.3"\n\n[dependency-groups]\n{groups}\n'
        repo = subject({"pyproject.toml": manifest}, tag="v1.2.3")

        result = repo.run("test_pyproject", args=("-k", "test_group_includes_pytest"))

        if expected is None:
            assert result.returncode == 0, result.stdout + result.stderr
            assert "1 passed" in result.stdout, result.stdout
        else:
            assert result.returncode != 0, result.stdout + result.stderr
            assert expected in result.stdout, result.stdout

    def test_a_test_group_without_pytest_is_rejected(self, subject: Callable[..., Subject]) -> None:
        """``make test`` has to find pytest somewhere, which is the group's only job."""
        manifest = SOUND_PYPROJECT.replace('test = ["pytest>=8.1"]', 'test = ["coverage"]')
        repo = subject({"pyproject.toml": manifest}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "must list pytest as a dependency" in result.stdout, result.stdout


class TestBumpversionDiscovery:
    """The #1453 family: bump-my-version must find the right config, not fall back."""

    def test_no_config_anywhere_is_reported_with_the_search_list(self, subject: Callable[..., Subject]) -> None:
        """The failure has to name the four filenames, since that list *is* the rule."""
        manifest = SOUND_PYPROJECT.replace("[tool.bumpversion]\nallow_dirty = false\ncommit = false\ntag = false\n", "")
        repo = subject({"pyproject.toml": manifest}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "no bumpversion config was found" in result.stdout, result.stdout
        assert ".bumpversion.toml, .bumpversion.cfg, setup.cfg, pyproject.toml" in result.stdout, result.stdout

    def test_a_leftover_cfg_toml_earns_the_extra_hint(self, subject: Callable[..., Subject]) -> None:
        """``.rhiza/.cfg.toml`` predates the fix and is never discovered; say so."""
        manifest = SOUND_PYPROJECT.replace("[tool.bumpversion]\nallow_dirty = false\ncommit = false\ntag = false\n", "")
        repo = subject(
            {"pyproject.toml": manifest, ".rhiza/.cfg.toml": '[tool.bumpversion]\ncurrent_version = "1.2.3"\n'},
            tag="v1.2.3",
        )

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "A leftover .rhiza/.cfg.toml is present" in result.stdout, result.stdout

    def test_a_toml_config_shadowing_pyproject_is_reported(self, subject: Callable[..., Subject]) -> None:
        """``.bumpversion.toml`` is searched first, which detaches the bump from the manifest."""
        repo = subject(
            {"pyproject.toml": SOUND_PYPROJECT, ".bumpversion.toml": "[tool.bumpversion]\ncommit = false\n"},
            tag="v1.2.3",
        )

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "is searched before pyproject.toml" in result.stdout, result.stdout

    def test_an_ini_config_shadowing_pyproject_is_reported(self, subject: Callable[..., Subject]) -> None:
        """The ``.cfg`` form is detected by text, since it is INI rather than TOML."""
        repo = subject(
            {"pyproject.toml": SOUND_PYPROJECT, ".bumpversion.cfg": "[bumpversion]\ncurrent_version = 1.2.3\n"},
            tag="v1.2.3",
        )

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "'.bumpversion.cfg'" in result.stdout, result.stdout

    def test_an_unparseable_config_counts_as_absent(self, subject: Callable[..., Subject]) -> None:
        """Malformed TOML is not a shadowing config, so the sound manifest still wins.

        The alternative reading — treating a file that cannot be parsed as present —
        would report the *wrong* defect: the repo's problem is the broken file, and the
        bumpversion table in pyproject.toml is genuinely still the one that runs.
        """
        repo = subject(
            {"pyproject.toml": SOUND_PYPROJECT, ".bumpversion.toml": "this is not = = toml\n", **RHIZA_MANAGED},
            tag="v1.2.3",
        )

        result = repo.run("test_pyproject")

        assert result.returncode == 0, result.stdout + result.stderr
        assert f"{TOTAL_CHECKS} passed" in result.stdout, result.stdout

    def test_a_stale_current_version_is_reported(self, subject: Callable[..., Subject]) -> None:
        """``current_version`` duplicates ``[project].version`` and then drifts from it."""
        manifest = SOUND_PYPROJECT.replace(
            "[tool.bumpversion]\nallow_dirty = false",
            '[tool.bumpversion]\ncurrent_version = "1.0.0"\nallow_dirty = false',
        )
        repo = subject({"pyproject.toml": manifest}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "bumping from the stale value cannot match" in result.stdout, result.stdout

    def test_committing_and_tagging_from_the_bump_is_reported(self, subject: Callable[..., Subject]) -> None:
        """``/rhiza:release`` owns both, so a config doing them adds a duplicate tag."""
        manifest = SOUND_PYPROJECT.replace("commit = false\ntag = false", "commit = true\ntag = true")
        repo = subject({"pyproject.toml": manifest, **RHIZA_MANAGED}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "must be false: the release flow commits and tags" in result.stdout, result.stdout

    def test_committing_and_tagging_is_fine_without_the_rhiza_release_flow(
        self, subject: Callable[..., Subject]
    ) -> None:
        """Outside rhiza, bump-my-version's own default — commit and tag — is legitimate (#144).

        A *not applicable* skip, so it stays green under ``--rhiza-strict`` too.
        """
        manifest = SOUND_PYPROJECT.replace("commit = false\ntag = false", "commit = true\ntag = true")
        repo = subject({"pyproject.toml": manifest}, tag="v1.2.3")

        result = repo.run("test_pyproject", args=("--rhiza-strict",), env={"RHIZA_RELEASE_FLOW": ""})

        assert result.returncode == 0, result.stdout + result.stderr
        assert "the rhiza release workflow is not declared" in result.stdout, result.stdout

    def test_the_variable_declares_the_rhiza_release_flow(self, subject: Callable[..., Subject]) -> None:
        """``RHIZA_RELEASE_FLOW`` switches the rule on for a repo with no rhiza pointer."""
        manifest = SOUND_PYPROJECT.replace("commit = false\ntag = false", "commit = true\ntag = true")
        repo = subject({"pyproject.toml": manifest}, tag="v1.2.3")

        result = repo.run("test_pyproject", env={"RHIZA_RELEASE_FLOW": "yes"})

        assert result.returncode != 0
        assert "must be false: the release flow commits and tags" in result.stdout, result.stdout

    def test_a_false_variable_does_not_declare_it(self, subject: Callable[..., Subject]) -> None:
        """``0`` is off, the same as ``RHIZA_STRICT``: one parser for every switch."""
        manifest = SOUND_PYPROJECT.replace("commit = false\ntag = false", "commit = true\ntag = true")
        repo = subject({"pyproject.toml": manifest}, tag="v1.2.3")

        result = repo.run("test_pyproject", env={"RHIZA_RELEASE_FLOW": "0"})

        assert result.returncode == 0, result.stdout + result.stderr

    def test_a_dynamic_version_skips_the_bump_assertions(self, subject: Callable[..., Subject]) -> None:
        """With no written version there is no location to bump, so there is nothing to assert.

        The whole manifest passes now, where it used to fail on ``version`` being a
        required field. The six assertions about a written version skip with a reason
        rather than judging a string that does not exist.
        """
        manifest = SOUND_PYPROJECT.replace('version = "1.2.3"', 'dynamic = ["version"]')
        repo = subject({"pyproject.toml": manifest, "README.md": "# Demo\n", **RHIZA_MANAGED}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "no written version to compare against git" in result.stdout, result.stdout
        assert f"{TOTAL_CHECKS - DYNAMIC_VERSION_SKIPS} passed" in result.stdout, result.stdout
        assert f"{DYNAMIC_VERSION_SKIPS} skipped" in result.stdout, result.stdout

    def test_a_manifest_declaring_no_version_at_all_is_reported(self, subject: Callable[..., Subject]) -> None:
        """Neither written nor dynamic is the one case that must still fail.

        The pair to the test above, and the reason ``_is_dynamic`` reads the
        ``dynamic`` list rather than inferring from an absent ``version``: without this,
        making the six assertions skip on a missing version would have excused a manifest
        that simply forgot the field, and a wheel cannot be built from one.
        """
        manifest = SOUND_PYPROJECT.replace('version = "1.2.3"\n', "")
        repo = subject({"pyproject.toml": manifest, "README.md": "# Demo\n"}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "[project] declares no version" in result.stdout, result.stdout

    def test_declaring_a_version_both_ways_is_reported(self, subject: Callable[..., Subject]) -> None:
        """PEP 621 forbids it, and the failure mode is that the two disagree silently.

        The backend supplies the dynamic one, so the written string becomes decoration
        that a reader -- and bump-my-version -- still believes.
        """
        manifest = SOUND_PYPROJECT.replace('version = "1.2.3"', 'version = "1.2.3"\ndynamic = ["version"]')
        repo = subject({"pyproject.toml": manifest, "README.md": "# Demo\n"}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "both writes `version` and lists it in `dynamic`" in result.stdout, result.stdout


class TestTagAgreement:
    """The manifest version must be the newest tag or ahead of it, never behind.

    Equality was the rule until #62, and it made every release pull request
    unmergeable — phase A of ``/rhiza:release`` bumps the manifest and leaves the tag
    for the merged commit, so leading the tag is the normal state of a release in
    flight. Both directions are pinned below.
    """

    def test_a_version_behind_the_tag_is_reported(self, subject: Callable[..., Subject]) -> None:
        """1.1.0 against v1.2.3 is drift: the next release would reuse a published number."""
        manifest = SOUND_PYPROJECT.replace('version = "1.2.3"', 'version = "1.1.0"')
        repo = subject({"pyproject.toml": manifest}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode != 0
        assert "is behind the newest git tag" in result.stdout, result.stdout

    def test_a_version_ahead_of_the_tag_is_a_release_in_flight(self, subject: Callable[..., Subject]) -> None:
        """9.9.9 against v1.2.3 must pass — this is the case #62 wrongly failed.

        The number is deliberately absurd: the rule cannot tell a hand-typed version
        from a legitimate pending bump, because on the default branch after a release
        PR merges they are the same state. Ordering against the tag is the invariant;
        whether the bump was sensible is what ``check_version_bump.py`` decides at tag
        time.
        """
        manifest = SOUND_PYPROJECT.replace('version = "1.2.3"', 'version = "9.9.9"')
        repo = subject({"pyproject.toml": manifest}, tag="v1.2.3")

        result = repo.run("test_pyproject")

        assert result.returncode == 0, result.stdout + result.stderr

    def test_an_untagged_repository_skips_the_comparison(self, subject: Callable[..., Subject]) -> None:
        """A project that has never released must not fail the version checks."""
        repo = subject({"pyproject.toml": SOUND_PYPROJECT})

        result = repo.run("test_pyproject")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "No version tags found" in result.stdout, result.stdout


class TestStalledRelease:
    """A release whose phase B never ran must go red rather than stay quietly green (#85)."""

    def test_a_bump_merged_long_ago_with_no_matching_tag_is_reported(
        self, subject: Callable[..., Subject], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The state pytest-rhiza itself sat in: 0.4.1 declared, merged, and never tagged.

        The commit is backdated through ``GIT_COMMITTER_DATE`` rather than the check being
        handed a fake clock, because what is under test here is the whole path a consumer
        runs — the fixture, the pickaxe and the assertion — not just the arithmetic.
        """
        monkeypatch.setenv("GIT_COMMITTER_DATE", "2020-01-01T00:00:00+0000")
        repo = subject({"pyproject.toml": SOUND_PYPROJECT, "README.md": "# Demo\n"}, tag="v1.2.2")
        repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
        repo.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")

        result = repo.run("test_pyproject", args=("-k", "bump_that_produced"))

        assert result.returncode != 0
        assert "never tagged and never published" in result.stdout, result.stdout

    def test_a_release_in_flight_still_passes(self, subject: Callable[..., Subject]) -> None:
        """The window #62 opened deliberately stays open: a fresh merge is not a stall."""
        repo = subject({"pyproject.toml": SOUND_PYPROJECT, "README.md": "# Demo\n"}, tag="v1.2.2")
        repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
        repo.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")

        result = repo.run("test_pyproject", args=("-k", "bump_that_produced"))

        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed" in result.stdout, result.stdout


class TestVersionShape:
    """A version is judged whole, by the rules of its own language (#205)."""

    @pytest.mark.parametrize(
        ("version", "valid"),
        [("1.2.3rc1", True), ("1.2.3.dev1", True), ("1.2.3.post1", True), ("1.2.3garbage", False), ("1.2.3.4", False)],
    )
    def test_the_suffix_is_judged_too(self, subject: Callable[..., Subject], version: str, valid: bool) -> None:
        """Only the start used to be looked at. The newest tag is older, so a release is due."""
        repo = subject({"pyproject.toml": f'[project]\nname = "demo"\nversion = "{version}"\n'}, tag="v1.2.2")

        result = repo.run("test_pyproject", args=("-k", "semver or behind"))

        assert (result.returncode == 0) is valid, result.stdout + result.stderr
        assert ("does not follow semver" in result.stdout) is not valid, result.stdout
