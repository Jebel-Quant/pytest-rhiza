"""Tests for Cargo.toml structure and the release config that rewrites it.

Ported from ``jebel-quant/rhiza`` at 89f9298, where bundle ``rust-core`` synced it
to ``.rhiza/tests/test_cargo_toml.py``. It now arrives installed, and is collected by name:
``pytest --pyargs pytest_rhiza.checks.test_cargo_toml``.

The Rust counterpart of ``test_pyproject.py``. Written in Python and run through uv by
``make rhiza-test`` rather than as a ``#[test]``, for the same reason the rest of the
suite is: it validates *configuration*, and the release flow that reads it is Python
tooling. ``uv`` lives in ``core`` precisely so it is available whatever the project's
language.

Validates that Cargo.toml:
- is syntactically valid TOML
- contains the [package] fields cargo publish requires
- declares a semver version
- carries a license or license-file, which deny.toml's allow-list checks against
- version matches the latest git tag (vX.Y.Z → X.Y.Z)

The version is ``[package].version``, or ``[workspace.package].version`` when the root
manifest writes one for its members to inherit (#184).

…and that the shipped .bumpversion.toml can still write the version back:
- it is the config bump-my-version discovers, and nothing shadows it
- it points at the table in Cargo.toml that writes the version, anchored
- it leaves the commit and the tag to /rhiza:release
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from pytest_rhiza._bumpversion import SyncedBumpversionConfig
from pytest_rhiza._release_state import assert_release_not_stalled
from pytest_rhiza._toml import TomlTable
from pytest_rhiza._versions import assert_declared_version_not_behind_tag, toml_version

# With the pre-release and build suffixes semver allows, and nothing else after them (#205).
_SEMVER_RE = re.compile(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?")

# cargo tolerates more than this, but a crate that cannot be published is a crate whose
# release flow breaks at the last step rather than the first.
_REQUIRED_PACKAGE_FIELDS = ("name", "version", "edition", "description")


@pytest.fixture(scope="module")
def cargo_toml(root: Path) -> TomlTable:
    """Load and return Cargo.toml as a parsed dict."""
    path = root / "Cargo.toml"
    if not path.exists():
        pytest.skip("Cargo.toml not found")
    with path.open("rb") as handle:
        return tomllib.load(handle)


@pytest.fixture(scope="module")
def package(cargo_toml: TomlTable) -> TomlTable:
    """Return the [package] table, skipping on a virtual workspace manifest.

    A workspace root legitimately has no ``[package]`` — it carries only
    ``[workspace]`` — and its members hold the versions. Nothing here applies.
    """
    table = cargo_toml.get("package")
    if not isinstance(table, dict):
        if "workspace" in cargo_toml:
            pytest.skip("virtual workspace manifest — the members carry the versions")
        pytest.fail("Cargo.toml is missing a [package] table")
    return table


def _manifest_version(text: str) -> str | None:
    r"""Return the version a root Cargo.toml writes, for its package or for its members.

    Args:
        text: The manifest's content, possibly from an old commit.

    Returns:
        ``[package].version``, else ``[workspace.package].version``, else None.

    Examples:
        >>> _manifest_version('[package]\nversion.workspace = true\n[workspace.package]\nversion = "1.2.3"')
        '1.2.3'
        >>> _manifest_version('[workspace]\nmembers = ["a"]') is None
        True
    """
    return toml_version("package", text) or toml_version("workspace.package", text)


@pytest.fixture(scope="module")
def declared_version(root: Path, cargo_toml: TomlTable) -> str:
    """Return the version this manifest writes, or skip when it writes none.

    A workspace usually writes one version in ``[workspace.package]`` for its members to
    inherit. Skipping on every inherited version left that number unchecked, although it
    is in this file (#184). Only a version written elsewhere is a skip: by the members of
    a workspace that shares none, or by the workspace of a member checked on its own.
    """
    package = cargo_toml.get("package")
    if not isinstance(package, dict) and "workspace" not in cargo_toml:
        pytest.fail("Cargo.toml is missing a [package] table")
    version = _manifest_version((root / "Cargo.toml").read_text(encoding="utf-8"))
    if version is not None:
        return version
    if not isinstance(package, dict):
        pytest.skip("virtual workspace manifest — the members carry the versions")
    if isinstance(package.get("version"), dict):
        pytest.skip("[package].version is inherited from the workspace, which is not in this file")
    return str(package.get("version", ""))


class TestCargoToml:
    """Tests for basic Cargo.toml existence and validity."""

    def test_cargo_toml_exists(self, root: Path) -> None:
        """Cargo.toml must exist at the project root."""
        assert (root / "Cargo.toml").is_file(), "Cargo.toml not found at project root"

    def test_cargo_toml_is_valid_toml(self, root: Path) -> None:
        """Cargo.toml must be syntactically valid TOML."""
        with (root / "Cargo.toml").open("rb") as handle:
            data = tomllib.load(handle)
        assert isinstance(data, dict), "Parsed Cargo.toml must be a TOML table"


class TestPackageFields:
    """Tests for required fields within the [package] table."""

    @pytest.mark.parametrize("field", _REQUIRED_PACKAGE_FIELDS)
    def test_required_field_present(self, package: TomlTable, field: str) -> None:
        """Each required [package] field must be present."""
        assert field in package, f"[package] is missing required field '{field}'"

    def test_name_is_non_empty_string(self, package: TomlTable) -> None:
        """[package].name must be a non-empty string."""
        name = package.get("name", "")
        assert isinstance(name, str), "[package].name must be a string"
        assert name.strip(), "[package].name must be a non-empty string"

    def test_version_follows_semver(self, declared_version: str) -> None:
        """The declared version must follow semver (MAJOR.MINOR.PATCH).

        Not merely a convention here: ``.bumpversion.toml``'s ``parse`` regex and its
        ``tag_name = "v{new_version}"`` both assume this shape, and a version cargo
        accepts but that regex does not would fail the release rather than the build.
        """
        assert _SEMVER_RE.fullmatch(declared_version), (
            f"The version {declared_version!r} in Cargo.toml does not follow semver (expected MAJOR.MINOR.PATCH)"
        )

    def test_description_is_non_empty_string(self, package: TomlTable) -> None:
        """[package].description must be a non-empty string."""
        desc = package.get("description", "")
        if isinstance(desc, dict):
            pytest.skip("[package].description is inherited from the workspace")
        assert isinstance(desc, str), "[package].description must be a string"
        assert desc.strip(), "[package].description must be a non-empty string"

    def test_a_license_is_declared(self, package: TomlTable) -> None:
        """[package] must declare `license` or `license-file`.

        ``make license`` is ``cargo deny check licenses`` and deny.toml is an
        allow-list, so a crate with no licence of its own fails that gate on itself
        rather than on a dependency.
        """
        declared = [key for key in ("license", "license-file") if package.get(key)]
        assert declared, (
            "[package] declares neither 'license' nor 'license-file'; `make license` runs "
            "cargo-deny against an allow-list and fails a crate that does not state its own"
        )


class TestBumpversionConfig(SyncedBumpversionConfig):
    """The release flow must find a version config, not silently invent one (#1453).

    bump-my-version searches four filenames and stops. Finding none it does **not**
    fail — it falls back to ``git describe`` and reports the last reachable tag as the
    current version, so a release can be cut at a version that already exists. A Rust
    project owns none of those four filenames natively, so ``rust-core`` ships a root
    ``.bumpversion.toml``; these tests assert it is still the file that wins and still
    points where the version actually lives.

    The assertions themselves are :class:`~pytest_rhiza._bumpversion.SyncedBumpversionConfig`,
    shared with the Go layer (#14). What is Rust-specific is declared below, and the
    ``[dependencies]`` hazard is the reason ``search_is_regex`` is True here and not
    there: a crate's own version and a dependency pin are both spelled
    ``version = "x.y.z"``, so the pattern has to be anchored to the ``[package]`` table,
    and a literal search cannot express that.
    """

    version_file = "Cargo.toml"
    search_anchor = "[package]"
    search_is_regex = True
    bundle = "rust-core"
    missing_config_consequence = ", so a release can be cut at a version that already exists"
    untargeted_consequence = "a bump would leave the version in Cargo.toml untouched"
    unanchored_complaint = (
        "does not mention the {anchor} table, which holds the version; an unanchored version pattern also rewrites a "
        "[dependencies] entry that happens to share the crate's number"
    )

    def anchor(self, root: Path) -> str:
        """Return the table that writes the version, as :func:`_manifest_version` finds it.

        A workspace that shares one version writes it in ``[workspace.package]``. Asking for
        ``[package]`` there rejected the config that works and accepted one that finds
        nothing to rewrite (#203).
        """
        path = root / "Cargo.toml"
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        shared = toml_version("package", text) is None and toml_version("workspace.package", text) is not None
        return "[workspace.package]" if shared else self.search_anchor


class TestGitTagVersion:
    """Harmony between the latest git tag and the crate version.

    Reachability of that tag is asserted by ``test_release_tags.py``, which ``core``
    ships for every language layer.
    """

    def test_cargo_version_is_not_behind_the_latest_tag(self, latest_tag: str, declared_version: str) -> None:
        """The declared version must be the newest vX.Y.Z tag, or ahead of it.

        This is the invariant ``.bumpversion.toml`` relies on rather than a style
        preference. With no ``current_version`` key, bump-my-version reads the current
        version from the newest tag and then searches Cargo.toml for it; if the manifest
        has fallen *behind* the tag the next release fails with "did not find current
        version" — loudly, but only at release time, which is the worst moment to find
        out. A manifest ahead of the tag is the opposite situation and is expected; see
        :mod:`pytest_rhiza._versions`.
        """
        assert_declared_version_not_behind_tag(
            latest_tag,
            declared_version,
            location="Cargo.toml",
            consequence=(
                "bump-my-version derives the current version from the tag and then looks for "
                "it in Cargo.toml, so the next release would fail to find it."
            ),
        )

    def test_the_bump_that_produced_this_version_was_tagged(
        self, latest_tag: str, declared_version: str, root: Path
    ) -> None:
        """The bump that produced this version must have been tagged (#85).

        ``assert_declared_version_not_behind_tag`` permits the manifest to lead the newest
        tag, because that is what a release in flight looks like. Nothing bounded how long
        it may lead for, so a release whose phase B never ran stayed green indefinitely
        while declaring a version that was never tagged and never published. See
        :mod:`pytest_rhiza._release_state`.
        """
        assert_release_not_stalled(
            root,
            latest_tag,
            declared_version,
            manifest="Cargo.toml",
            read_version=_manifest_version,
        )
