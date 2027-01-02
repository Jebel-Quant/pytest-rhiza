# Contributing to pytest-rhiza

## Getting started

1. **Set up.** Install the locked environment, then wire the pre-commit hooks so the
   formatting gate can't surprise you:

   ```bash
   uv sync
   uvx prek install
   ```

2. **Run the gates.** `scripts/gates.py` runs every CI gate locally. The README lists them
   [under *The gates*](README.md#the-gates). After a change to a workflow,
   [arbitre](https://arbitre.jdx.dev/run) can also run the jobs for your system here, in a
   sandbox. uv looks for a project in the folders above too, so it has to be allowed to read them:

   ```bash
   uvx arbitre run --list                                 # which jobs can run on this machine
   uvx arbitre run ci --job wheel --allow-read "$PWD"     # one job
   ```

3. **Commit and open a pull request.**
   - Commit subjects follow [Conventional Commits](https://www.conventionalcommits.org/):
     `type(scope): summary`, for example `fix(release_state): …` or `docs: …`.
   - Each pull request addresses one issue, and its subject names that issue, for example
     `… (#117)`.
   - Cut each branch from `main`, so one fix never carries another's commits.

4. **Release.** Releases go through `/rhiza:release`, in two phases. Phase A bumps the
   version on a pull request, and phase B tags the merged commit. Between the two the
   version is ahead of the newest tag, and the checks allow that only for a limited time.
   [CLAUDE.md](CLAUDE.md) explains why under `_versions` and `_release_state`.

   Projects select the checks by name, so first look for names that are gone or changed since the
   newest tag. Each one has to be meant, and makes the release a breaking one:

   ```bash
   uvx griffe check pytest_rhiza --search src
   ```

## Two things that were decided

Both of these were open questions while the split was being designed. They are settled
now, and the second went the opposite way to what was expected — which is the more useful
half to record.

**Version pinning: one number, and no literal in the README.** The worry was that a
separate distribution adds a second version axis to reason about. It does not, because the
pin travels in the template: it is one setting a consumer's sync writes, so a repo on a
given template release runs that release's assertions, exactly as file-copy delivery gave
for free. The alternative considered — aligning this package's `major.minor` with template
releases and pinning `~=` — was not taken.

What *did* need deciding was where the number is written, and the answer is nowhere in
the README. Nothing there bumps it and, until #17, nothing read it either, so the
documented pin sat at `0.1.0` for three releases. The example uses a placeholder, and
`tests/test_repository.py` is what keeps a literal from creeping back.

**Removing the old folder: not required, because a leftover is inert.** The concern was
that a consumer keeps `.rhiza/tests/` on disk (a sync ceasing to deliver a file does not
delete it) and that the copy would then run twice, so a migration would need an explicit
removal step.

That was wrong, and for a reason worth knowing: the gate names **modules**, not paths. It
resolves `pytest_rhiza.checks.*` out of site-packages, so it never looks at the folder —
and `pythonpath = .rhiza/tests`, the one thing that used to make the folder importable, is
itself one of the costs that the move removed. A leftover copy is unreachable
rather than duplicated. `rhiza-test` warns while the folder is still present, and deleting
it is tidying rather than a migration step.

## How the gates are wired

`scripts/gates.py` holds every command line, and each job in `ci.yml` runs one gate through it, so
a local run and a CI job cannot differ. Until #58 a gate could only be run by hand after reading
the workflow file. From then on the README carried a copy of the commands and a test kept the two
equal, which took more code than the gates themselves.

`ci.yml` decides where a gate runs: the systems, the Python versions and how much history is
fetched. Every selected gate runs even after one fails, so one run shows everything.

**The checks run against this repository too.** It is a Python project with a README, a
`pyproject.toml` and a release config, so it is a valid subject for its own assertions. That is
the `rhiza-test` job. It names every module this project is a subject for, and deliberately
not `test_cargo_toml` or `test_go_module`: there is no `Cargo.toml` or `go.mod` here for them to
judge, and a check with no subject skips, which reads as a pass (#34). Of `test_docs` it runs
only the check of the links, as there is no mkdocs site whose menu could be judged.

Every assertion in those has to *run*, not just not fail. rhiza's own `Rhiza repository
checks` job used to report `32 passed, 2 skipped`: its checkout fetched no tags, so the two
assertions comparing `[project].version` with the newest `vX.Y.Z` had nothing to compare. So
the job here checks out with `fetch-depth: 0`, and the no-skip guard is what stops the failure
mode returning through some other change.

## Why no Makefile, and why nothing calls jebel-quant/rhiza

This repository used to run rhiza's reusable CI (`rhiza_ci.yml`) like any consumer, and
mirrored a subset of its gates into a Makefile so a contributor could reproduce a red job.
Both layers are gone, because the dependency direction made the first one a cycle:
**`jebel-quant/rhiza` pins pytest-rhiza as a dependency** — its `pyproject.toml` carries
`pytest-rhiza @ git+…`— so this repository calling rhiza's CI meant rhiza's workflow
running the gates that judge the package rhiza depends on. Every other consumer gets a
one-way edge; this one got a loop.

One rhiza workflow stays: `rhiza_release.yml`, at the exact path PyPI Trusted Publishing
validates. It checks the path, not the contents, so the file's `uses:` lines are SHA-pinned
like every other workflow's (#103). The `rhiza_codeql.yml` and
`rhiza_scorecard.yml` stubs are gone — they called rhiza's reusable CodeQL and OSSF
Scorecard workflows, a pinned edge to keep current for scanning this repository does not
depend on.

The *scanning* came back in #86, as `codeql.yml` and `scorecard.yml`. Only the edge was
ever the objection: both now call `github/codeql-action` and `ossf/scorecard-action`
directly, SHA-pinned like every other third-party action here, so there is no `uses:` line
pointing at rhiza and no cycle. They earn their place beside `security` because bandit
pattern-matches one file at a time and never follows a value across a boundary, and
because nothing else here scores this repository's own supply-chain posture.

There is still no `Makefile`: `scripts/gates.py` is the local way in (#66).

## How consumers used to select the checks

Until rhiza v1.3 each bundle shipped a make fragment and appended to a `RHIZA_CHECKS`
accumulator (`core`'s `quality.mk` seeded the two language-neutral checks; `python-core`,
`rust-core`, `go-core` and `tests` each added a `+=` line). v1.4 removed that synced make
layer: no `.rhiza/rhiza.mk`, no `.rhiza/make.d/`, no fragments. The generated `Makefile` holds
no recipe either. A `%:` catch-all forwards unmatched targets to the pinned `rhiza-task`.
