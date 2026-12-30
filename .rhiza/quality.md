# Quality charter

House rules for `/rhiza:quality` and `/rhiza:fix` in this repository. CLAUDE.md is the
fuller account; this file records only what a scoring run would otherwise get wrong or
re-propose. **This repository is not rhiza-managed, and having this file doesn't change
that.** There's no `.rhiza/template.yml`, so a quality run assesses it in degraded mode.

## Gates

There is no Makefile and no `rhiza-task` (#52). The gates are defined in
`.github/workflows/ci.yml`, copied into the README fence under *Running one by hand*, and
pinned together by `tests/repo/test_readme_gates.py`. Run each through the repo's own front door,
which executes that fence and carries CI's skip guard and environment:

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

- **`rhiza-test` keeps its `grep "skipped"` guard alongside `--rhiza-strict`** (#133). The
  flag fails only *unmeasured* skips; the guard fails every skip, which is stricter. Both
  stay on purpose. Don't file the guard as redundant.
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
  lives once, on its CI command line. A config table would be a second home for each.
- **A gate's environment is written twice, in `ci.yml` and in `GATE_ENV`** (#81). The
  README fence is run without a shell, so `KEY=value` can't live there.
  `tests/repo/test_readme_gates.py` pins the two in both directions.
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
| Coverage | the 100% floor in `ci.yml` |
| Test design | `scripts/planted_bugs.py`, weekly; its log lists the bugs the tests missed |
| Complexity | `C901` in `ruff.toml` |
| Architecture, messages, encodings, dependencies | `tests/repo/test_architecture.py` |
| Public interface, documented settings | `tests/repo/test_public_interface.py` |
| CI wiring, pinned actions, systems and versions tested | `tests/repo/test_workflows.py` |
| Checks that fail a correct project | `tests/checks/test_valid_projects.py` |
| Skips that read as passes | `tests/repo/test_skip_classification.py` |

## Emphasis

- **Always score cross-platform robustness.** Consumers run these checks on Windows, and
  the README bash check measured nothing there until #146.
- **Weight anything that lets a check skip and read as a pass** (#34, #117, #133). It's
  the failure this package exists to prevent, and it has recurred in every form so far.
- Style nits are the formatter's job, in CI. Don't file them.
