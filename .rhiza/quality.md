# Quality charter

House rules for `/rhiza:quality` and `/rhiza:fix` in this repository. CLAUDE.md is the
fuller account; this file records only what a scoring run would otherwise get wrong or
re-propose. **This repository is not rhiza-managed, and having this file doesn't change
that.** There's no `.rhiza/template.yml`, so a quality run assesses it in degraded mode.

## Gates

There is no Makefile and no `rhiza-task` (#52). `scripts/gates.py` holds the gates, and CI runs
each of them through it:

- `python scripts/gates.py <gate>`, one gate per call. `python scripts/gates.py --list`
  names them. They are `lint`, `typecheck`, `docs-coverage`, `deptry`, `security`,
  `audit`, `license`, `test`, `rhiza-test` and `wheel`.
- **Don't run `lowest-deps` from a quality run.** It rewrites `uv.lock` while it runs,
  restoring it afterwards (#71, #137), and a measurement shouldn't touch the tree. CI runs
  it on every push.

## Scope

- `src/`, `scripts/` and `tests/` are all in scope. `scripts/gates.py` is measured like
  `src/` (#69): it decides whether every other gate is green.
- `.github/workflows/rhiza_release.yml` keeps its name because PyPI Trusted Publishing
  validates that exact path (#103). Don't file a rename.

## Accepted deviations

- **`rhiza-test` fails on every skip, on top of `--rhiza-strict`** (#133). The flag fails only
  *unmeasured* skips. Both stay on purpose. Don't file one as redundant.
- **`SyncedBumpversionConfig` holds `test_*` methods inside `_bumpversion.py`** (#14). What
  was duplicated across the Cargo and Go bundles was the assertions themselves, so the
  shared home holds them. `checks/` can't, because its modules are the published interface,
  one per synced file. Moving it was proposed in #122 and declined.
- **Modules under `checks/` are named `test_*.py`.** Consumers collect them out of
  site-packages by name, so the names are the interface. Test-layout parity is opted out
  in `[tool.check_test_layout]` for that reason. Tests are organised by behaviour.
- **`tests/` is not type-checked** (#67). `ty` and `mypy --strict` run over `src` and
  `scripts`. Don't file "type-check tests".
- **No `[tool.mypy]` table, and no coverage floor in `pyproject.toml`.** Every threshold
  lives once, in `scripts/gates.py`. A config table would be a second home for each.
- **Nothing here calls `jebel-quant/rhiza`, and the repo won't adopt its template.** rhiza
  depends on this package, so running rhiza's CI here would make this package's gates
  depend on rhiza, which itself depends on this package. Don't suggest `/rhiza:init` or
  `/rhiza:update`.
- **Runtime dependencies stay at three** (`pytest`, `pytest-timeout`, `packaging`). Every
  rhiza-managed repo installs this package, so anything added here reaches all of them.
- **`flag_set` lives in `_skips.py`** although `_bumpversion` uses it too. It has two
  callers. Revisit when a third environment switch appears, not before.

## Guards

These hold what earlier quality runs had to measure by hand. Check that they are still there
and still strict before measuring again. They cover the known ways of slipping, so new kinds of
defect are still worth looking for.

| Subcategory | Held by |
| --- | --- |
| Coverage | the 100% floor in `scripts/gates.py` |
| Test design | `scripts/planted_bugs.py`, weekly; its log lists the bugs the tests missed |
| Complexity, length of functions | `C901` and `PLR0915` in `ruff.toml`, and radon's count through `xenon` in the `lint` gate |
| Messages, encodings, dependencies | `tests/test_repository.py` |
| Which module may use what | `ruff.toml`, `import-layers` in `pyproject.toml` |
| Documented settings and options | `tests/test_repository.py` |
| Names of the checks and fixtures | `griffe check` before a release, see `CONTRIBUTING.md` |
| CI wiring, systems and versions tested | `tests/test_repository.py` |
| Versions of uv and of every downloaded tool | `scripts/requirements.txt`, `tests/test_repository.py` |
| Workflows: mistakes, pins, time limits, hidden failures, security holes; Dependabot's settings | `arbitre` in the `lint` gate, and weekly with `--online`; rules in `.github/arbitre.yaml` |
| Checks that fail a correct project | `tests/test_package.py` |
| Skips that read as passes | `tests/test_repository.py` |

## Emphasis

- **Always score cross-platform robustness.** Consumers run these checks on Windows, and
  the README bash check measured nothing there until #146.
- **Weight anything that lets a check skip and read as a pass** (#34, #117, #133). It's
  the failure this package exists to prevent, and it has recurred in every form so far.
- Style nits are the formatter's job, in CI. Don't file them.
