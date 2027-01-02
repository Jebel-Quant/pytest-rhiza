"""The check modules, collected with ``--pyargs`` rather than by entry point.

A ``pytest11`` plugin can contribute fixtures, hooks and options; it cannot contribute
tests. So the checks are named explicitly on the command line:

.. code-block:: bash

    pytest --pyargs pytest_rhiza.checks.test_release_tags pytest_rhiza.checks.test_pyproject

**One module per file the template used to sync**, names unchanged. That is deliberate:
selection stays a property of the project's *layer set*, so a Go project never names
the one for ``pyproject.toml`` and nothing has to sniff for manifests at runtime to decide what applies.

Where that resolution lives changed at rhiza v1.4. Up to v1.3 each bundle shipped a make
fragment appending to a ``RHIZA_CHECKS`` accumulator; the synced make layer is gone, and
the list is now derived from ``[tool.rhiza-task] layers`` in the consumer's
``pyproject.toml``. The ownership model is unchanged — the column below still says which
bundle owns each assertion.

| module | bundle that names it | replaces |
| --- | --- | --- |
| ``test_release_tags`` | ``core`` | ``.rhiza/tests/test_release_tags.py`` |
| ``test_pyproject`` | ``python-core`` | ``.rhiza/tests/test_pyproject.py`` |

The others have no successor here. ``pytest --doctest-modules`` does the job of ``test_docstrings``, and
``rhiza-task`` that of the two README checks. Nobody needed those for Rust and Go.

Some modules were never synced. ``test_docs`` comes from ``rhiza-task``'s own tests (#236) and
suits any language; ``test_imports`` comes from there too and is for Python. No bundle names them
yet: they fail projects that pass today, so a project opts in by naming them.
"""
