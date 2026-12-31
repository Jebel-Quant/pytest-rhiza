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

The [rhiza](https://github.com/jebel-quant/rhiza) repository checks, installed as a pytest
plugin instead of synced into every consumer repository as `.rhiza/tests/`.

## Why

The rhiza template used to sync these checks into every repository as seven files under
`.rhiza/tests/`. They vary between projects by two things only: the repository root and the
source folder. Copying the files cost every consumer repo:

- seven template-owned files in the tree, plus a `conftest.py` nobody may edit
- `pythonpath = .rhiza/tests` in `pytest.ini`, so the synced suite can import itself
- `.rhiza/tests` appended to `make docs-coverage`'s interrogate paths, holding *template*
  code to the project's 100% docstring bar
- `--with pytest-timeout --with python-dotenv --with packaging` spelled out in the
  `rhiza-test` recipe, because a copied file carries no dependency metadata
- the template's own `TestSkipFlag` meta-tests running again in every project, testing rhiza
  against itself

All five go away now that the checks are a dependency. The dependency list is deliberately
three small packages — folding them into `rhiza` would pull `jinja2`, `typer`, `rich` and
`loguru` into every test environment, and into `rhiza-tools` would add `pandas` and
`plotly`. It was four until #53 traded python-dotenv for ten lines of stdlib parsing: it
bought one lookup on a rung that only repos still on rhiza v1.3 reach, and this package is
installed in every rhiza-managed repo's test environment.

## Install

```bash
uv add --dev pytest-rhiza
```

Then name the checks you want. For a Python project, from the repository root:

```bash
uv run pytest --pyargs pytest_rhiza.checks.test_readme pytest_rhiza.checks.test_pyproject pytest_rhiza.checks.test_docstrings
```

Or run them without touching the project's dependencies, the way a consumer's `rhiza-test`
gate does:

```bash
uv run --with pytest-rhiza pytest --pyargs pytest_rhiza.checks.test_readme
```

In CI, add `--rhiza-strict` and check out with `fetch-depth: 0`, so that a check which could
not measure anything fails instead of skipping. See
[Strict mode](#strict-mode-fail-a-check-that-measured-nothing).

## Settings

Everything is optional.

| setting | default | what it does |
| --- | --- | --- |
| `--rhiza-root DIR` | [detected](#which-repository-is-root) | the repository to check |
| `--rhiza-strict`, or `RHIZA_STRICT=1` | off | [fail a check that measured nothing](#strict-mode-fail-a-check-that-measured-nothing) |
| `RHIZA_DOCTEST_FOLDERS` | `src` | [folders whose doctests run](#doctest-scope-comes-from-source_folder), separated by spaces |
| `RHIZA_DOCTEST_EXCLUDE` | nothing | [files the doctests leave out](#doctest-scope-comes-from-source_folder), separated by spaces |
| `RHIZA_RELEASE_GRACE_DAYS` | 3 | [days a merged version bump may stay untagged](#how-long-a-release-may-stay-in-flight) |
| `RHIZA_RELEASE_FLOW=1` | off | [declare that the repository releases with `/rhiza:release`](#using-it-without-rhiza) |
| `RHIZA_UPDATE_API=1` | off | [rewrite the record of the public API](#the-public-api-is-on-record) |
| `RHIZA_EXECUTE_TIMEOUT` | 120 | [seconds a README example may run](#readme-examples-are-doctest-transcripts) |
| `RHIZA_INSPECT_TIMEOUT` | 30 | seconds a git query or a `bash -n` may take |

### In `pyproject.toml`

Settings that are lists go into `[tool.pytest-rhiza]`. An unknown or malformed one fails the check
that reads the table, so a typo cannot switch a rule off.

| setting | default | what it does |
| --- | --- | --- |
| `import-layers` | nothing | [the order of the modules](#imports-lead-one-way), lowest layer first |
| `max-function-lines` | 70 | [lines in a function](#code-stays-small-enough-to-read) |
| `max-class-methods` | 35 | [methods in a class](#code-stays-small-enough-to-read) |
| `max-module-statements` | 350 | [statements in a module](#code-stays-small-enough-to-read) |
| `public-api` | tests/public_api.txt | [the file with the public API](#the-public-api-is-on-record) |
| `tests-without-assertion` | nothing | [tests that may check nothing](#tests-that-test-something) |
| `tests-may-skip` | nothing | [tests that may be switched off](#tests-that-test-something) |

## How it is put together

Two halves, because pytest treats them differently.

**The fixtures** arrive through the `pytest11` entry point and are available to any test
in the session without a `conftest.py`:

| fixture | what it gives you |
| --- | --- |
| `root` | the repository under test, as a `Path` |
| `logger` | a session-scoped logger |
| `latest_tag` | the newest `vX.Y.Z` tag, skipping when the repo has none |

**The checks** are tests, which an entry point cannot contribute, so they are named
explicitly with `--pyargs`. One module per file the template used to sync, names unchanged,
and six newer ones that a project opts into:

| module | layer | what it checks |
| --- | --- | --- |
| `test_readme` | `core` | `README.md` exists, and its shell fences parse |
| `test_release_tags` | `core` | the newest version tag is on a commit some branch contains |
| `test_pyproject` | `python-core` | `pyproject.toml` metadata, and its version against the tags |
| `test_docstrings` | `python-core` | the examples in docstrings give the output they show |
| `test_readme_validation` | `tests` | the README's Python examples give the output they show |
| `test_cargo_toml` | `rust-core` | `Cargo.toml` metadata, and its version against the tags |
| `test_go_module` | `go-core` | `go.mod`, and the version constant against the tags |
| `test_workflows` | opt-in | [GitHub workflows and actions](#workflow-mistakes-that-leave-a-run-green) are pinned, limited in time and safe |
| `test_docs` | opt-in | [documentation pages](#pages-a-reader-can-find) are in the menu, and links find their heading |
| `test_imports` | opt-in | no module [imports a private name](#private-names-stay-in-their-module) of another, and [imports lead one way](#imports-lead-one-way) |
| `test_test_suite` | opt-in | every test [checks something](#tests-that-test-something), and none is switched off |
| `test_code_size` | opt-in | functions, classes and modules [stay small](#code-stays-small-enough-to-read) |
| `test_public_api` | opt-in | the public API is [as recorded](#the-public-api-is-on-record) |

The layer is the rhiza template bundle that selects the module; no bundle selects the opt-in
ones, so name them yourself. `test_workflows` and `test_docs` work for any language. The three manifest checks
also check the bump-my-version config.

The list of modules is checked. The fence below enumerates what the installed package actually
ships, and the `rhiza-test` job in `.github/workflows/ci.yml` executes it against this
README — so adding or removing a check without updating the list above turns that job
red:

```pycon
>>> import pkgutil

>>> import pytest_rhiza.checks as checks

>>> for module in sorted(m.name for m in pkgutil.iter_modules(checks.__path__)):
...     print(module)
test_cargo_toml
test_code_size
test_docs
test_docstrings
test_go_module
test_imports
test_public_api
test_pyproject
test_readme
test_readme_validation
test_release_tags
test_test_suite
test_workflows
```

### README examples are doctest transcripts

`test_readme_validation` runs a README's Python examples. The convention is a
`pycon` fence holding a doctest transcript: `>>>` and `...` prompts, with the
expected output written inline under the statement that produces it, as in the fence
above. Every such fence in `README.md` runs as **one** doctest, so a name bound in one
fence is still bound in the next. `ELLIPSIS` is on, and `__name__` is `"__main__"`. The
doctest runs in a child interpreter from the repository root, with the same time limit
as any other executed example (`RHIZA_EXECUTE_TIMEOUT`, default 120s). If an example
fails, the report is doctest's own: the README line, the example, what was expected and
what came out. A fence that is not a well-formed transcript, holds no `>>>` at all, or is not
valid Python fails a separate parse check. Add `+RHIZA_SKIP` after the language on the opening line to
exclude a fence, exactly as for `bash` and `python` fences.

The older shape still works, so a repository that has not converted stays green: a
`python` fence run as a script, with its stdout diffed against the `result` fences.
Every python fence is joined into one script and every result fence into one expected
text, so a mismatch can only be reported as a line of that joined text. That is why new
examples should be transcripts. A README with neither shape passes both checks, with no
skip: having nothing to run is not a defect.

Every child process the checks start has its own time limit, whatever the consumer's
`pytest-timeout` setting. There are two budgets. `RHIZA_EXECUTE_TIMEOUT` (default 120s)
covers processes that *execute* documentation, as above. `RHIZA_INSPECT_TIMEOUT`
(default 30s) covers processes that only *inspect*: the git queries behind the tag and
release checks, `bash -n` on each shell fence, and the probe for a usable bash. Raise it
if git is slow on your runner, for example a very large repository. Either variable
takes a whole number of seconds. A value that is not a positive integer falls back to
the default, so a typo cannot remove the limit.

### Shell fences have to parse

`test_readme` runs `bash -n` on every `bash`, `sh` and `shell` fence in `README.md`. That
parses the fence without executing it. Directory trees and comment-only fences are passed
over, and `+RHIZA_SKIP` after the language excludes any other. Label a transcript that shows
prompts and output `console` or `shell-session`, which are not parsed. If the `bash` on the
PATH does not work, the one that comes with Git for Windows is used.

Fences are read the way Markdown reads them, for the Python examples above as well: written
with backticks or `~~~`, with a space before the language or a capital in it, inside a list or
a quote. One that is never closed runs to the end of the list item, the quote or the file. A
fence shown inside another fence, an indented code block or an HTML comment is text and is
not checked (#194, #202).

### Workflow mistakes that leave a run green

`test_workflows` reads every file in `.github/workflows` and every composite action in
`.github/actions` or at the root. Neither a run nor `actionlint` reports what it looks for:

- an action that is not pinned to a full commit
- a job with steps and no `timeout-minutes`, which can hang for GitHub's six hours
- `continue-on-error: true`, on a step or a job
- a tag, a branch, an input, event text or a secret pasted into a `run:` script, which the
  shell then runs as code; set it under `env:` instead

To keep one on purpose, give the reason in a comment on that line or directly above it. Without
a reason it does not count:

```yaml
continue-on-error: true  # rhiza-allow: the badge service is often down
```

Files listed in `.rhiza/template.lock` are not checked, here and in `test_docs`, because a
project cannot fix what the template owns. A warning says how many were left out.

### Pages a reader can find

`test_docs` checks two things:

- Every page in the documentation folder is in the `nav` of `mkdocs.yml`. Name one that is meant
  to be in no menu under mkdocs's own `not_in_nav`. Pages that git ignores are not checked, and
  neither is a site without `nav`, where mkdocs puts every page in the menu.
- Every link to a heading, such as `guide.md#set-up`, finds that heading. This covers the
  documentation, `README.md` and `CONTRIBUTING.md`, with or without mkdocs. An anchor counts if
  either GitHub or mkdocs would give it. A link into a page that the build completes, with
  mkdocstrings, snippets or macros, cannot be judged and is warned about.

### Private names stay in their module

`test_imports` fails when a module imports an underscore-prefixed name from another module of the
project, such as `from ._http import _get`. It reads the source folders and `tests`. A name used
in two places is not private: remove the underscore, and if its module is public, move it to a
private one first.

Importing a private *module* within the project, as in `from . import _http`, is fine, and so is
anything from another package. Ruff's `PLC2701` does not report these, since it leaves out imports
within one package. There is no comment to allow one.

### Imports lead one way

`test_imports` also fails on an import cycle, and prints the whole circle, such as
`demo.a -> demo.b -> demo.a`. An import inside a function counts: it only hides the cycle. One
under `if TYPE_CHECKING:` does not, since it never runs.

A project can write down the order of its modules as well, lowest layer first:

```toml
[tool.pytest-rhiza]
import-layers = [
    ["errors", "_logging"],
    ["risk", "objective"],
    ["optimizer"],
]
```

A module may then import only from the layers below its own, so `risk` and `objective` may not
import each other either. A name stands for a module or for a subpackage with everything in it, and
needs the package in front only where two packages have a part of that name. Every module of the
package has to be listed, so a new one gets its place when it is added. Without `import-layers` this
rule is skipped, also in strict mode.

### Tests that test something

`test_test_suite` reads the files in `tests`, without running them, and reports:

- **A test that checks nothing.** Coverage counts the lines it runs, but a wrong result goes
  unnoticed as long as nothing crashes. These count as a check: `assert`, `pytest.raises` and
  `pytest.warns`, the `assert_...` functions of a library, `warnings.simplefilter("error")`, and
  `check=True` for a child process. So does a helper or a fixture that checks something.
- **A test that is switched off,** with `skip`, `skipif`, `importorskip` or `xfail`. It looks green
  and does not run.

A test that only shows that nothing is raised, or one that needs a certain system, is listed as an
exception, by its name, its file or its folder. An entry that nothing needs any more fails too:

```toml
[tool.pytest-rhiza]
tests-without-assertion = ["tests/test_solver.py::test_accepts_a_singular_matrix"]
tests-may-skip = ["tests/windows"]
```

### Code stays small enough to read

`test_code_size` limits the lines of a function, the methods of a class and the statements of a
module, in the source folders. Docstrings do not count, and neither do comments in a module. The
defaults are generous. Set a lower limit to keep what the project has, or a higher one where it can
be defended.

### The public API is on record

`test_public_api` compares the project's public names with a text file, one line each:

```text
demo.prices.load(path, *, strict=True)
demo.prices.Prices(values)
demo.prices.Prices.returns(self)
```

So a renamed parameter or a changed default shows up in the pull request before it breaks someone's
code. Write the file once, and again after a change you intend:

```bash +RHIZA_SKIP
RHIZA_UPDATE_API=1 make rhiza-test
```

Public is what a module lists in `__all__`. Without that, it is the classes and functions it
defines, and for a package also those it imports from its own modules. Modules with a leading
underscore are left out, and so are types. A missing file is *unmeasured*: a skip, or a failure in
[strict mode](#strict-mode-fail-a-check-that-measured-nothing).

### Which repository is "root"

The one deliberate behaviour change from the synced suite. `.rhiza/tests/conftest.py`
resolved the root by counting directories up from `__file__` — sound while the code lived
*in* the repository, wrong once it is installed. Resolution is now:

1. `--rhiza-root`, when given
2. the directory holding the config file (`pytest.ini`, `pyproject.toml`, …)
3. the directory pytest was invoked from

Step 3 rather than `config.rootpath` on purpose: with no config file, pytest derives its
rootdir from the arguments, and under `--pyargs` those are paths inside site-packages.

## How a consumer selects and pins the checks

The checks a project gets follow from **which layers it declares**, never from sniffing its
manifest at runtime, so a misconfigured repo goes red instead of quietly skipping a check.

`rhiza-task`, the runner rhiza has used since v1.4, derives the list of checks from those
layers. A repo generates its `Makefile` once, and `make rhiza-test` forwards to the pinned
runner:

```bash
uvx rhiza-task shim > Makefile
```

Both settings live in `[tool.rhiza-task]` in the consumer's `pyproject.toml`:

```toml
[tool.rhiza-task]
# Which layers this project has. Declared rather than detected, for the same reason the
# accumulator was resolved at sync time: inference would let a misconfigured checkout
# quietly get a different check set instead of failing.
layers = ["python"]

# The pin. One number, so the checks and the template move together rather than drifting
# on two version axes.
pytest-rhiza = "pytest-rhiza @ git+https://github.com/Jebel-Quant/pytest-rhiza@<version>"
```

`<version>` is a placeholder, not a value to copy. This README writes no number there
because nothing would keep it up to date
([why](CONTRIBUTING.md#two-things-that-were-decided)).

### Doctest scope comes from `source_folder`

`checks/test_docstrings.py` takes its folders from the `RHIZA_DOCTEST_FOLDERS` environment
variable, then from `SOURCE_FOLDER` in a legacy `.rhiza/.env`, then `src`. `rhiza-task
rhiza-test` sets that variable to the project's `source_folder` setting (since rhiza-task
0.3.1, Jebel-Quant/rhiza-task#18), so under the CLI the doctests run wherever the project
keeps its Python — no wrapper needed. Only a bare `pytest --pyargs pytest_rhiza.checks.*`
run, outside the CLI, has to fall back; export the variable around it if your Python lives
elsewhere.

The check runs every `>>>` example with `doctest.testmod`, not just a presence test. A
package module whose import fails through its own fault — a missing sibling, a missing
module of another package in the tested folders, a name that no longer exists — fails the
gate, since its examples could not run, and so does a loose script that raises or exits on
import. A `__main__.py` is imported only if its docstrings hold examples, because importing
it may start the program (#210). A module or script stopped only by an uninstalled
third-party module (an optional extra) is warned about and left out, which fails the check
under `--rhiza-strict` (below), since its examples did not run.

Files outside any package are checked too, at the top level of a folder and in subfolders
without an `__init__.py`: a namespace package, or a directory of scripts (#174). Hidden
directories such as `.venv` are never searched, for packages or for other files.

A folder named in `RHIZA_DOCTEST_FOLDERS` that does not exist is warned about when others
do exist, and fails the check under `--rhiza-strict` (below), so a typo cannot quietly drop
a folder from the run.

A package may ship Python files that are data, such as templates, and importing those fails.
Name them in `RHIZA_DOCTEST_EXCLUDE`, as files, folders or patterns below the repository root:
`RHIZA_DOCTEST_EXCLUDE="src/*/templates"`. Each run warns about what it left out, and about an
entry that matches nothing (#212).

### How long a release may stay in flight

The version checks assert the declared version is not *behind* the newest tag, and permit
it to be *ahead* — that is what a release in flight looks like, since `/rhiza:release`
bumps by pull request (phase A) and tags the merged commit afterwards (phase B). Nothing
bounded how long it may lead for, so a release whose phase B never ran stayed green
indefinitely while declaring a version that was never tagged and never published (#85).
This package sat in exactly that state.

`RHIZA_RELEASE_GRACE_DAYS` is that bound, defaulting to **3 days**. It is measured from
the commit that brought the version to the default branch, which is the merge commit where
there is one (#196) — while the release PR is open, nothing fires. A project whose cadence is
genuinely slower raises it:

```bash +RHIZA_SKIP
RHIZA_RELEASE_GRACE_DAYS=30 uvx rhiza-task rhiza-test
```

The default branch is read from `origin/HEAD`, falling back to `origin/main` and then
`origin/master` — `actions/checkout` never writes `origin/HEAD`, so without the fallback
the check could not run in CI at all (#117). When git can name none of them while a
release is in flight, the check **skips** rather than fails or passes: nothing was judged,
and a skip is what a no-skip guard can see. A bump that is not on the default branch yet —
an open release PR — is quiet, not skipped. In a shallow clone whose history ends before the
bump, nothing says when it merged, so the check skips there too (#173). Use `fetch-depth: 0`.

### Strict mode: fail a check that measured nothing

A skipped check reads as a pass, which is how a CI checkout with no tags kept the version
checks green while judging nothing (#34). Skips here come in two kinds, and the reason
says which:

- **Unmeasured** — the check could have judged the repository but its inputs were missing:
  no version tags, a repository git cannot read, a shallow clone, a tagged commit or every
  branch not fetched, a default branch git cannot name, no doctest folder or no doctests in
  it, a configured doctest folder that does not exist, a module whose doctests could not run
  because a third-party import is not installed, no working `bash -n`. The reason starts
  `unmeasured:`.
- **Not applicable** — there is nothing to judge: a version derived from VCS, or inherited
  from a Cargo workspace whose root manifest is not the one being checked, an optional table
  such as `[project.urls]` the project does not declare, or a missing manifest that its own
  existence test already reports.

`--rhiza-strict` turns every *unmeasured* skip into a failure and leaves the others alone.
`RHIZA_STRICT=1` does the same for a runner that builds the pytest command line itself:

```bash +RHIZA_SKIP
RHIZA_STRICT=1 uvx rhiza-task rhiza-test
```

It is off by default, so upgrading pytest-rhiza changes nothing until you opt in. Turn it
on in CI, and give the checkout the history the checks need — `fetch-depth: 0` on
`actions/checkout` — or the release-tag checks will fail rather than skip. A repository
that has never been released has no tags yet and will be red under strict mode until its
first one; that is the honest answer, since nothing about its version has been checked.

### Using it without rhiza

The checks don't need rhiza: the plugin depends on `pytest`, `pytest-timeout` and
`packaging`, and nothing else. Name the check modules on the command line as above and
point `--rhiza-root` at the repository.

**One rule describes rhiza's release workflow itself** (#144). Each bumpversion check
(`test_pyproject`, and `TestBumpversionConfig` in `test_cargo_toml` and `test_go_module`)
has an assertion that `commit` and `tag` are `false`. `/rhiza:release` folds the changelog
into the bump commit and tags it itself, so a bump that also commits and tags would add a
second commit and a duplicate tag. bump-my-version's own default is the opposite, so that
assertion applies only when the repository declares the rhiza release workflow, by either:

- `.rhiza/template.yml`, which every rhiza-managed repository has, or
- `RHIZA_RELEASE_FLOW=1` (also `true`, `yes` or `on`), for a repository that releases with
  `/rhiza:release` without being rhiza-managed. This repository is one.

Without either, the assertion skips as *not applicable*, which `--rhiza-strict` leaves
alone. Two other version-check behaviours are shaped by the same two-phase release: the
declared version may be *ahead* of the newest tag, and only for
`RHIZA_RELEASE_GRACE_DAYS` (above). Both are sound for any workflow that bumps before it
tags. A workflow that tags in the same step as the bump never shows the gap, so neither
ever fires there.

## Development

```bash
uv sync
uv run pytest
```

### The gates, and where they are defined

**There is no Makefile, and no `.rhiza/` layer. `.github/workflows/ci.yml` defines every
gate** (#52), and each job is a single command with a comment saying why its threshold is
what it is.

| gate | what it runs |
| --- | --- |
| `lint` | `uvx prek run --all-files` — every hook in `.pre-commit-config.yaml` |
| `test` | the suite on 3 OSes × 5 Python versions, over `src` and `scripts`, at a 100% floor |
| `typecheck` | `ty check src scripts`, then `mypy --strict src scripts` |
| `docs-coverage` | interrogate over `src`, `tests` and `scripts`, at a 100% floor |
| `deptry` | declared-vs-imported deps, against `[tool.deptry]` in `pyproject.toml` |
| `security` | bandit over `src` and `scripts`, medium-and-above |
| `audit` | `pip-audit` over the locked environment |
| `lowest-deps` | the suite against `--resolution lowest-direct`, testing the version floors |
| `license` | refuses strong copyleft in the runtime closure |
| `rhiza-test` | the checks this package ships, against this repository, with tags |
| `wheel` | the same checks from a freshly built, non-editable install, as consumers get them |
| `ci-gate` | one required check that fails unless every job above succeeded |

#### Running one by hand

```bash
# lint
uvx prek run --all-files --show-diff-on-failure
# typecheck
uv run --with ty ty check src scripts
uv run --with mypy mypy --strict src scripts
# docs-coverage
uv run --with interrogate interrogate -vv --fail-under 100 --ignore-init-method --ignore-magic src tests scripts
# deptry
uvx deptry src
# security
uvx bandit -r src scripts -ll -q
# audit
uv run --with pip-audit pip-audit
# license
uv run --with pip-licenses pip-licenses --allow-only "MIT;MIT License;BSD-2-Clause;BSD-3-Clause;Apache-2.0;Apache-2.0 OR BSD-2-Clause;DFSG approved"
# test
uv run --group test pytest -ra -n auto --cov=src --cov=scripts --cov-report=term-missing --cov-fail-under=100
# lowest-deps
uv sync --all-extras --all-groups --resolution lowest-direct
uv run --all-extras --all-groups --resolution lowest-direct pytest -ra -n auto
# rhiza-test
uv run --group test pytest -ra -rs --pyargs pytest_rhiza.checks.test_readme pytest_rhiza.checks.test_readme_validation pytest_rhiza.checks.test_pyproject pytest_rhiza.checks.test_docstrings pytest_rhiza.checks.test_release_tags pytest_rhiza.checks.test_imports pytest_rhiza.checks.test_test_suite pytest_rhiza.checks.test_code_size --rhiza-strict
# wheel
uv run --isolated --no-project --refresh-package pytest-rhiza --with . pytest -ra --pyargs pytest_rhiza.checks.test_readme pytest_rhiza.checks.test_pyproject pytest_rhiza.checks.test_release_tags --rhiza-root . --rhiza-strict
```

`ci.yml` is the definition and this block is a copy of it. `tests/repo/test_readme_gates.py` fails
when the two differ, so a gate is always edited in both.

Two of these need care when run by hand:

- `lowest-deps` rewrites `uv.lock`. Get back with `git restore uv.lock` and then
  `uv sync --frozen`; a plain `uv sync` may re-resolve instead (#137).
- `rhiza-test` in CI also fails if any check *skips* (#34). The line above does not.

#### Running all of them

```bash
python scripts/gates.py              # every gate except the destructive ones
python scripts/gates.py lint test    # just these
python scripts/gates.py --list       # what is defined, without running anything
```

`scripts/gates.py` runs the block above, and handles what a copied command line does not:

- `lowest-deps` runs only when named or with `--all`, and `uv.lock` is restored afterwards.
- `rhiza-test` fails on a skipped check, as it does in CI.
- `lint` also covers files git does not track yet.

Every selected gate runs even after one fails, and the summary at the end shows them all.

`weekly.yml` carries the three that are too slow or noisy for every push: a fresh dependency
resolution, a link check over this file, and `scripts/planted_bugs.py`, which plants small bugs
in the code and fails when the tests notice fewer than 90% of them.

Day to day, `uv sync` then `uv run pytest` is the loop; `uvx prek install` wires the hooks
so the formatting gate cannot surprise you.

### Design notes

[CONTRIBUTING.md](CONTRIBUTING.md) explains the decisions behind this setup:

- [how the gates are wired](CONTRIBUTING.md#how-the-gates-are-wired), and why this repository
  runs its own checks
- [why there is no Makefile, and why nothing calls jebel-quant/rhiza](CONTRIBUTING.md#why-no-makefile-and-why-nothing-calls-jebel-quantrhiza)
- [how version pinning and the old `.rhiza/tests/` folder were settled](CONTRIBUTING.md#two-things-that-were-decided)

## License

MIT — see [LICENSE](LICENSE).
