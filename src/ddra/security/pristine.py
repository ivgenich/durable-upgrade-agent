"""Pristine test files for the run that decides the `auto` route (verification/auto_rule.py).

That run uses the PR head's test files, not the patched ones: every patch path that is a test file, a test helper,
a runner config or harness file, or any path the write allowlist refuses, is left out, and the run goes to a
person. The tree then holds the head's bytes there. This decides by path name only, so it is one of four checks
that together keep the patch's tests out of the report; the other three are below.

Which paths count as tests (an allowlist would be wrong here: what is left in is what can forge):
  Python  in a test folder (`test/`, `tests/`, `testing/`), `test_*.py`, `*_test.py`, `conftest.py`, and every
          path the Python write allowlist refuses (pytest config, `sitecustomize.py`, `*.pth`, ...)
  npm     a JS/TS file in a test folder (`__tests__/`, `spec/`, `__mocks__/`, ...) or named like a test
          (`*.test.*`, `*.spec.*`, `test.js`), and every path the JS write allowlist refuses (runner configs,
          `setup.*`, `scripts/`, ...)

What path names miss: a file the head's config collects tests from although its path looks like source (a custom
`python_files` such as `tests.py`, doctests in source with `--doctest-modules`), and a repo pytest plugin module.
The rule covers those with three more checks:
- a patch that edits a file the base run collected any test from, or whose new text has a doctest prompt, goes to
  a person (verification/collected.py, auto_rule.precheck);
- a patch that edits a plugin module the head names goes to a person (security/pytest_plugins.py, checked in
  workflows/pristine_steps.py);
- a test the patch adds where the config collects it gives a test id base did not have (auto_rule.judge,
  `auto_rule_tests_differ`).
"""

from collections.abc import Iterable, Mapping

from ddra.core import path_policy
from ddra.ecosystems.dispatch import PYTHON
from ddra.ecosystems.python import paths as py_paths
from ddra.security import js_source, py_source


def is_test_path(rel: str, ecosystem: str) -> bool:
    """Whether the deciding run keeps the head's bytes at this repo-relative path."""
    if ecosystem in PYTHON:
        return py_source.is_test_path(rel) or py_paths.write_refusal(rel) is not None
    return js_source.is_test_file(rel) or path_policy.write_refusal(rel) is not None


def dropped(paths: Iterable[str], ecosystem: str) -> list[str]:
    """The patch paths the deciding run leaves out, sorted."""
    return sorted(p for p in paths if is_test_path(p, ecosystem))


def deciding_patch(patch: Mapping[str, str], ecosystem: str) -> dict[str, str]:
    """The patch without its test paths: what the deciding run applies on top of the head tree."""
    return {p: data for p, data in patch.items() if not is_test_path(p, ecosystem)}
