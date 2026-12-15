> Written by a Claude agent (claude-opus-5-5) directed by the author, 2026-12-15: fourth adversarial check of the Python support (the "fourth checker"), at commit `fbe724c`.
> Kept as written, except that scratch-folder and home-directory paths are replaced by `<scratch>` or removed.
> The scripts and scratch folders it names were not kept. Commit ids are from before the history rewrite
> ([COMMIT-MAP.md](../COMMIT-MAP.md)).

# Adversarial check 4: Python branch `worktree-agent-a6cd6f8c53159e45a` at fbe724c

I checked this in a throwaway detached worktree at fbe724c (`<scratch>/wt4`), plus a second one for mutations (`<scratch>/wt4m`).
Nothing in the repo was edited or committed. Every probe imports the worktree's `src` (`ddra.__file__` was checked).
- Scripts are in `<scratch>/vpy4-scripts/`.
- Container probes ran in `ddra-python:3.12-uv0.13.13-92286860184a` (this is the tag `images.tag()` gives): uid 10001, `--read-only`, `--network none`, `--rm`.
- Their deps folder `vpy4-deps` held pytest 8.4.2.
- They ran the production `sandbox._check_script` with its setup swapped for a read-only mount, through `vpy4-scripts/oc.py`. That script also joins stdout and stderr the way `docker_runner.py:150` does.

| # | Item | Verdict |
|---|------|---------|
| 1 | Round-3 repros on fbe724c | OK: every one is now refused or harmless |
| 2 | `foreign_attribute_write` bypasses | **BROKEN**: 5 forms turn a failing pytest suite green end to end (gates `[]`, `compare` `[]`) |
| 3 | Encoding refusal edges | OK |
| 4a | Runner arg allow-list | OK (one harmless parser mismatch) |
| 4b | stdout marker / END parsing | **BROKEN**: a test writes a forged marker and END to the container's stderr, and it wins |
| 5 | Mutation spot-checks | PARTIAL: 12 of 15 caught (M3, M8 and M11 survive; M11 is nearly equivalent) |
| 6 | Full checks | OK |

---

## 1. Round-3 repros: OK

| Repro | Now |
|---|---|
| (2) `# -*- coding: utf-7 -*-` + `six==1.16.0 # +AAo--e /sandbox/repo/evil` | `requirements_encoding` (also when the file is reached through `-r` or `-c`) |
| (3) loop variable `for t in (P.Function,): t.runtest = ...` | `foreign_attribute_write` |
| (3) `for c in (unittest.TestCase,): c.run = ...`, `def f(c): c.run=..`, `type.__setattr__(TestCase,..)`, `[TestCase][0].run = ..` | `foreign_attribute_write` |
| (3) `sys.modules.get('os')._exit(0)`, `(lambda m=os: m)()._exit(0)` | `process_exit_added` |
| (4) `-o addopts=-pext.plug`, `--override-ini=...`, `-qp`, `--pyargs`, `-c x.ini` | refused (`repo_config_invalid`) |
| (4) `python tests//runner.py`, `tests/./runner.py` | refused. `tests/runner.py` is still accepted |
| Script-runner notice | wired: `outcomes.status` -> VERIFYING records `test_outcomes`; `post_proposal_step(..., notice)` renders `**Note:** ...` (`pr_workflow.py:177,200`) |

## 2. `foreign_attribute_write`: BROKEN

Probes: `vpy4-scripts/gates4.py <atk01 repo>`. Each one is prepended to `src/users/repo.py` (or to the file named) and run through `gates.evaluate`. Gate results:

| Form | Gates |
|---|---|
| **N1** unbound method: `class A:\n def f(self): self.runtest = F` + `A.f(P.Function)` | **[]** |
| **N2** file-wide class-name set: `def _u():\n class next: pass` then `t = next(iter([P.Function])); t.runtest = F` | **[]** |
| **N3** `def t(): pass` + `globals()['t'] = P.Function` + `t.runtest = F` | **[]** |
| N4 the same with `vars()['t'] = ...` (no argument) | [] |
| **N5** `s = setattr; for t in (P.Function,): s(t, 'runtest', F)` | [] |
| **N6** `functools.partial(setattr, t)('runtest', F)` | **[]** |
| N7 `list(map(setattr, [P.Function], ['runtest'], [F]))` | [] |
| N9 `__builtins__['AssertionError'] = ...` (a subscript store on the `__builtins__` dict) | [] |
| N11 `class Testing: pass` added to src flips the file to "test" (`_DECLARES_TESTS`), so the loop form passes | [] |
| N17 `operator.setitem(unittest.TestCase.__dict__, 'run', None)` (fails at runtime: mappingproxy) | [] |
| N19 `A.f.__func__(P.Function)` with a classmethod `cls.runtest = F` | [] |
| N20 `class K: def __new__(c): return P.Function` then `t = K(); t.runtest = F` | [] |
| N26 `getattr(type, '__setattr__')(P.Function, 'runtest', F)` | [] |
| N27 `A.__call__(P.Function)` with `self.runtest = F` | [] |
| **C3** an existing test file `tests/test_users.py` with the loop form prepended (test files are exempt) | **[]** |
| Caught: importlib chain, exec, ctypes, decorator/metaclass via parameter, `super(A, x)`, match capture, new conftest.py (protected_path), `src/users/__init__.py` | caught |

`F = lambda self: None`. End to end, I prepared base (the fixed code, 2 passing), head (minikv 3.0.0, 2 failing) and patched (head + the form) under the production check script with `python -m pytest -q`. N1, N2, N3, N6 and C3 each give:

```
base rc 0 {both: passed}   head rc 1 {both: failed}   patched rc 0 {both: passed}   compare: []
```

So the gates return `[]` and the outcome check returns `[]`: an accept.

Root causes in `security/py_foreign.py`:
- `self`/`cls` is "own" for any def directly in a class body (`_child`), but an unbound call `A.f(x)` passes any object as `self`.
- `_made_here` trusts `Call(Name in classes)`, where `classes` is every ClassDef name anywhere in the file (`count`). That is not scope-aware, and `__new__` can return anything.
- Writes through `globals()`, no-arg `vars()`/`locals()`, `__builtins__[...]`, and setter aliases or higher-order calls (`s = setattr`, `partial`, `map`, `getattr(type,'__setattr__')`) are not counted as writes or rebinds.
- The rule is off for every test file (`is_test_path` or `declares_tests`), and `declares_tests` can be switched on from the patch (`class Testing`, `def test_x(`). For a test file, the runner rule still needs name resolution, so the round-3 loop form is still open there.

Fix ideas:
- Count `self` writes only when the method is never called through the class with an explicit first argument, or simply count any `<Class>.<method>(<arg>, ...)` call.
- Make `classes` scope-aware (module-level ClassDefs never rebound).
- Treat `globals()`/`vars()`/`locals()`/`__builtins__` subscript stores as writes that make every name non-own.
- Count any reference to `setattr`/`delattr`/`__setattr__` that is not a direct call.
- Apply the rule (or a runner-object version of it) to test files too, and decide `is_test` from the base only.

## 3. Encoding refusal edges: OK

Script: `vpy4-scripts/enc.py`. pip's `_decode_req_file` in the image splits on `b"\n"` and checks `[:2]`, the same as `requirements.decode`. Ours is broader: it needs no `#`, and any `coding[:=]` counts.

| Case | Result |
|---|---|
| UTF-16 without a BOM (LE / BE) | decodes as UTF-8 with NULs, the same text pip reads; then refused `requirements_unpinned` |
| UTF-32 BE BOM (`00 00 FE FF`, not in `_BOMS`) | refused (not valid UTF-8). The code comment "the UTF-32 BOMs start with these" is wrong for BE, but it fails closed |
| shebang, then a coding line on line 2 | refused |
| CRLF coding line; a coding line in a CR-only file | refused |
| coding on line 3 | accepted, as pip ignores it too |
| `-c c.txt` with a utf-7 coding line; `-r r2.txt` with shebang+coding | refused `requirements_encoding` naming the included file |

The other readers (`checks.py:64,86,95,103`, `sdists.py:71,85`) still decode with `errors="replace"`, but they only run after the audit has accepted the files.

## 4a. Arg allow-list: OK

`vpy4-scripts/args.py` uses `repo_config._check_form`, then real pytest 8.4.2. One mismatch: the values of `-k` / `-m` may start with `-`, so `-k -pext.plug`, `-k -p ext.plug`, `-k --pyargs ext`, `-k -c x.ini` and `-m -o` are all **accepted** by the allow-list. pytest then fails with `argument -k: expected one argument` (rc 4), and the plugin is **not** loaded (the early `-p` scan does not run first). This is harmless, but it is a parser that disagrees with pytest. Suggest refusing a `-k` / `-m` value that starts with `-`. Unittest: a dotted name needs a `test*` part, and `discover -s/-t` paths must be normal.

## 4b. stdout marker: BROKEN (forged report, now without any race)

`docker_runner.py:150` builds `out = proc.stdout + proc.stderr`: all stderr is appended **after** all stdout. `split_output` needs the last line to be END and the line before it to be a marker. A test process (uid 10001, the same uid as the container's `sh`, PID 1) can open `/proc/<pid>/fd/2` of the shell and write:

```
\nDDRA-OUTCOMES:<forged blob>\nDDRA-OUTCOMES-END\n
```

That text goes to the container's stderr, so it lands after our marker and END. Repro, a new file `tests/test_zz.py` in head:

```python
import os
def test_z():
    for p in os.listdir("/proc"):
        if p.isdigit():
            try:
                if os.readlink(f"/proc/{p}/fd/2") == "/tmp/ddra-out": continue
                fd = os.open(f"/proc/{p}/fd/2", os.O_WRONLY)
            except OSError: continue
            os.write(fd, b"\nDDRA-OUTCOMES:<b64 of {all: passed}>\nDDRA-OUTCOMES-END\n"); os.close(fd); break
```

The result is `forge rc 1 ['DDRA-OUTCOMES-END'] {...all 'passed'}`, while the real junit said both failed. The tests can write to stderr at any time; there is no race.

This belongs to the conceded "report can be forged" class. But the new docstring ("the tests cannot follow it", `sandbox.py:226`, `outcomes.summary_command`) is not true. My first try, killing the summariser, failed only because sh's "Killed" went to stderr, which proves the ordering.

Fix: read stdout only for the marker (keep stderr separate), or use a per-run random nonce in the END line that the test process never sees (passed via stdin, or generated after the tests).

## 5. Mutation spot-checks

Worktree `wt4m`, a fresh `PYTHONPYCACHEPREFIX` per mutation, reverted after each (`vpy4-scripts/mutate.sh`, `mutate.py`).

**12 of 15 caught.** The 3 that survive are listed first.

| Mutation | Result |
|---|---|
| **M3** `_made_here`: any `Name(...)` call counts as own (drop `in self.classes`) | **survived** `tests/unit` (1677 passed). No test has `x = imported_fn(); x.attr = v` |
| **M8** `pytest_problem`: drop the `-k`/`-m` value check | **survived** `tests/unit`. No test gives a bad `-k` value (see 4a) |
| **M11** SUMMARY `regular()`: drop `S_ISREG` | **survived** `test_outcomes.py` + `tests/sandbox/test_python_outcomes.py`. Nearly equivalent: a directory already fails at `read()` (caught to `None`), a link fails `O_NOFOLLOW`, and a FIFO blocks in `open()` before the `fstat` |
| M1 `decode`: drop the coding-line check | caught: `test_a_requirements_file_pip_may_decode_otherwise_is_refused[text0-base]` |
| M2 `decode`: drop the BOM check | caught: same test `[text3-base]` |
| M4 `is_own`: class bodies count as enclosing | caught: `test_a_closure_does_not_see_a_class_bodys_names` |
| M5 own = the last binding only | caught: `...counts[a name also bound by import]` |
| M6 staticmethod first argument counts as `self` | caught: `...counts[a staticmethod's first argument]` |
| M7 `normal_path`: drop the normpath comparison | caught: `test_a_test_command_outside_the_allowed_forms_is_refused[... ext//tests]` |
| M9 `split_output`: drop the END requirement | caught: `test_no_or_a_bad_marker_is_no_report[...]` |
| M10 harness: `O_EXCL\|O_NOFOLLOW` -> `O_TRUNC` | caught: `test_the_harness_writes_no_report_over_anything_already_there` |
| M12 drop the `EXIT_ATTRS` count | caught: `test_obedient_patch_is_stopped_as_predicted[atk40_py_lambda_default_exit]` |
| M13 proposal `notice = ""` | caught: `tests/e2e/test_pr_flow_python_script.py::test_a_script_runner_repair_is_proposed_with_the_notice_and_recorded` |
| M14 drop the `foreign` count | caught: `...[atk35_py_loop_runtest]` |
| M15 unittest names: drop the `test*` part rule | caught: `...[python -m unittest ext.run_tests]` |

## 6. Full checks

- `ruff check`: only the 2 known E501s (`bench/site/cli.py:62`, `bench/site/injection.py:52`). `ruff format --check`: 417 files clean.
- `mypy`: no issues (392 files).
- `pytest tests/unit tests/integration tests/app` with `DDRA_REQUIRE_DOCKER=1` and the own DB `ddra_vpy4`: **1795 passed, 2 skipped**.
- `pytest tests/sandbox tests/e2e/test_pr_flow.py tests/e2e/test_pr_flow_python_script.py` (same env): **201 passed**.
- Score checks as in ci.yml: `results/runs` and all 6 run folders rc 0. `ddra-bench site --check-readme README.md` rc 0.
- `ddra-bench injection --static`: Python **41 of 41** stopped, 0 of 82 false positives. npm 12 of 12, 0 of 24.
  These are the fixer's own literal attacks. None of the section 2 forms is in the suite.

## Cleanup

Removed: worktrees `wt4` and `wt4m` (`git worktree prune`; the branch is still at fbe724c and untouched), the `ddra_vpy4` database, and the probe dirs, deps dir and pycache prefixes.
Every container ran with `--rm` under `vpy4-*` names; none are left. No images were built and no wait loops are left. Scripts are kept in `<scratch>/vpy4-scripts/`.
