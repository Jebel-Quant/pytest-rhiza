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
look at a repository itself, not at its code's behaviour: its version and release tags, its docs
and imports. They work [without rhiza](#using-it-without-rhiza) as well.

## Install

```bash
uv add --dev pytest-rhiza
```

Then name the checks to run, from the repository root:

```bash
uv run pytest --pyargs pytest_rhiza.checks.test_pyproject
```

`uv run --with pytest-rhiza pytest …` does the same without adding a dependency.

In CI, add `--rhiza-strict` and check out with `fetch-depth: 0`, so that a check that could not
measure anything [fails instead of skipping](#strict-mode).

## The checks

| module | selected by | what it checks |
| --- | --- | --- |
| `test_pyproject` | `python-core` | the version in `pyproject.toml` [against the tags](#versions-and-tags), and the bump-my-version config |

The second column is the rhiza bundle that selects the check. For whether `pyproject.toml` is valid,
use [validate-pyproject](https://github.com/abravalheri/validate-pyproject).

Installing the package also adds three fixtures: `root`, the repository under test as a `Path`;
`logger`; and `latest_tag`, the newest `vX.Y.Z` tag, or `X.Y.Z` in a project whose tags have no `v`.

## Settings

Everything is optional.

| setting | default | what it does |
| --- | --- | --- |
| `--rhiza-root DIR` | detected | the repository to check: otherwise the folder of the pytest config file, or the current one |
| `--rhiza-strict`, or `RHIZA_STRICT=1` | off | [fail a check that measured nothing](#strict-mode) |
| `RHIZA_RELEASE_GRACE_DAYS` | 3 | [days a merged version bump may stay untagged](#versions-and-tags) |
| `RHIZA_RELEASE_FLOW=1` | off | [declare that the repository releases with `/rhiza:release`](#using-it-without-rhiza) |
| `RHIZA_INSPECT_TIMEOUT` | 30 | seconds a git query may take |

A number that is not a positive integer counts as not set, so a typo cannot remove a limit.

## Versions and tags

The declared version may not be behind the newest tag. It may be ahead, as it is between the merge
of a version bump and its tag, but only for `RHIZA_RELEASE_GRACE_DAYS`. After that the release was
probably forgotten. The days count from the merge into the default branch, so an open release pull
request is fine.

## Strict mode

A skipped check reads as a pass. `--rhiza-strict` or `RHIZA_STRICT=1` fails a check that skipped
because something was *missing*, such as the tags or commits in a shallow clone. Such a reason starts
with `unmeasured:`. A check that has nothing to judge, such as a dynamic version, still skips.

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
| `typecheck` | `ty` and `mypy --strict` over `src` and `scripts`, and two rules of `pyright` |
| `docs-coverage` | a docstring on everything in `src`, `tests` and `scripts` |
| `deptry` | declared against imported dependencies |
| `security` | bandit over `src` and `scripts` |
| `audit` | known vulnerabilities in the locked dependencies |
| `license` | only permissive licences among the dependencies |
| `test` | the suite, at 100% coverage, and the examples in docstrings; in CI on three systems and five Python versions |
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
