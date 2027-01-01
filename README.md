# pytest-rhiza

[![PyPI version](https://badge.fury.io/py/pytest-rhiza.svg)](https://pypi.org/project/pytest-rhiza/)

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python versions](https://img.shields.io/badge/Python-3.11%20%E2%80%A2%203.12%20%E2%80%A2%203.13%20%E2%80%A2%203.14%20%E2%80%A2%203.15-blue?logo=python)](https://www.python.org/)
[![CI](https://github.com/jebel-quant/pytest-rhiza/actions/workflows/ci.yml/badge.svg?event=push)](https://github.com/jebel-quant/pytest-rhiza/actions/workflows/ci.yml)
[![CodeQL](https://github.com/jebel-quant/pytest-rhiza/actions/workflows/codeql.yml/badge.svg?event=push)](https://github.com/jebel-quant/pytest-rhiza/actions/workflows/codeql.yml)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg?logo=ruff)](https://github.com/astral-sh/ruff)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/Jebel-Quant/pytest-rhiza/badge)](https://scorecard.dev/viewer/?uri=github.com/Jebel-Quant/pytest-rhiza)
[![Downloads](https://static.pepy.tech/personalized-badge/pytest-rhiza?period=month&units=international_system&left_color=black&right_color=orange&left_text=PyPI%20downloads%20per%20month)](https://pepy.tech/project/pytest-rhiza)

The checks of the [rhiza](https://github.com/jebel-quant/rhiza) template, as a pytest plugin. They
look at a repository itself, not at its code's behaviour: its metadata, version and tags, its
README, docs, workflows and tests. They work [without rhiza](#using-it-without-rhiza) as well.

## Try it on a project

```bash
uvx pytest-rhiza path/to/project
uvx pytest-rhiza https://github.com/owner/project
```

reports the mistakes in a Python project that does not have this package. It changes nothing there
and never runs the project's code, so it is safe on one you do not know: examples are not run, the
public API is not compared, and the project's pytest settings and `conftest.py` are not used.

It reports only what is wrong in any project, such as an action that is not pinned, an import cycle
or a link to a heading that is gone. `--all` adds size limits, private imports, rules about tests,
and rhiza's conventions for `pyproject.toml`. `--json` prints the report for another program.

Every check is listed with its outcome, and each finding with the reason for the rule, the code it is
about and the way out. On a terminal the report is in colour; `NO_COLOR=1` switches that off, and
`FORCE_COLOR=1` on, for a CI log. What could not be checked is listed at the end. Without a `src` folder, it reads the top-level
packages; `RHIZA_DOCTEST_FOLDERS` names others. A URL is cloned into a temporary folder, which is
deleted afterwards. A clone of your own needs all tags, or the version is not checked.
The exit status is 0 without findings, 1 with findings, and 2 if the checks could not run.

If the project is on GitHub, the command then offers to file the findings as issues, one for each
failed check:

```text
File issues in owner/project?

  [x] 1  no import cycles
  [ ] 2  every job has a time limit

number = select, a = all, p = preview, Enter = file 1 issue(s), q = quit
>
```

Nothing is selected at first, so Enter alone files nothing. A finding whose issue is still open is
not offered again. [`gh`](https://cli.github.com) files the issues under your login; without it, you
get a link for each that opens GitHub's form, filled in. For a folder, the issues go to the
repository of its `origin`. It asks only at a terminal, so never in CI, in a pipe or with `--json`.

## Install

```bash
uv add --dev pytest-rhiza
```

Then name the checks to run, from the repository root:

```bash
uv run pytest --pyargs pytest_rhiza.checks.test_readme pytest_rhiza.checks.test_pyproject
```

`uv run --with pytest-rhiza pytest …` does the same without adding a dependency.

In CI, add `--rhiza-strict` and check out with `fetch-depth: 0`, so that a check that could not
measure anything [fails instead of skipping](#strict-mode).

## The checks

| module | selected by | what it checks |
| --- | --- | --- |
| `test_readme` | `core` | `README.md` exists, and its [shell examples](#readme-examples) parse |
| `test_release_tags` | `core` | the newest version tag is on a commit some branch contains |
| `test_readme_validation` | `tests` | the README's [Python examples](#readme-examples) give the output they show |
| `test_pyproject` | `python-core` | `pyproject.toml`, and its version [against the tags](#versions-and-tags) |
| `test_docstrings` | `python-core` | the [examples in docstrings](#docstring-examples) give the output they show |
| `test_cargo_toml` | `rust-core` | `Cargo.toml`, and its version against the tags |
| `test_go_module` | `go-core` | `go.mod`, and the version constant against the tags |
| `test_workflows` | opt-in | [GitHub workflows](#workflows) are pinned, limited in time and safe |
| `test_docs` | opt-in | [documentation pages](#documentation-pages) are in the menu, and links find their heading |
| `test_imports` | opt-in | [imports](#imports) of private names, cycles and layers |
| `test_test_suite` | opt-in | every test [checks something](#tests), and none is switched off |
| `test_code_size` | opt-in | functions, classes and modules [stay small](#code-size) |
| `test_public_api` | opt-in | the public API is [as recorded](#public-api) |

The second column is the rhiza bundle that selects the check. Nothing selects the opt-in ones, so
name them yourself. The manifest checks also cover the bump-my-version config.

Installing the package also adds three fixtures: `root`, the repository under test as a `Path`;
`logger`; and `latest_tag`, the newest `vX.Y.Z` tag, or `X.Y.Z` in a project whose tags have no `v`.

## Settings

Everything is optional.

| setting | default | what it does |
| --- | --- | --- |
| `--rhiza-root DIR` | detected | the repository to check: otherwise the folder of the pytest config file, or the current one |
| `--rhiza-strict`, or `RHIZA_STRICT=1` | off | [fail a check that measured nothing](#strict-mode) |
| `RHIZA_DOCTEST_FOLDERS` | `src` | [the source folders](#docstring-examples), separated by spaces |
| `RHIZA_DOCTEST_EXCLUDE` | nothing | [files the doctests leave out](#docstring-examples), separated by spaces |
| `RHIZA_RELEASE_GRACE_DAYS` | 3 | [days a merged version bump may stay untagged](#versions-and-tags) |
| `RHIZA_RELEASE_FLOW=1` | off | [declare that the repository releases with `/rhiza:release`](#using-it-without-rhiza) |
| `RHIZA_UPDATE_API=1` | off | [rewrite the record of the public API](#public-api) |
| `RHIZA_EXECUTE_TIMEOUT` | 120 | seconds a README example may run |
| `RHIZA_INSPECT_TIMEOUT` | 30 | seconds a git query or a `bash -n` may take |

A number that is not a positive integer counts as not set, so a typo cannot remove a limit.

### In `pyproject.toml`

These go into `[tool.pytest-rhiza]`. An unknown or malformed one fails the check that reads the
table, so a typo cannot switch a rule off.

| setting | default | what it does |
| --- | --- | --- |
| `import-layers` | nothing | [the order of the modules](#imports), lowest layer first |
| `max-function-lines` | 70 | [lines in a function](#code-size) |
| `max-class-methods` | 35 | [methods in a class](#code-size) |
| `max-module-statements` | 350 | [statements in a module](#code-size) |
| `public-api` | tests/public_api.txt | [the file with the public API](#public-api) |
| `tests-without-assertion` | nothing | [tests that may check nothing](#tests) |
| `tests-may-skip` | nothing | [tests that may be switched off](#tests) |

## What the checks do

### README examples

`bash`, `sh` and `shell` fences have to parse with `bash -n`; they are never run. Directory trees
and fences with only comments are passed over. Label a session with prompts and output `console`.

`pycon` fences are run, all of them as one doctest from the repository root, so a name from one is
still there in the next. `ELLIPSIS` is on:

```pycon
>>> sorted({"b", "a"})
['a', 'b']
```

The older form still works: `python` fences run as one script, whose output has to match the
`result` fences. `+RHIZA_SKIP` after the language leaves out any fence.

### Docstring examples

Every `>>>` example in the source folders runs, in packages and in loose scripts. rhiza-task sets
`RHIZA_DOCTEST_FOLDERS` to the project's `source_folder`; set it yourself when you call pytest
directly and the code is not in `src`.

A module that cannot be imported fails the check, since its examples did not run. If only an
optional third-party package is missing, or one of several folders, that is a warning, and a
failure in [strict mode](#strict-mode). Name Python files that are data, such as templates, in
`RHIZA_DOCTEST_EXCLUDE="src/*/templates"`. The checks that only read the code need that in strict
mode too, if such a file is not valid Python.

### Versions and tags

The declared version may not be behind the newest tag. It may be ahead, as it is between the merge
of a version bump and its tag, but only for `RHIZA_RELEASE_GRACE_DAYS`. After that the release was
probably forgotten. The days count from the merge into the default branch, so an open release pull
request is fine.

### Workflows

`test_workflows` reads the workflows, and the composite actions in any folder, and reports:

- an action that is not pinned to a full commit
- a job without `timeout-minutes`, which can hang for six hours
- `continue-on-error: true`
- a tag, a branch, an input, event text, a secret or one of `vars` pasted into a `run:` script or
  the `script:` of `actions/github-script`, where it runs as code. Set it under `env:` and write
  `$NAME` in the script: `${{ env.NAME }}` pastes it as well, and is reported too. An expression
  that only compares it, such as `${{ github.ref == 'refs/heads/main' }}`, is fine. Outputs of
  steps and jobs are not reported, because the check cannot tell which of them hold such text

To keep one on purpose, give the reason in a comment on that line or directly above it:

```yaml
continue-on-error: true  # rhiza-allow: the badge service is often down
```

This check and the other opt-in ones, except `test_public_api`, leave out files listed in
`.rhiza/template.lock`, which the project cannot fix, and say how many.

### Documentation pages

`test_docs` checks that every page is in the `nav` of `mkdocs.yml`, or under mkdocs's own
`not_in_nav`, and that every link to a heading finds it. The second also covers `README.md` and
`CONTRIBUTING.md`, with or without mkdocs. A link into a page that the build completes, with
mkdocstrings for example, cannot be judged and is only warned about.

### Imports

`test_imports` reads the source folders and `tests`, and reports:

- **A private name imported from another module of the project,** such as `from ._http import _get`.
  The conventional gettext name `_` is allowed. Importing a private *module* is fine,
  including one represented by a type stub or a compiled extension.
- **An import cycle,** as the whole circle: `demo.a -> demo.b -> demo.a`. One that needs an import
  inside a function is reported by a test of its own, `test_no_import_cycles_through_functions`.
  An import under `if TYPE_CHECKING:` does not count. A cycle that exists only on some operating
  systems says so: `demo.a -> demo.b -> demo.a (only if sys.platform == 'win32')`.
- **An import against the layers,** if the project lists them, lowest first:

```toml
[tool.pytest-rhiza]
import-layers = [
    ["errors", "_logging"],
    ["risk", "objective"],
    ["optimizer"],
]
```

A module may import only from the layers below its own, so not from its neighbours either. A name
stands for a module, or a subpackage with everything in it. Every module has to be listed.

### Tests

`test_test_suite` reads the files in `tests`, without running them, and reports:

- **A test that checks nothing.** An `assert`, `pytest.raises`, an `assert_...` function,
  `check=True` for a child process and `warnings.simplefilter("error")` count as a check. So does a
  helper or fixture that contains one.
- **A test that is switched off,** with `skip`, `skipif`, `importorskip` or `xfail`, or never
  collected, because of `__test__ = False` or `collect_ignore`, or `--deselect`, `--ignore` or
  `--ignore-glob` in pytest's `addopts`.

List exceptions by test, file or folder. One that nothing needs any more fails too:

```toml
[tool.pytest-rhiza]
tests-without-assertion = ["tests/test_solver.py::test_accepts_a_singular_matrix"]
tests-may-skip = ["tests/windows"]
```

### Code size

`test_code_size` limits the lines of a function, the methods of a class and the statements of a
module, in the source folders. Docstrings do not count.

### Public API

`test_public_api` compares the public names with a text file, one line each, such as
`demo.prices.load(path, *, strict=True)`. So a renamed parameter or a changed default shows up in
the pull request. Write the file once, and again after a change you intend:

```bash +RHIZA_SKIP
RHIZA_UPDATE_API=1 make rhiza-test
```

Public is what a module lists in `__all__`. Without that, it is the classes and functions it
defines, and for a package also those it imports from its own modules. Modules with a leading
underscore are left out.

## Strict mode

A skipped check reads as a pass. `--rhiza-strict` or `RHIZA_STRICT=1` fails a check that skipped
because something was *missing*: the tags or commits in a shallow clone, a working `bash`, a source
folder, the folder `mkdocs.yml` names for the pages, an optional package, the record of the
public API. A file that is not valid for the Python
running the checks counts too. Such a reason starts with `unmeasured:`.
A check that has nothing to judge, such as the layers of a project that lists none, still skips.

It is off by default. A repository without a release has no tags yet, so it fails in strict mode
until the first one.

## Using it with rhiza

`make rhiza-test` runs the checks through rhiza-task, which selects them by the `layers` of the
project and pins this package. Both are settings in `pyproject.toml`:

```toml
[tool.rhiza-task]
layers = ["python"]
pytest-rhiza = "pytest-rhiza @ git+https://github.com/Jebel-Quant/pytest-rhiza@<version>"
```

`<version>` is a placeholder: nothing would keep a number here up to date.

## Using it without rhiza

Name the checks as above. One rule is about rhiza's own release workflow: that bump-my-version's
`commit` and `tag` are `false`, because `/rhiza:release` does both. It applies only to repositories
with a `.rhiza/template.yml` or with `RHIZA_RELEASE_FLOW=1`, and skips in all others.

## Development

```bash
uv sync
uv run pytest
```

### The gates

`scripts/gates.py` holds the command line of every gate, and CI runs each one through it:

```bash
python scripts/gates.py              # every gate except lowest-deps
python scripts/gates.py lint test    # just these
python scripts/gates.py --list       # the command lines, without running anything
```

| gate | what it checks |
| --- | --- |
| `lint` | every hook in `.pre-commit-config.yaml`, also on files git does not track yet, and no function in `src` or `scripts` above a complexity of 10 |
| `typecheck` | `ty` and `mypy --strict` over `src` and `scripts` |
| `docs-coverage` | a docstring on everything in `src`, `tests` and `scripts` |
| `deptry` | declared against imported dependencies |
| `security` | bandit over `src` and `scripts` |
| `audit` | known vulnerabilities in the locked dependencies |
| `license` | only permissive licences among the dependencies |
| `test` | the suite, at 100% coverage; in CI on three systems and five Python versions |
| `lowest-deps` | the suite with the oldest versions allowed. It rewrites `uv.lock` and puts it back, so it runs only when named or with `--all` |
| `rhiza-test` | this package's checks, on this repository. A skipped check fails it |
| `wheel` | the same from a freshly built package |

Branch protection requires `ci-gate`, which fails unless every job succeeded. `weekly.yml` runs
what is too slow or noisy for every push: the newest dependency versions, the links in this file,
whether an action was archived or found vulnerable, and `scripts/planted_bugs.py`, which plants
small bugs and counts how many the tests notice.

### Design notes

[CONTRIBUTING.md](CONTRIBUTING.md) explains the decisions behind this setup:

- [how the gates are wired](CONTRIBUTING.md#how-the-gates-are-wired), and why this repository
  runs its own checks
- [why there is no Makefile, and why nothing calls jebel-quant/rhiza](CONTRIBUTING.md#why-no-makefile-and-why-nothing-calls-jebel-quantrhiza)
- [how version pinning and the old `.rhiza/tests/` folder were settled](CONTRIBUTING.md#two-things-that-were-decided)

## License

MIT — see [LICENSE](LICENSE).
