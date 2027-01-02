# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this package is

`pytest-rhiza` ships the [rhiza](https://github.com/jebel-quant/rhiza) repository checks as
an installed pytest plugin, replacing the seven files the template used to sync into every
consumer repo as `.rhiza/tests/`. The checks are parameterised by only two things — the
repository root and the source folder — so distributing them as a dependency removes the
synced files, the `pythonpath` entry, the interrogate path, the spelled-out `--with` flags
and the template's self-tests from every consumer.

It is a runtime dependency of every rhiza-managed repo's test environment. That is the
reason for two constraints that otherwise look like over-caution: the dependency list is
held to three small packages (`pytest`, `pytest-timeout`, `packaging`), and the `audit` and
`license` gates matter more here than usual, because anything entering this closure
propagates into every consumer.

## Commands

There is **no Makefile** (#52), and nothing here invokes `rhiza-task`. `scripts/gates.py` holds
the command line of every gate, and each job in `.github/workflows/ci.yml` runs the gate of its
name through it. **Edit a gate there, and nowhere else.** A new gate needs a job as well, which
`tests/test_repository.py` checks.

Day-to-day loop:

```bash
uv sync
uv run pytest                                           # whole suite
uv run pytest tests/test_check_readme.py                # one check
uv run pytest tests/test_check_readme.py::test_name     # one test
uvx prek install                                        # wire the pre-commit hooks
```

```bash
python scripts/gates.py              # every gate except lowest-deps
python scripts/gates.py lint test    # just these
python scripts/gates.py --list       # the command lines, without running anything
```

`lint` runs twice when there are files git does not track yet: `prek run --all-files` does not
see them, so a new module could pass here and fail in CI (#89).

Two gates have side effects worth knowing before running them:

- `lowest-deps` **rewrites `uv.lock`** while it runs, so it runs only when named or with
  `--all`. Afterwards the runner puts the file back and runs `uv sync --frozen`; a plain
  `uv sync` may change it again (#71, #137).
- `rhiza-test` runs this package's own checks on this repository, and fails if one *skips*
  (#34). Its job checks out with `fetch-depth: 0`, so that there are tags to compare. It sets
  `RHIZA_DOCTEST_FOLDERS`, because the examples in `scripts/` would not run otherwise (#81).

Every threshold is in `scripts/gates.py` and **not** in `pyproject.toml` as well, so there is
one place to change each. There is no `[tool.mypy]` table, and adding one would create a second.
The exception is ruff's own complexity limit in `ruff.toml`. The stricter count, radon's, is in the
`lint` gate. The versions of the tools are in `scripts/requirements.txt`, where Dependabot proposes
newer ones (#272). A tool a new gate or a workflow downloads goes there too, and so does uv (#281).

The workflows are checked by `arbitre`, a hook and so part of `lint`. Its rules are in
`.github/arbitre.yaml`: a general rule about workflows goes there, never into a test.
Accept a finding with `# arbitre ignore=<rule>` above the step, and the reason.

**Some tests hold a rule or a list rather than a behaviour**, so that a quality once reached
does not slip: those in `tests/test_repository.py`, and the valid projects at the end of
`tests/test_package.py`. When one fails because of a
deliberate change, such as a renamed check or a new setting, change its list in the same pull
request. Don't loosen the rule to get past it.

`scripts/planted_bugs.py` asks the question coverage cannot: would the tests notice a bug? It
runs weekly, not as a gate. A new module in the package needs an entry in its `TESTS`.

**Type checking runs two checkers** (#67), over `src` and `scripts` but never `tests/`.
`ty` is fast inference; `mypy --strict` additionally demands annotations, which `ty` has no
opinion on — on adoption it found 61 errors in code `ty` passed clean, including a real
disagreement where `bumpversion_table` returned a non-table that `has_bumpversion_section`
called absent. Keep both: dropping `ty` loses speed, dropping `mypy` loses the annotation
floor that keeps `Any` from spreading back in.

## Architecture

**Two halves, because pytest treats them differently.**

*Fixtures* arrive through the `pytest11` entry point (`plugin.py`), so a consumer needs no
`conftest.py`: `root` (the repository under test), `logger`, `latest_tag` (newest `vX.Y.Z`, or `X.Y.Z` where no tag has the `v`,
skipping when there are none).

*Checks* are tests, which an entry point cannot contribute, so they are named explicitly:
`pytest --pyargs pytest_rhiza.checks.test_readme …`. One module per file the template used
to sync, **names unchanged**. Selection is a property of the consumer's declared layer set
(`[tool.rhiza-task] layers`), never sniffed from its manifest at runtime — a misconfigured
repo should go red, not quietly run a different check set.

### Root resolution is the one behaviour change from the synced suite

`.rhiza/tests/conftest.py` counted directories up from `__file__`, which was sound while
the code lived in the repository and is wrong once installed. `_resolve_root` is now a
three-rung ladder: `--rhiza-root`, then the config file's directory, then **the invocation
directory** — not `config.rootpath`, because with no config file pytest derives rootdir
from the arguments, and under `--pyargs` those point into site-packages.

### Private helpers exist because one distribution is the shared home

`_fences`, `_bumpversion`, `_versions`, `_release_state`, `_source_folder`, `_process`
hold logic that upstream was **duplicated across bundles** — a Rust project received one file and not the
other, so a shared helper would have needed a third home both bundles shipped. One
distribution *is* that third home, so the trade reversed. Each module's docstring records
the specific reason; read it before folding one back into a check.

`_discovery` and `_source_folder` are the doctest check's other two jobs, split out because
`checks/test_docstrings.py` kept outgrowing one (#60, #186): which folders are searched, and
which modules they hold. A change to the walk belongs in `_discovery`, not in the check.

`_toml` is the exception to that story: it holds one type alias, `TomlTable`, and exists
so the reason TOML values are `Any` is written once instead of implied at forty call sites.

`_docs` and `_template` serve `test_docs` (#236), which came from `rhiza-task` and is opt-in: no
layer names it. It reads YAML as text, for want of a parser among the three dependencies. Files in
`.rhiza/template.lock` are left out with a notice. `rhiza-test` runs it here, except for the check
of the mkdocs menu, since there is no mkdocs site. There was a `test_workflows` too, until
`arbitre` had all its rules.

`_imports` serves `test_imports`, also opt-in and from `rhiza-task`, but for Python only and
without a way to allow one place. `rhiza-test` does run it here. `_import_graph` (cycles) and
`_layers` serve it too (rhiza#2098). They follow imports to files instead of comparing names.

`_test_suite` and `_code_size` serve the opt-in checks of the same names (rhiza#2098). They judge
source text. A false alarm costs more than a miss, so `_test_suite` accepts a test when in doubt.
`_pytest_options` finds the tests that `addopts` leaves out, in the settings file pytest would use.
`_sources` finds and parses the files for all three.

`_public_api` serves `test_public_api` (rhiza#2098), which imports the project through `_discovery`.
Its lines have to be the same on every run and every Python version. The gate runs it here too.
The record, `tests/public_api.txt`, holds every check, fixture and parameter name, and those of
`scripts/`, which the gate reads as well. After a change on purpose, write it again:

```bash
RHIZA_UPDATE_API=1 RHIZA_DOCTEST_FOLDERS="src scripts" uv run pytest --pyargs pytest_rhiza.checks.test_public_api
```

`_settings` reads `[tool.pytest-rhiza]`, for settings that are lists or tables. A new one goes into
its `KNOWN`, the README's table and `SETTINGS` in `test_repository.py`. This repository's own
`import-layers` need a new module's name as well.

`_cli` is the `pytest-rhiza` command, for projects that do not have this package. It must never run
the project's code: hence `--noconftest`, its own empty settings file, and no check that imports the
project. A new check goes into its `EVERYTHING`, unless it runs code, and into `MISTAKES` only if
it is right about projects that never heard of rhiza. `_report` prints its result, and writes its
colours by hand, because a library for them would be a fourth dependency. A check that lists places
passes them as `_findings.Places`, which is the message pytest prints and keeps them apart for the
report. `_issues` offers to file the findings, through `gh` or by link. Issues are public and the
project is often a stranger's, so nothing may be selected by default, or filed without a terminal.

`_notices` gives the checks' own warnings (#224). Use `notice()`, never `warnings.warn`: under a
consumer's `filterwarnings = error` the latter is raised and fails the check.

`_skips` is new rather than deduplicated (#133). It splits skips into *not applicable* (a
plain `pytest.skip`, always a skip) and *unmeasured* (`unmeasured()`, a failure under
`--rhiza-strict` / `RHIZA_STRICT`). **A new skip that means "the inputs were missing" must
use `unmeasured()`**, or strict mode silently stops covering it. This repo's `rhiza-test`
passes the flag *and* fails on any skip, of either kind. That is stricter and deliberate, so
don't drop it as redundant.

**`_bumpversion` holds test code on purpose, and this is not a layering violation.**
Besides plain functions it defines `SyncedBumpversionConfig`, a base class carrying six
`test_*` methods that `checks/test_cargo_toml.py` and `checks/test_go_module.py` subclass
as `TestBumpversionConfig` (#14). What was duplicated across bundles was the assertions
themselves, so the shared home has to hold the assertions. The other homes are closed:

- `checks/` cannot hold it, because its modules are the published interface and stay one
  per synced file, names unchanged.
- A separate helper module would still be a helper holding tests, with one more module
  in between.

The base name deliberately lacks a `Test` prefix, so pytest does not collect it a second
time in each importing module. Moving the class was proposed in #122 and declined for
these reasons. Don't re-propose it without answering them.

Some of them encode non-obvious decisions:

- `_bumpversion.require_rhiza_release_flow` gates the "`commit`/`tag` must be false" rule
  (#144). That rule describes `/rhiza:release`, not bumpversion, whose own default is to
  commit and tag, so it applies only where the workflow is **declared**: by
  `.rhiza/template.yml`, or by `RHIZA_RELEASE_FLOW`. It is never inferred from the config
  being judged, which would let a repo opt out by breaking the rule. This repo has no
  pointer, so its `rhiza-test` sets the variable in `scripts/gates.py`; drop it
  and the gate fails on the resulting skip.

- `_process` gives every child process an explicit timeout. `pytest-timeout` cannot do this
  job: it takes its bound from the **consumer's** ini setting, and nothing here sets a
  default — this repo's own `timeout = 60` is exactly why the gap was invisible (#44).
- `_versions` asserts the declared version is *not behind* the newest tag rather than equal
  to it, because `/rhiza:release` is two-phase: phase A bumps the version on a PR, phase B
  tags the merged commit, and equality cannot hold in between (#62).
- `_release_state` is the **upper bound** on that permission (#85). "Ahead of the newest
  tag" describes both a release in flight and one that *stopped* — phase A merged, phase B
  never ran — and until #85 the two were indistinguishable, so a version that was never
  tagged and never published kept every gate green. This package sat in that state for
  three and a half days while `rhiza-test` reported `34 passed, 0 skipped`. The check fires
  only once the bump is on the **default branch** (an open release PR is not a stall) and
  older than `RHIZA_RELEASE_GRACE_DAYS`, default 3. A version not declared on the
  default branch is a return (an open release PR looks exactly like that); a default branch
  git cannot name at all is a **skip** — never red, which would mirror #34, and never a
  return either (#117). `actions/checkout` writes no `origin/HEAD`, so `default_branch`
  falls back to `origin/main`/`origin/master`; before that, the return meant the check
  judged nothing in any CI and read as passed, which is how 0.7.1 sat untagged for 24 days
  under a green `rhiza-test`.

## Testing model

Every check has one test file, `tests/test_check_<name>.py`, which also tests the private
helpers that only this check uses. There are four more:

| file | what its tests are about |
| --- | --- |
| `test_package.py` | what the checks share: the plugin, settings, child processes, and all checks together |
| `test_cli.py` | the `pytest-rhiza` command |
| `test_repository.py` | this repository: versions, workflows, README, source rules |
| `test_scripts.py` | `scripts/gates.py` and `scripts/planted_bugs.py` |

Two harnesses, and the distinction matters when adding tests (`tests/conftest.py` documents
it in full):

- **`pytester`** — runs pytest inside pytest, in-process. The honest way to test *fixtures*
  whose job is answering "which repository is this".
- **`subject`** — builds a throwaway git repository and runs the real
  `--pyargs … --rhiza-root …` command line against it **in a subprocess**. This is the only
  way to test the *checks*, because that is the code path every consumer uses; `pytester`
  drives a different one.

Consequence: coverage of `src/pytest_rhiza/checks/` comes entirely from those subprocesses,
which is why `[tool.coverage.run] patch = ["subprocess"]` is set. Without it that whole
directory reads as 0% however well tested it is.

The floor covers **`scripts` as well as `src`** (#69). Nothing under `scripts/` ships in the
wheel, so it was outside the measurement at first — but `gates.py` is what decides whether
every other gate is green, and being typed and interrogated with no coverage behind it left
its whole selection path unreached.

Most subjects need to be a git repo with a tag — the version checks compare a manifest
against tag state, and with no repository they *skip*, which reads as a pass. That failure
mode (#34) is the one this suite is most careful about.

## Conventions with teeth

- **`.rhiza/quality.md` is the house-rules charter** for `/rhiza:quality` and
  `/rhiza:fix`: the gate front door, the deviations already argued through (each with its
  reason), and what to weight. It doesn't make this repo rhiza-managed; there's no
  `.rhiza/template.yml`. Add a deviation there, with its reason, when a decision
  shouldn't be re-proposed.

- **Source modules under `checks/` are named `test_*.py` on purpose** — they are collected
  out of site-packages by name, so that *is* the published interface. Test-layout mirroring
  is therefore opted out of in `[tool.check_test_layout]` with a recorded reason; tests are
  in one `tests/test_check_*.py` for each check instead.
- **Docstring coverage is 100% over `src` *and* `tests`** — a test whose name is its only
  explanation is what that bar exists to prevent. Docstrings here carry real doctests,
  under `src` and in `scripts/gates.py`; `_resolve_root` documents its ladder by example
  precisely because a fixture needs a live session to exercise. No count is written here:
  nothing bumps one, so it would rot the way the README's version literal did (#17, #105).
  The doctest gate walks both folders since #81; before that an example under `scripts/`
  would have been collected by nothing, and `test_doctests` *skips* rather than fails when
  it attempts none.
- **Version numbers live in exactly two places**, kept in step by
  `[[tool.bumpversion.files]]`: `[project].version` (read natively) and
  `pytest_rhiza.__version__`. `tests/test_repository.py` asserts both that they agree and that
  the bumpversion entry still exists. It sat three releases stale when that entry was
  described in a comment but never written (#12).
- **No version literal in `README.md`.** The documented pin is a `<version>` placeholder;
  nothing bumps a number written there, so it rotted at `0.1.0` for three releases (#17).
  `tests/test_repository.py` keeps a literal from creeping back.
- **`src/pytest_rhiza/py.typed` is what makes `mypy --strict` worth anything to a consumer.**
  Without the PEP 561 marker a type checker must treat the installed package as untyped, so
  every annotation stops at this repository's edge (#73). `tests/test_repository.py` guards it
  in two directions, because the failure is silent here: the suite runs against an editable
  install, which finds the marker in `src` whether or not the wheel would ship it.
- **Nothing here invokes `jebel-quant/rhiza`.** That repo pins pytest-rhiza as a dependency,
  so calling its reusable CI would close a cycle — rhiza's workflow running the gates that
  judge the package rhiza depends on. `rhiza_release.yml` is the one exception, kept at
  the exact path PyPI Trusted Publishing validates — the path, not the contents, so its
  `uses:` lines are SHA-pinned like everything else (#103). `codeql.yml`
  and `scorecard.yml` (#86) are the shape a restored scanner takes: the first-party action
  called directly, never rhiza's reusable wrapper, so the scanning returns without the edge
  #52 removed.
- **The `pytest>=8.1` floor is bisected, not guessed.** 8.0.x walks the generic ancestor
  chain of a `--pyargs` argument and dies on an unstat-able `/home` entry on GitHub runners
  (#23). The `lowest-deps` gate is what stops that floor rotting.
- **Third-party actions are SHA-pinned** with the version in a trailing comment, kept moving
  by `.github/dependabot.yml`.
