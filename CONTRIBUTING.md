# Contributing to pytest-rhiza

## Getting started

1. **Set up.** Install the locked environment, then wire the pre-commit hooks so the
   formatting gate can't surprise you:

   ```bash
   uv sync
   uvx prek install
   ```

2. **Run the gates.** `scripts/gates.py` runs every CI gate locally. How to call it is in the
   README under [*Running all of them*](README.md#running-all-of-them), and how it stays in
   step with CI is [below](#how-the-gates-are-wired). The gate command lines are in the
   README, so they aren't copied here.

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
`tests/repo/test_readme_pin.py` is what keeps a literal from creeping back.

**Removing the old folder: not required, because a leftover is inert.** The concern was
that a consumer keeps `.rhiza/tests/` on disk (a sync ceasing to deliver a file does not
delete it) and that the copy would then run twice, so a migration would need an explicit
removal step.

That was wrong, and for a reason worth knowing: the gate names **modules**, not paths. It
resolves `pytest_rhiza.checks.*` out of site-packages, so it never looks at the folder —
and `pythonpath = .rhiza/tests`, the one thing that used to make the folder importable, is
itself one of the five costs the README's *Why* section lists that the move removed. A leftover copy is unreachable
rather than duplicated. `rhiza-test` warns while the folder is still present, and deleting
it is tidying rather than a migration step.

## How the gates are wired

**The README's gate block is a copy, and `ci.yml` is the definition.** Until #58 the block did
not exist, on the #52 reasoning that a second home for a command line is a second thing to
keep correct — the same argument that removed the Makefile. What that left was a repository
where reproducing a red job meant opening a workflow file and reading YAML, which is a real
cost paid by every contributor, including the ones who never write CI.

So the copy is allowed and **pinned**: `tests/repo/test_readme_gates.py` asserts that every command
in the block is the one its job actually runs, and that no CI gate is missing from it. A
threshold edited in `ci.yml` and not in the README fails the suite, which is what makes one of
the two homes authoritative rather than merely first.

One thing in CI is deliberately not in the block. The `rhiza-test` job wraps its pytest call in
a `grep` guard that fails the job if any check *skips* (#34), and the guard is a property of
the pipeline rather than of the gate.

**`scripts/gates.py` runs that block rather than restating it** (#66): it parses the fence and
executes what it finds. The runner and `tests/repo/test_readme_gates.py` share the parser
deliberately — if the runner read the README its own way, that test would pin a parse that
nothing actually executes. It does three things beyond the block:

- **`lowest-deps` is excluded from a bare run** and needs naming (or `--all`), because
  rewriting your lockfile should be something you asked for. When the gate finishes, the runner
  writes the lock's pre-run bytes back and re-syncs with `--frozen`, in a `finally`, so a
  failing or interrupted run recovers too and even `--all` leaves `git status` clean (#71,
  #137).
- **`rhiza-test` carries the `grep` guard** and the environment its CI job sets, so a local pass
  means what CI's does instead of going green on `32 passed, 2 skipped`.
- **`lint` gets a second pass over anything git neither tracks nor ignores** (#89). Its
  documented command line is `prek run --all-files`, which means every file *git knows about* —
  so an untracked module is invisible to it, while `typecheck`, `docs-coverage` and `test` all
  walk the tree and see it. A fresh CI checkout has everything tracked, so the gap only ever
  showed up as a red CI job on a green local run. The extra pass is the same documented command
  with `--all-files` swapped for `--files <paths>`, not a second `prek` invocation. A file that
  is genuinely disposable belongs in `.gitignore`.

Every selected gate runs even after one fails — the same reason `ci-gate` aggregates rather
than the jobs depending on each other.

**The checks run against this repository too.** It is a Python project with a README, a
`pyproject.toml` and a release config, so it is a valid subject for its own assertions. That is
the `rhiza-test` job. It names the five modules this project is a subject for, and deliberately
not `test_cargo_toml` or `test_go_module`: there is no `Cargo.toml` or `go.mod` here for them to
judge, and a check with no subject skips, which reads as a pass (#34). `test_docs` is left out
for the same reason, as there is no mkdocs site, and `test_workflows` because the release
workflow does not meet its rules yet (#236).

Every assertion in those five has to *run*, not just not fail. rhiza's own `Rhiza repository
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

The cost of dropping the Makefile was real and was stated plainly in the README for three releases:
**no gate had a local entry point at all** (#49, #32). That was the call made in #52 — a
Makefile in a repo whose ecosystem retired make as an interface is a second thing to keep
correct — and it meant the only way to run a gate by hand was to read its command line out
of `ci.yml`, which #58 improved to a copy-paste out of the README.

`scripts/gates.py` closes it (#66) without giving any threshold a second home, because it
holds no recipes: it executes the README's gate fence, which `tests/repo/test_readme_gates.py` already
pins to `ci.yml`. That is the distinction #52 was actually protecting — not "no runner", but
no *second copy* of what to run. There is still no `Makefile`, and nothing here invokes
`rhiza-task`.

## How consumers used to select the checks

Until rhiza v1.3 each bundle shipped a make fragment and appended to a `RHIZA_CHECKS`
accumulator (`core`'s `quality.mk` seeded the two language-neutral checks; `python-core`,
`rust-core`, `go-core` and `tests` each added a `+=` line). v1.4 removed that synced make
layer: no `.rhiza/rhiza.mk`, no `.rhiza/make.d/`, no fragments. The generated `Makefile` holds
no recipe either. A `%:` catch-all forwards unmatched targets to the pinned `rhiza-task`.
