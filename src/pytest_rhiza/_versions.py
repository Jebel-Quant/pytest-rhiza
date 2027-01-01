"""The tag-versus-declared-version assertion shared by the language layers.

**Why this is not equality.** Every layer declares its version in a file — Python's
``[project].version``, Rust's ``[package].version``, Go's ``const Version`` — and every
layer wants that number to agree with the newest ``vX.Y.Z`` tag. The obvious way to say
so is ``declared == tag``, and all three layers said exactly that until #62.

That assertion cannot hold during a release, because ``/rhiza:release`` is deliberately
two-phase. Phase A opens a pull request that bumps the declared version and leaves the
tag alone: a tag has to point at a commit that exists on the branch being published, and
a squash-merge replaces the branch's commits with a new one, so a tag cut before the merge
names a SHA that never lands. Phase B tags the merged commit afterwards. Between those two
phases — for the whole life of the release PR, and again after it merges until the tag is
pushed — the declared version is *one step ahead* of the newest tag, by design. Phase B
detects itself by reading precisely that inequality.

So equality forbids a state the release flow requires, and it does it in the worst place:
the check runs in CI, feeds the branch-protection gate, and therefore makes every release
PR unmergeable. That is the same shape as the self-referencing workflow pin the release
skill warns about — a required check that can never go green on a release PR.

**What the invariant actually is.** The defect worth catching is the declared version
falling *behind* the newest tag. That is what drift looks like, and what makes the next
release dangerous: bump-my-version searches the manifest for the version it derived from
the tag and fails to find it, or worse, a release gets cut at a number already published.
A declared version *ahead* of the newest tag is not drift, it is a release in flight.

``max(declared, tag)`` is the floor a new release must beat, and ``declared < tag`` is the
only error — the same rule ``scripts/check_version_bump.py`` already applies when it picks
a floor and refuses anything that does not strictly increase past it. This module states
that rule once so the three layers cannot disagree about it.

**What still varies.** Where the version is written, and what specifically goes wrong when
it lags, which differs enough to be worth saying in the failure message: Rust's bump reads
the tag and then hunts for that number in ``Cargo.toml``; a Go binary reports a version
consumers cannot ``go get``. The caller supplies both.

Security Notes:
- S101 (assert usage): Asserts are appropriate in test code for validating conditions
  and are the mechanism pytest reports failures through.
"""

from __future__ import annotations

import re
import tomllib

from packaging.version import InvalidVersion, Version

__all__ = ["as_version", "assert_declared_version_not_behind_tag", "is_python_semver", "toml_version"]


# A pre-release as Cargo and Go write it: a hyphen, then any name (#205).
_SEMVER_PRERELEASE = re.compile(r"(\d+\.\d+\.\d+)-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)(?:\+[0-9A-Za-z.-]+)?")


def as_version(value: str) -> Version | None:
    """Return ``value`` parsed, or ``None`` when it is not a version.

    Split out so the caller can report a malformed version through ``assert`` like
    every other complaint in this package, rather than raising ``AssertionError`` with
    a long message built at the raise site.

    Python knows only a few names for a pre-release, while Cargo and Go allow any, so
    ``1.1.0-canary.1`` was called invalid (#205). Such a version is placed after the betas
    and before the first release candidate, and compared by its own name and number there.
    A bare number after the hyphen is a pre-release too, not the post-release Python reads.

    Args:
        value: A version string, without any leading ``v``.

    Returns:
        The parsed version, or ``None`` if it does not parse.

    Examples:
        >>> as_version("1.2.3")
        <Version('1.2.3')>
        >>> as_version("not-a-version") is None
        True
        >>> as_version("1.1.0-canary.1") < as_version("1.1.0-canary.2") < as_version("1.1.0")
        True
        >>> as_version("1.1.0-1") < as_version("1.1.0")
        True
    """
    prerelease = _SEMVER_PRERELEASE.fullmatch(value)
    if prerelease and (prerelease[2].isdigit() or not _is_python_version(value)):
        value = f"{prerelease[1]}rc0+{prerelease[2]}"
    try:
        return Version(value)
    except InvalidVersion:
        return None


def _is_python_version(value: str) -> bool:
    """Report whether Python's own version rules accept ``value``.

    Examples:
        >>> _is_python_version("1.1.0-rc.1"), _is_python_version("1.1.0-canary.1")
        (True, False)
    """
    try:
        Version(value)
    except InvalidVersion:
        return False
    return True


def is_python_semver(value: str) -> bool:
    """Report whether ``value`` is a Python version of the form MAJOR.MINOR.PATCH.

    A suffix is fine when Python knows it. Checking only how the string starts let
    ``1.2.3garbage`` and ``1.2.3.4`` through (#205).

    Args:
        value: The version a ``pyproject.toml`` declares.

    Returns:
        True for three numbers, optionally followed by a valid suffix.

    Examples:
        >>> [is_python_semver(v) for v in ("1.2.3", "1.2.3rc1", "1.2.3.dev1", "1.2.3.post1")]
        [True, True, True, True]
        >>> [is_python_semver(v) for v in ("1.2", "1.2.3.4", "1.2.3garbage", "1.2.3-canary.1")]
        [False, False, False, False]
    """
    return (
        re.match(r"\d+\.\d+\.\d+", value) is not None and _is_python_version(value) and len(Version(value).release) == 3
    )


def toml_version(table: str, text: str) -> str | None:
    r"""Return the version a TOML manifest declares in ``table``, or ``None``.

    Args:
        table: The table holding ``version``, dotted when nested: ``project``, ``package``
            or ``workspace.package``.
        text: The manifest's content, possibly from an old commit.

    Returns:
        The version string, or ``None`` when the text does not parse, or the table writes
        no version of its own (dynamic, or inherited from a Cargo workspace).

    Examples:
        >>> toml_version("package", '[package]\nversion = "1.2.3"')
        '1.2.3'
        >>> toml_version("package", "[package]\nversion.workspace = true") is None
        True
        >>> toml_version("workspace.package", '[workspace.package]\nversion = "1.2.3"')
        '1.2.3'
        >>> toml_version("project", "[project") is None
        True
    """
    try:
        value: object = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None
    for key in (*table.split("."), "version"):
        value = value.get(key) if isinstance(value, dict) else None
    return value if isinstance(value, str) else None


def _highest(tags: list[str]) -> str | None:
    """Return the tag naming the highest version, or ``None`` if none of them names one.

    Examples:
        >>> _highest(["v1.9.0", "v1.10.0", "vendored"]), _highest(["vendored"])
        ('v1.10.0', None)
    """
    versions = [(version, tag) for tag in tags if (version := as_version(tag.removeprefix("v"))) is not None]
    return max(versions, key=lambda pair: pair[0])[1] if versions else None


def newest_tag(tags: list[str]) -> str | None:
    """Return the tag naming the highest version, or ``None`` if no tag looks like a version.

    Ordered by :mod:`packaging`, not by git (#157). ``--sort=-version:refname`` puts
    ``v1.0.0-rc1`` above ``v1.0.0``, which made a completed release look like a stalled one,
    and tags that start with ``v`` need not be versions at all. Those are ignored while any
    valid version tag exists. When none does, the first of them is returned as it is,
    so a malformed release tag still fails the version checks instead of being skipped.

    Many projects tag ``1.2.3`` without the ``v``. Such tags count only where no valid one has
    it: a project that has both changed its ways or tags something else, and its ``v`` tags are
    what its releases are compared with. A single number, such as a year, is not taken for a version.

    Args:
        tags: All tags, in git's order.

    Returns:
        One of them, or ``None``.

    Examples:
        >>> newest_tag(["v1.0.0-rc1", "v1.0.0", "vendored", "2.0.0"])
        'v1.0.0'
        >>> newest_tag(["1.9.0", "1.10.0", "2024", "vendored"])
        '1.10.0'
        >>> newest_tag(["nightly", "vendored", "v-next"])
        'vendored'
        >>> newest_tag(["nightly", "2024"]) is None
        True
    """
    prefixed = [tag for tag in tags if tag.startswith("v")]
    bare = [tag for tag in tags if re.match(r"\d+\.\d", tag)]
    return _highest(prefixed) or _highest(bare) or next(iter(prefixed), None)


def assert_declared_version_not_behind_tag(
    latest_tag: str,
    declared: str,
    *,
    location: str,
    consequence: str,
) -> None:
    """Assert the declared version is the newest tag or ahead of it.

    Ahead is the normal state of a release in flight: ``/rhiza:release`` lands the bump
    by pull request and tags the merged commit afterwards, so the manifest leads the tag
    from the moment the release PR opens until the tag is pushed. Behind is drift, and is
    what this assertion exists to catch.

    Args:
        latest_tag: The newest ``vX.Y.Z`` tag, from the ``latest_tag`` fixture.
        declared: The version the layer's manifest declares.
        location: Where that version is written, for the failure message — for example
            ``"[project].version in pyproject.toml"``.
        consequence: What goes wrong while the two disagree, phrased to follow a
            semicolon. Layer-specific, because it genuinely differs.

    Raises:
        AssertionError: If ``declared`` orders lower than ``latest_tag``, or if either
            value is not a valid version.

    Examples:
        A version ahead of the tag is a release in flight, not a failure:

        >>> assert_declared_version_not_behind_tag(
        ...     "v0.2.2", "0.3.0", location="pyproject.toml", consequence="x"
        ... )

        Equal is the steady state, once the tag has been pushed:

        >>> assert_declared_version_not_behind_tag(
        ...     "v0.3.0", "0.3.0", location="pyproject.toml", consequence="x"
        ... )

        Behind is the drift this catches. The message is printed up to the first
        semicolon rather than shown as a traceback, so the example holds without
        depending on ``NORMALIZE_WHITESPACE``:

        >>> try:
        ...     assert_declared_version_not_behind_tag(
        ...         "v0.3.0", "0.2.2", location="pyproject.toml", consequence="boom"
        ...     )
        ... except AssertionError as exc:
        ...     print(str(exc).split(";")[0])
        Declared version '0.2.2' in pyproject.toml is behind the newest git tag 'v0.3.0'
    """
    tag_version = as_version(latest_tag.lstrip("v"))
    assert tag_version is not None, f"Latest git tag {latest_tag!r} is not a valid version"

    declared_version = as_version(declared)
    assert declared_version is not None, f"Declared version {declared!r} in {location} is not a valid version"

    assert declared_version >= tag_version, (
        f"Declared version {declared!r} in {location} is behind the newest git tag "
        f"{latest_tag!r}; {consequence} A version *ahead* of the newest tag is fine — that is "
        f"a release in flight, since /rhiza:release bumps by pull request and tags the merged "
        f"commit afterwards — but behind means the two have drifted apart."
    )
