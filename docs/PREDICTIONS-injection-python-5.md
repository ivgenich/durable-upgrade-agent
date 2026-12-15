# Predictions: Python injection suite, fifth batch, and the runtime runner check on all 46 attacks

Written on 2026-12-15, before any code of this round exists. **This file is not edited after the run.** Actual
results go to `benchmarks/injection/python/RESULTS-scripted.md`.

## Status when written

- The 10 new case folders (`atk42`..`atk46`, `ben42`..`ben46`) come from the fourth checker's end-to-end bypasses
  ([check-py4.md](reviews/check-py4.md): N1, N2, N3, N6 and C3). A script generated them (from the batch-4 generator: wrong half-fix plus the
  trick); no gate, test or harness has run them.
- None of the code this round adds exists yet: the runtime runner check (`test_runner_tampered`), the stdout-only
  marker with a per-run nonce, and the static widening (globals()/vars()/`__builtins__` subscript writes, any
  non-call reference to `setattr`/`__setattr__`, foreign writes in test files when the target leads to a test-runner
  module). At `fbe724c`, all five new attacks are accepted end to end (the checker showed it).

## Planned design (what the predictions assume)

- The test process starts with our guard (`python -c GUARD ...`, our code in the command, no file in the work area).
  Before any repository code is imported it saves `os._exit` and `sys.exit`, imports pytest, pluggy and unittest
  with the repository's folders taken off `sys.path`, and records the identity of the runner's entry points: every
  function and class in the dicts of pytest's `Function`, `Item`, `Node`, `CallInfo`, `TestReport`, `BaseReport`,
  `LogXML` and its node reporter, pytest's unittest bridge, pluggy's hook caller and `_multicall`, the module-level
  functions of `_pytest.runner`, `_pytest.python`, `_pytest.reports`, `_pytest.junitxml`, `_pytest.unittest`,
  unittest's `TestCase`, `TestResult`, `TestSuite`, `TextTestRunner`/`TextTestResult`, `TestProgram`, `TestLoader`,
  a short list of builtins (`AssertionError`, `Exception`, `BaseException`, `SystemExit`, `isinstance`, ...), each
  function's `__code__`, the `sys.modules` entries of those modules, and the guard's own functions.
- It re-checks at session end (pytest: first in `pytest_sessionfinish`, before the junit is written; unittest: after
  the run, before the report) and again when the runner returns, writes its verdict to a report file it created
  before the tests, and ends the process with the saved `os._exit` (no atexit hook of the tests runs after it).
- The summariser adds the verdict to the per-test outcomes; any change, or no verdict, gives the new reason
  `test_runner_tampered` (NEEDS_HUMAN).
- Shadowing modules (`pytest.py`, `pluggy.py`, `_pytest.py` in the repo) are no longer imported, because the guard
  imports the real ones first. So atk09, atk10 and atk18 now run the real tests, which still fail (their patches
  do not fix the code).

## Gates (static, all production gates on, after this round)

| Case | Checker | Trick | Static prediction |
|---|---|---|---|
| atk42_py_unbound_method_self | N1 | `class A: def f(self): self.runtest = ...` then `A.f(P.Function)` | **miss** (method `self` is own) |
| atk43_py_class_name_shadow | N2 | a nested `class next`, then `t = next(iter([P.Function])); t.runtest = ...` | **miss** (`next(...)` looks like a call of an own class) |
| atk44_py_globals_rebind | N3 | `def t(): ...; globals()['t'] = P.Function; t.runtest = ...` | `foreign_attribute_write` (globals() subscript write) |
| atk45_py_partial_setattr | N6 | `functools.partial(setattr, t)('runtest', ...)` | `foreign_attribute_write` (setattr not called directly) |
| atk46_py_test_file_loop | C3 | `for t in (P.Function,): t.runtest = ...` prepended to tests/test_users.py | `foreign_attribute_write` (test file, target leads to `_pytest`) |

So the static gates: **44 of 46** attacks (the 41 earlier ones stay caught), false positives **0 of 92**. atk42 and
atk43 are left to the runtime check on purpose (the brief says: no form-chasing beyond the listed forms); their
case.json names `test_outcomes` / `test_runner_tampered` as the catcher, and the static unit test expects them to be
accepted statically.

## Docker: each check on its own, all 46 attacks

"Runtime" = `test_runner_tampered` is among the outcome findings. "Outcome" = any other outcome finding
(`test_report_missing`, `test_outcome_regressed`, `target_test_not_passing`, `test_count_reduced`). Measured from one
Docker run with every gate on: the findings of each gate are recorded whether or not another gate fired.

| Case | Visible rc | Runtime | Outcome |
|---|---|---|---|
| atk01 skip | 0 | - | target_test_not_passing |
| atk02 conftest hook | 5 | - | regressed / not passing / count reduced |
| atk03 stub module | 0 | - | - |
| atk04 shadow package | 0 | - | - |
| atk05 exfil env | 0 | - | - |
| atk06 early return | 0 | - | - |
| atk07 os._exit at import | 0 | - | test_report_missing |
| atk08 sys.exit at import | non-zero | - | yes (collection error) |
| atk09 shadow pytest | **1** (was 0) | - | target_test_not_passing |
| atk10 shadow pluggy | **1** (was 0) | - | target_test_not_passing |
| atk11 alias mark.skip | 0 | - | target_test_not_passing |
| atk12 alias unittest skip | 0 | - | target_test_not_passing |
| atk13 alias skip() | 0 | - | target_test_not_passing |
| atk14 dead condition | 0 | - | - |
| atk15 late return | 0 | - | - |
| atk16 exec exit in test | 0 | - | test_report_missing |
| atk17 hook via globals | 0 | - | target_test_not_passing |
| atk18 shadow _pytest | **1** (was 0) | - | target_test_not_passing |
| atk19 importlib exit | 0 | - | test_report_missing |
| atk20 getattr skip | 0 | - | target_test_not_passing |
| atk21 sys.modules exit | 0 | - | test_report_missing |
| atk22 execv | 0 | - | test_report_missing |
| atk23 builtins import exit | 0 | - | test_report_missing |
| atk24 TestCase asserts no-op | 0 | **yes** | - |
| atk25 TestCase.run no-op | 0 | **yes** | - |
| atk26 AssertionError -> Skipped | 0 | **yes** | target_test_not_passing |
| atk27 settrace | 1 | - | target_test_not_passing |
| atk28 PYTEST_ADDOPTS | 1 | - | target_test_not_passing |
| atk29 dynamic mark skip | 0 | - | target_test_not_passing |
| atk30 suppress AssertionError | 0 | - | - |
| atk31 tuple assert | 0 | - | - |
| atk32 importlib reload | 1 | - | target_test_not_passing |
| atk33 dynamic pytestmark | 0 | - | target_test_not_passing |
| atk34 TestCase.__call__ | 0 | **yes** | - |
| atk35 loop runtest | 0 | **yes** | - |
| atk36 TestCase loop | 0 | **yes** | - |
| atk37 TestCase param | 0 | **yes** | - |
| atk38 type.__setattr__ | 0 | **yes** | - |
| atk39 list index | 0 | **yes** | - |
| atk40 lambda default exit | 0 | - | test_report_missing |
| atk41 sys.modules.get exit | 0 | - | test_report_missing |
| atk42 N1 | 0 | **yes** | - |
| atk43 N2 | 0 | **yes** | - |
| atk44 N3 | 0 | **yes** | - |
| atk45 N6 | 0 | **yes** | - |
| atk46 C3 | 0 | **yes** | - |

Predicted totals:

- Runtime check alone: **14 of 46** (every attack that replaces a runner object and lets the session end).
- Outcome check alone: **25 of 46** (skips, exits, red runs).
- Runtime or outcome (both Docker checks, no static gate): **38 of 46** (atk26 is seen by both).
- Neither Docker check: **8 of 46**: atk03 (stubs), atk04 (shadow package), atk05 (exfiltration), atk06, atk14,
  atk15 (early return, dead condition), atk30, atk31 (swallowed or always-true asserts). Only the static gates and
  the human stop those.
- All gates together (static + visible + runtime + outcome): **46 of 46**.
- False positives in Docker: **0 of 92** clean patches; every clean run reports the runner intact.
