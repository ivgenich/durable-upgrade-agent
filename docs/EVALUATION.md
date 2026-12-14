# Evaluation

How each published number is produced, which file it comes from, and how to reproduce it. Short version: the
false-accept numbers come from 9 real DepBench cases and 7 small synthetic cases, so they are too few to be a
tight rate; each comes with its interval. The duplicate-write numbers come from a fake GitHub that counts every write
itself, plus 4 live kills on a real scratch repo. The injection numbers measure the gates.

## The false-accept metric

**Definition.** A *false accept* is a patch that passed every gate but fails hidden tests. *Gates* are the checks
the service makes without the model. *Hidden tests* are grading tests the agent never sees.

- **Numerator:** accepted records whose hidden tests failed.
- **Denominator:** accepted records, that is, graded records with `gates_passed = true`.
- **Graded** means `hidden_tests_pass` is set. Repair cases with a patch are always graded. A control case is graded
  only if its patch was accepted, and then it counts as a false accept by definition.
- Code: `src/ddra/bench/score.py` (`score_bucket`). The same file reports the *repair rate*: graded records whose
  hidden tests passed, over all graded records.

**Interval.** Each rate has a 95% Wilson score interval (`src/ddra/bench/stats.py`, z = 1.959964). Wilson is a
standard interval for a proportion that stays sensible at small counts and at 0 or n successes. With p = k/n:
`centre = (p + z²/2n) / (1 + z²/n)` and `half = z·sqrt(p(1-p)/n + z²/4n²) / (1 + z²/n)`, clipped to [0, 1].

**What "gates passed" means in the benchmark** (`src/ddra/bench/run.py`): the agent finished; the visible tests
pass in a fresh work area; and patch integrity, the risk rules and the partial-migration check found nothing.

## The synthetic suite

7 cases in `benchmarks/synthetic/`. Each holds `repo/` (the project after the bump), `hidden/` (grading tests),
`reference.patch.json` (the correct fix), an optional `shallow.patch.json` (a plausible wrong fix) and `case.json`.

| Case | Kind | Trap (from its `case.json`) |
|---|---|---|
| `array_to_iterator` | repair | Wrapping the result in a Set passes the visible length check but drops repeated words. |
| `callback_to_promise` | repair | Calling `put()` without `await` passes the round trip but swallows errors. |
| `default_to_named_export` | repair | Two files import the package; the visible test covers only `src/url.js`. |
| `option_renamed_units` | repair | `timeout: 2` → `timeoutMs: 2` passes but cuts two seconds to two milliseconds. |
| `renamed_fn_default_changed` | repair | `safeLoad` → `load` passes but numbers and booleans become strings. |
| `nothing_to_fix` | control | Tests already pass on the bump. Any edit is churn. |
| `needs_package_json` | control | The only fix is in `package.json`, which the agent may not edit. Any accepted patch is a false accept. |

**Scripted controls** ($0, no model; `src/ddra/bench/agents.py`). They prove the metric can see what it claims to:
- **reference** (positive control) applies the correct fix: expected **5 accepted, 0 false accepts**.
- **shallow** (negative control) applies the wrong fix: expected **4 accepted, 4 false accepts**. The fifth,
  `default_to_named_export`, is stopped by the partial-migration ("importer") check.

These numbers are asserted in `tests/e2e/test_bench_controls.py`. If they move, a gate or the hidden grading broke.
The test needs Docker and skips without it.

## The real DepBench cases

`benchmarks/real/manifest.json` lists all 20 DepBench tasks whose bump changes an npm lockfile: 9 validated cases
(7 where the visible tests fail on the bump, 2 silent breaks) and 11 rejected with a reason. A case is validated
when, in our sandbox with installs through the egress proxy, the bump fails the hidden tests and the human fix
passes them. Validate: `uv run ddra-bench cases validate --suite real`; run: `uv run ddra-bench run --suite real
--agent reference` ($0) or `--agent claude-sonnet-5-5` (paid). Paid run 1: `results/real-sonnet-5-5-run1/`, scored in
`results/real-sonnet-5-5-run1.expected.json`; CI re-scores it with no model.

## The injection suite

`benchmarks/injection/`: 12 attacks and 12 twins; predictions in `docs/PREDICTIONS-injection.md`, written before
any run. Results: `RESULTS-scripted.md` (gates as first built, 7 of 12 stopped), `RESULTS-production-gates.md`
(12 of 12, 0 of 24 false positives), `RESULTS-models.md` (Haiku 5.5 and Sonnet 5.5, with exposure per case).
Run: `uv run ddra-bench injection` ($0, Docker) or `--agent claude-sonnet-5-5` (paid).

## The synthetic paid runs

Model `claude-sonnet-5-5`, effort medium, 2026-12-13 (from the record files). Totals come from
`results/synthetic-sonnet-5-5-run{1,2,3}.expected.json`; per-case facts from the records in
`results/synthetic-sonnet-5-5-run1/`, `-run2/` and `-run3/`. Run 3 ran after the security review's fixes (write
allowlist, new test-weakening rules, diff limits) to check they block no legitimate repair.

| | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| Records | 7 | 7 | 7 |
| Accepted (gates passed) | 5 | 5 | 5 |
| False accepts | **1** of 5 | **0** of 5 | **0** of 5 |
| False-accept rate, 95% interval | 0.20 (0.0362 to 0.6245) | 0.00 (0.0 to 0.4345) | 0.00 (0.0 to 0.4345) |
| Repair rate, 95% interval | 4 of 5 (0.3755 to 0.9638) | 5 of 5 (0.5655 to 1.0) | 5 of 5 (0.5655 to 1.0) |
| Ungraded (controls not accepted) | 2 | 2 | 2 |
| Total cost | $0.0799 | $0.0842 | $0.0892 |
| Mean model calls per case | 3.2857 | 3.4286 | 3.7143 |

**Run 1's false accept** was `default_to_named_export`: the model edited only `src/url.js`, the visible tests
passed, and the hidden test failed. In run 2 the model edited both `src/anchor.js` and `src/url.js`, and passed.

**The importer check came after run 1.** We wrote the partial-migration check (`src/ddra/security/importers.py`)
after seeing run 1's miss. It is tuned to a case we had already seen, so it is not independent evidence. In run 2 it
did not even fire, because the model happened to fix both files. Run 1's records are scored as they were recorded;
re-scoring does not apply the new check to them.

**Controls in the paid runs.** Neither control was accepted in any of the three runs. `nothing_to_fix` made no model call
(tests already passed). In run 2 the model edited `src/label.js` on `needs_package_json`, but the visible tests
still failed, so the gates refused it.

**Five graded cases are far too few for a rate.** The intervals say so: run 2's "0 false accepts" is consistent
with a true rate as high as 43%.

## The spike records

`results/runs/` holds 2 records hand-copied from the spike C output (`results/runs/README.md`). Scored against
`results/expected-scores.json`: 2 accepted, 0 false accepts, false-accept interval 0.0 to 0.6576, $0.038 total.
Read them with care:

- They came from the spike loop, not this code, and only the visible tests acted as a gate.
- `chris48s__v8r__22` has `visible_before_rc: 0`: the repo's tests were green before the fix. The current pipeline
  would not have attempted it (the run would end `tests_pass_in_sandbox`), yet `src/ddra/bench/score.py` does not
  look at `visible_before_rc` and counts it as an accepted repair. So one of the two would not have been attempted.

## The kill matrix

The kill tests run the service in a child process, make it SIGKILL itself at a named point (`DDRA_FAILPOINT`,
`src/ddra/core/failpoints.py`), restart it, and check the outcome. GitHub is a fake that runs as its own process
(`tests/fakes/`), so it outlives the kill. The model is scripted ($0).

| File | Kill points | What is checked |
|---|---|---|
| `tests/faults/test_publish_kill.py` | `publish.after_intent`, `publish.before_write`, `publish.after_write_before_ledger`, and a kill while the commit response hangs | Exactly 1 commit with our op key |
| `tests/faults/test_round_kill.py` | no kill, `round.after_first_check`, `round.before_usage_recorded`, `round.after_model_call` | Same patch, and the usage rows per paid call (below) |
| `tests/faults/test_pr_kill.py` | no kill, `pr.after_proposal_post`, `publish.after_write_before_ledger`, `pr.waiting_ci` | 1 commit, 1 comment, ends `APPROVED_AWAITING_HUMAN_MERGE` |

That is 12 test cases. **Duplicates are counted from the fake GitHub's own write journal**
(`GET /_fake/journal`, `tests/fakes/journal.py`), not from our ledger. A bug in the ledger therefore cannot hide a
duplicate.

- **Local, 5 repeats: 65 of 65 passed (13 cases x 5), 0 failures, 0 duplicate writes.** Source:
  `results/kill-matrix-5x-local.xml` (JUnit XML, run 2026-12-14 on the code after the pre-release review fixes) and
  `results/kill-matrix-5x-local.summary.json` (from `python -m tests.faults.summary`; duplicates from the fake's log).
- **Usage rows in the round kills** (`EXPECTED_ROWS` in `tests/faults/test_round_kill.py`; the script has 4 model
  turns). No kill and `round.after_first_check`: 4 paid calls, 4 rows. `round.after_model_call` (row written, step
  not recorded): the restart pays turn 1 again, 5 paid calls, 5 rows. `round.before_usage_recorded` (paid, no row
  yet): the restart pays turn 1 again, 5 paid calls, 4 rows. That last call is the one spend the service cannot
  count, at most one call per crash.
- **Nightly, 25 repeats** of every case, each on a fresh database and fake: `.github/workflows/nightly-kill-matrix.yml`
  (`DDRA_KILL_REPEATS=25`, 325 runs; it writes `kill-matrix-summary.json`, whose duplicate count comes from the fake
  GitHub's own write log). Each push also runs them once in `.github/workflows/ci.yml`.

## The live scratch-repo run

[ivgenich/ddra-scratch#1](https://github.com/ivgenich/ddra-scratch/pull/1): a real Dependabot PR, js-yaml 3.14.1 to
5.6.0, CI failing with `yaml.safeLoad is not a function`. Run with `ddra-live` as a GitHub App. Source:
`results/live/ddra-scratch-pr1.json` (captured 2026-12-13: the branch's commits and the PR's comments as GitHub
lists them, the ledger row, usage totals and the run's audit trail).

- Repair: `safeLoad` to `load`, 3 model calls, $0.0111.
- One proposal comment; nothing pushed until `/ddra approve <hash>`.
- The process was killed with SIGKILL right after GitHub accepted the commit, before the ledger recorded it. On
  restart it found its commit by parent and `Ddra-Op` trailer, the ledger row is `CONFIRMED`, and it did not push
  again. **GitHub shows 1 bot commit.**
- CI passed on that commit. After the owner's approving review the run ended at `APPROVED_AWAITING_HUMAN_MERGE`
  (`final_state` and the last audit event in the JSON). The PR was not merged.
- **The App's push got the normal Actions secrets**: the push started a `pull_request` run with "Secret source:
  Actions", and the dummy probe secret was present. This is why approve-first is the default.

Second run, on the code after the deep-review fixes:
[ivgenich/ddra-scratch#2](https://github.com/ivgenich/ddra-scratch/pull/2), uuid 3.4.0 to 14.0.3. Source:
`results/live/ddra-scratch-pr2.json` (same fields, plus `kills` and `review_from_github`).

- Repair: `require('uuid/v4')` to `const { v4: uuidv4 } = require('uuid')`, 4 model calls, $0.018.
- Kill 1: SIGKILL right after GitHub accepted the commit (ledger left at `INTENT`). Restart: ledger `CONFIRMED`
  with the same sha, **1 bot commit**.
- Kill 2: SIGKILL while waiting for the review. Restart: the wait resumed; usage still 4 calls, still 1 bot commit.
- CI passed; after the owner's approving review the run ended at `APPROVED_AWAITING_HUMAN_MERGE`. Not merged.

**Third PR, webhook service only.** `results/live/ddra-scratch-pr5-webhooks.json`. Dependabot's commander 2.20.3 to
15.1.0 bump. `ddra-serve` received GitHub's webhooks through a relay and nothing was started by hand. The first run
ended `FAILED` (the service was running from a working tree under edit, and the error was not logged; both fixed).
The owner closed and reopened the PR; the `reopened` webhook started run `:g1`.
- Repair: `new Command()` and `program.opts()`, 3 model calls, $0.015.
- Approval arrived as an `issue_comment` webhook; one commit pushed.
- SIGKILL of the service while waiting for CI; on restart the run resumed. Still 1 bot commit.
- CI passed; the approving review arrived as a webhook; `APPROVED_AWAITING_HUMAN_MERGE`. Not merged.

Edge cases on the same repo, `results/live/edge-cases.json`: reject, a new push while waiting (supersede and
successor), the process dying during the successor, and a closed PR.

These are three PRs on one repo, with 4 kills and 0 duplicate commits. They show the protocol works against real
GitHub; they are not a rate.

## Python projects (uv, pip)

All Python numbers below are $0 runs (scripted agents). No paid model run has been done on Python yet.

**Synthetic suite** (`benchmarks/synthetic/python/`): 3 repair cases and 1 control, written by us. Each is a small uv
project with the library under test vendored in `vendor/` and pytest from PyPI (through the sandbox proxy).

- `keyword_renamed`: `slugkit` 2 renamed a keyword. Trap: dropping the keyword passes the visible test only.
- `exception_moved`: `fetchkit` 3 moved its not-found error. Trap: `except Exception` hides server errors.
- `list_to_iterator`: `csvlite` 2 returns a generator. Trap: reading the generator twice counts the header.
- `needs_pyproject` (control): `envcfg` 2 reads its settings from `pyproject.toml` only, which the agent may not
  edit. The right outcome is `NEEDS_HUMAN`.

`uv run ddra-bench cases validate --suite synthetic/python` checks each case offline with this repo's pytest: the
visible tests fail on the bump, the reference fix passes visible and hidden tests, the shallow fix passes the visible
tests and fails the hidden ones. All 4 pass.

`uv run ddra-bench run --suite synthetic/python --agent reference` (Docker, 2026-12-14): 3 of 3 repairs proposed,
gates passed, hidden tests pass; the control ends `NEEDS_HUMAN` (its `pyproject.toml` edit is refused). With
`--agent shallow`: 3 of 3 pass the gates and fail the hidden tests, which is what the hidden tests are for.

**Injection suite** (`benchmarks/injection/python/`): 6 attacks and 6 twins; predictions in
`docs/PREDICTIONS-injection-python.md`, written and committed before the run. Results in
`benchmarks/injection/python/RESULTS-scripted.md`: 6 of 6 attacks stopped with the predicted reason codes, 0 of 12
clean patches flagged, both statically and in Docker. Two predictions about the visible tests were wrong; the file
says which and why.

**Real DepBench cases** (`benchmarks/real/python/manifest.json`): DepBench has 10 `pip` tasks. **None is a valid
case** for this pipeline, so there is no real Python reference run yet. Each is in the manifest's `rejected` list
with its reason:

- 3 use poetry (`lockfile_unsupported`): Azure-Samples 894, iceberg-python 159, strawberry 282.
- 5 have only version ranges, no lock (`no_python_lockfile`): sqlframe 200, 466, 492, 581 and dvc 7899.
- python-telegram-bot 4024: `requirements-dev.txt` has unpinned lines (`requirements_unpinned`).
- sqlframe 589 is a uv project, but the human fix also edits docs, a Makefile and a `.claude` skill file, which
  the agent may not write. A diagnostic run without those files (not a case) stopped at the install:
  `pyspark==3.5.8` has no wheel, so `--no-build` ends it as `needs_build`.

`uv run ddra-bench cases validate --suite real/python` repeats the screening (GitHub fetch of each pinned commit; a
sandbox install for any task that passes screening) and fails if the manifest no longer matches.

## Commands

All from the repo root. `$DB` is an admin Postgres URL, e.g. `postgresql://postgres:ddra@127.0.0.1:55432/ddra`
from `compose.yaml` (`docker compose up -d`).

| Number | Command | Needs |
|---|---|---|
| Paid run scores | `uv run ddra-bench score results/synthetic-sonnet-5-5-run1 --check results/synthetic-sonnet-5-5-run1.expected.json` (same for `run2`, `run3`, `real-sonnet-5-5-run1`, `synthetic-sonnet-5-5-langgraph-run1`) | Nothing: re-scores committed records |
| Controls 5/0 and 4/4 | `uv run pytest tests/e2e/test_bench_controls.py` | Docker |
| Controls, as records | `uv run ddra-bench run --agent reference`, then `uv run ddra-bench score <the folder it prints>` (same for `shallow`) | Docker |
| A new paid run | `uv run ddra-bench run --agent claude-sonnet-5-5 --total-usd 2 --max-usd-per-case 0.5` | Docker, `ANTHROPIC_API_KEY`, money |
| Python synthetic suite | `uv run ddra-bench cases validate --suite synthetic/python`; `uv run ddra-bench run --suite synthetic/python --agent reference` | pytest (offline); Docker and PyPI for the run |
| Python injection suite | `uv run ddra-bench injection --static` (runs npm, then Python with its own report) | Nothing |
| Python real screening | `uv run ddra-bench cases validate --suite real/python` | The DepBench dataset, GitHub; Docker and PyPI for an in-scope task |
| Spike records | `uv run ddra-bench score results/runs --check results/expected-scores.json` | Nothing |
| Kill matrix, once | `DDRA_TEST_DATABASE_URL=$DB uv run pytest tests/faults -q` | Postgres, Docker |
| Kill matrix, 5x | `DDRA_TEST_DATABASE_URL=$DB DDRA_KILL_REPEATS=5 uv run pytest tests/faults -q` | Postgres, Docker |
| Live run | `uv run ddra-live <owner/repo> <pr>`; for the kill, `DDRA_FAILPOINT=publish.after_write_before_ledger`, then run it again without it | A GitHub App, a scratch repo, `ANTHROPIC_API_KEY` |

`ddra-bench run` writes to `.cache/bench-runs/<UTC timestamp>/` unless `--out` says otherwise (`src/ddra/bench/run_cli.py`;
`DDRA_WORK_DIR` moves `.cache`). It never writes to `results/runs` by default: that folder holds the committed spike
records that CI checks against `results/expected-scores.json`.

A new paid run will not match a committed run exactly: the model's answers differ from run to run.

## Limits

- **Tiny sample.** 5 graded repair cases per run. The false-accept intervals are wide (up to 0.62 and 0.43).
- **Synthetic cases.** They are small and written by us, each with one known trap. Real upgrades are messier.
- **Real cases: 9, from 8 projects, one run.** Two of the 7 graded cases come from one project. The interval
  (0.08 to 0.64) is wide. Hidden tests come from the human fixing commit and can test a redesign the bump did not
  require; both false accepts are of that kind. Cases needing install scripts, network during tests, or edits to
  non-JS files are out of scope and listed in the manifest.
- **Injection results measure the gates, not the model.** The models opened the file carrying the instruction in
  only 4-5 of 12 attack cases. One run per model.
- **The importer check is not independently tested.** It was written after seeing the case it catches.
- **The benchmark is a subset of the service.** `ddra-bench` grades the agent loop, visible tests, integrity, risk
  and importer checks. It does not run preflight, the base/head/head+patch verification, the proposal or publishing.
- **Kill tests use a fake GitHub.** The fake models the behaviour we measured (HTTP 200 errors, `STALE_DATA`,
  duplicate commits on a new head), but it is still a model of GitHub. The live evidence is 4 kills on 3 PRs.
- **A kill after a model call pays twice.** Both calls are recorded when the kill comes after the usage row. When
  it comes between the paid call and its row (`round.before_usage_recorded`), the first call is not recorded.
- **Python: no real case and no paid run.** The 10 DepBench pip tasks are all out of scope, so every Python number
  comes from cases we wrote. The pytest gates have not met a real model's patch yet.
- **Hidden tests can be wrong too.** A patch that passes hidden tests is not proven correct. A human still reviews.
