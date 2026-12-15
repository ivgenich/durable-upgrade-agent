# Evaluation

How each published number is produced, which file it comes from, and how to reproduce it. Short version: the
false-accept numbers come from 9 real DepBench cases (the paid run; 30 real cases are validated now: 19 from DepBench,
9 npm and 10 yarn v1, and 11 npm cases mined from GitHub) and 7 small synthetic cases, so they are too few to be a
tight rate; each comes with its interval. The duplicate-write
numbers come from a fake GitHub that counts every write itself, plus 4 live kills on a real scratch repo. The
injection numbers measure the gates.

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

DepBench has 67 npm_and_yarn tasks. 20 bump a `package-lock.json`, 29 a yarn v1 `yarn.lock`, 2 a Yarn Berry
`yarn.lock` and 6 a pnpm lockfile. The other 10 change no lockfile. The suite takes npm and yarn v1. pnpm and Berry
are not supported.

`benchmarks/real/manifest.json` lists 51 tasks: the 20 npm ones, the 29 yarn v1 ones and the 2 Berry ones.

| | npm | yarn v1 | Total |
|---|---|---|---|
| Validated cases | 9 | 10 | **19** |
| ... visible tests fail on the bump (trigger) | 7 | 7 | 14 |
| ... visible tests stay green (silent break) | 2 | 3 | 5 |
| Rejected, with a reason | 11 | 19 | 30 |

The 2 Berry tasks are rejected too, so the manifest has 32 rejections. Each case records its package manager.

A case is validated when, in our sandbox with installs through the egress proxy, the bump fails the hidden tests
and the human fix passes them. The install is the service's own: `npm ci`, or yarn v1 when the case has a
`yarn.lock` (`src/ddra/sandbox/installers.py`). Each case runs in the node image from its DepBench Dockerfile,
pinned by digest. Those images ship yarn 1.22.15 to 1.22.22.

Why the 19 yarn v1 tasks are out:

- 10: the human fix edits files the agent may not write (docs, `.changeset`, tool config, test setup, snapshots,
  vendored `node_modules`, `.vue`).
- 5: `yarn.lock` takes a dependency from GitHub (a git URL or a GitHub tarball). The install proxy refuses it.
- 2: the tests need the network or an install script (an `npm install` inside the test command; the `flow` binary
  that an install script downloads).
- 1: the bump patch does not apply at the pinned commit (a DepBench defect).
- 1: the bump's `yarn.lock` lacks a range a locked package needs, so yarn fetches a version yarn.lock does not
  pin; the post-install check refuses it (decap-cms 6305, validated before that check existed).

The manifest gives the exact reason for each.

Two fixes came out of this work. Five DepBench yarn bump patches end without a final newline, which `git apply`
calls corrupt; the builder adds that newline to a temporary copy. And a workspace install can keep a second version
of a package in the workspace's own `node_modules`; checks now get every `node_modules` folder, not only the root
one (decap-cms 5178 needed it).

Validate: `uv run ddra-bench cases validate --suite real`; run: `uv run ddra-bench run --suite real
--agent reference` ($0) or `--agent claude-sonnet-5-5` (paid). Paid run 1 (`results/real-sonnet-5-5-run1/`, scored in
`results/real-sonnet-5-5-run1.expected.json`) used the 9 npm cases, before yarn support. The $0 reference run on all
19 cases is `results/real-reference-run2/`, scored in `results/real-reference-run2.expected.json`: 14 cases fail the
visible tests on the bump, all 14 human fixes pass the hidden tests, and 2 pass every gate (0 false accepts). CI
re-scores both runs with no model.

## The mined real cases

DepBench's npm and yarn v1 tasks are used up, so more real cases come from public GitHub history
(`ddra-bench cases mine`, `src/ddra/bench/real/mined/`). A mined case is a merged Dependabot or Renovate PR where
the bot's bump made the repo's own tests fail and a human then pushed a fix to the same PR branch.

- **Head** is the bot's bump commit (the repo at the bump's parent plus the bot's own diff, which may change only
  `package.json` files and the one npm or yarn v1 lockfile). If someone clicked "Update branch" before fixing, head
  is that last merge of the base branch, and the parent is its base-branch side; the builder checks that this diff
  still touches only `package.json` files and the lockfile.
- **Human fix** is the diff from head to the PR's final commit. Files under a test folder or named like a test become
  the hidden tests, at the fix commit. Every other file is the reference fix and must be one the agent may write.
  A fix that touches a manifest, a lockfile, CI, tool config, generated output (`dist/`, `build/`) or deletes a file
  is out of scope, as for DepBench.
- **Test command** is the repo's own `npm test`. **Image**: the node major from `.nvmrc` or `.node-version`, else
  the CI workflow's `node-version`, else the lowest major `engines.node` allows, mapped to the pinned node images
  (one new pin: `node:22-bullseye`, for mined cases only).
- Cases are referenced by repo, PR and three commit SHAs in `benchmarks/real/manifest.json` (`source: "mined"`),
  fetched at build time into `.cache/`. No repository code is vendored.

**How the miner finds them** (read-only `gh api`, every response cached under `.cache/mined/http/`, candidates in
`.cache/mined/candidates.jsonl`; deterministic over the cache and resumable). For each of 207 packages whose majors
are known to change their API, and each bot, it searches merged bot PRs (commit search for squash commits a human
co-authored, then GraphQL pull-request search when commit search was rate-limited), then screens each PR:
licence MIT, Apache-2.0, BSD or ISC; JavaScript or TypeScript; 2 to 10 commits, the bot's first and then only
humans'; the bump's checks failed (or none were recorded) and the final commit's passed (or none were recorded);
one npm or yarn lockfile in the bump; a `test` script with no browser, database, Docker or native-addon tooling;
at most 2 cases per repo. The sandbox validation then decides: every case must fail on the bump and pass with the
human fix, twice each (`ddra-bench cases validate --suite real --repeat 2`), and every valid case's diff was read
by hand to check that the failure comes from the bump.

**Selection bias, said plainly.** These are cases where a human fixed the break in source, in the same PR. Bumps
that needed manifest edits (a peer dependency, an `overrides` entry, a config change) are excluded, as are fixes
in generated output, pnpm projects, copyleft or unlicensed repos and suites that need a browser or the network.
The package list favours libraries with breaking majors. Small repos dominate. Hidden tests are whatever tests the
human changed in the fix, so some cases have none and are graded by the visible tests alone.

**Counts** (2026-12-14/15). The miner saw 8,116 bot PRs; 402 passed the commit-shape, licence and language screen
and got the per-PR checks; 25 were picked. All 25 were validated in the sandbox: **11 are cases, 14 are rejected**
(each with its reason in the manifest's `rejected` list, `source: "mined"`).

| Rejected mined pick | Count |
|---|---|
| Tests pass on the bump in the sandbox (the fix only changed tests, or nothing fails) | 4 |
| The human fix still fails in the sandbox: tests need the network (1), a native addon's install script (1), a lint or prettier step that fails anyway (2), jest not installed (1), the suite runs past the 300 s limit (1) | 6 |
| `npm ci` fails at the bump (peer conflict; lockfile out of sync) | 2 |
| The human fix is a generated file over the write allowlist's size limit | 2 |

Most PRs never reach that stage: 3,281 had no licence or a non-allowed one (none, GPL, AGPL, ...), 2,451 had one
commit, 87 bumped a pnpm lockfile, 81 fixes edited a lockfile or manifest, 52 fixes edited generated output
(`dist/`), 31 fixes changed tests only.

**All 11 mined cases are npm, trigger cases, MIT or Apache-2.0**, in 10 repositories (`mrcgrtz` has two repos).
Every one failed on the bump and passed with the human fix in two runs on the same install (`--repeat 2`: visible,
head and fixed checks twice each, the same verdict both times), and each diff was read by hand: the failure is the
bumped package's change, not a date, time or network effect.

| Case | Package | Versions | Image | Licence |
|---|---|---|---|---|
| [crowdin/crowdin-api-client-js#700](https://github.com/crowdin/crowdin-api-client-js/pull/700) | axios | 1.18.1 → 1.19.0 | node 20 | MIT |
| [n8Guy/patina#71](https://github.com/n8Guy/patina/pull/71) | commander | 12.1.0 → 15.0.0 | node 24 | MIT |
| [eengelking/podium#11](https://github.com/eengelking/podium/pull/11) | dotenv | 16.6.1 → 18.0.7 | node 24 | MIT |
| [mcollina/borp#55](https://github.com/mcollina/borp/pull/55) | execa | 8.0.1 → 9.3.0 | node 22 | MIT |
| [tldr-pages/tldr-translation-pairs-gen#161](https://github.com/tldr-pages/tldr-translation-pairs-gen/pull/161) | marked | 17.0.5 → 18.0.4 | node 24 | MIT |
| [paulchiu/poe-editor#601](https://github.com/paulchiu/poe-editor/pull/601) | markdown-it | 14.3.0 → 15.0.1 | node 24 | MIT |
| [mrcgrtz/geld-cli#104](https://github.com/mrcgrtz/geld-cli/pull/104) | meow | 11.0.0 → 12.0.1 | node 16 | MIT |
| [mrcgrtz/create-security-txt#105](https://github.com/mrcgrtz/create-security-txt/pull/105) | meow | 11.0.0 → 12.0.1 | node 16 | MIT |
| [ruslanlap/pagespeed-insights-mcp#177](https://github.com/ruslanlap/pagespeed-insights-mcp/pull/177) | p-retry | 6.2.1 → 9.0.0 | node 24 | Apache-2.0 |
| [nonagenticai/rust-test-executor#25](https://github.com/nonagenticai/rust-test-executor/pull/25) | tar | 7.5.23 → 8.0.2 | node 24 | Apache-2.0 |
| [Kit/kit-cli#50](https://github.com/Kit/kit-cli/pull/50) | commander | 14.0.3 → 15.1.0 | node 24 | MIT |

**Why only 11.** Commit search found 23 picks in its first 2,775 PRs, then GitHub's secondary rate limits
throttled it to a standstill (the miner waits as GitHub's `Retry-After` and rate-limit headers say). The GraphQL
pull-request search used after that mostly finds one-commit PRs: 2 picks in 5,341. Mining stopped there rather
than relax a rule.

**All real cases now**

| | npm | yarn v1 | Total |
|---|---|---|---|
| DepBench | 9 | 10 | 19 |
| Mined | 11 | 0 | 11 |
| **Total** | **20** | **10** | **30** |
| ... trigger (visible tests fail on the bump) | 18 | 7 | 25 |
| ... silent break | 2 | 3 | 5 |

**Run 3** (`results/real-reference-run3/`, scored in `results/real-reference-run3.expected.json`; CI re-scores it):
the $0 human-fix run on all 30. 25 cases fail the visible tests on the bump; all 25 human fixes pass the hidden
tests (repair rate 25/25), and 0 false accepts. 7 human fixes pass every gate: the same 2 DepBench npm fixes as run 2
and 5 of the 11 mined ones. The other 6 mined fixes pass every test but are stopped by a gate, which is the gates'
measured false-positive rate on real human fixes: 5 by the partial-migration check (other files import the bumped
package and the fix left them alone: commander twice, markdown-it, axios, execa), 2 by the scope check (crowdin, create-security-txt),
and 1 (borp) also by the empty-catch check: the human fix adds a no-op `.catch(() => {})`, exactly what that check
looks for. The records hold no third-party content (`third_party`, as described below);
for a mined case the commit named is the human fix commit, and there is no `fix_patch_sha256` because the fix is
not a patch file (`results/real-reference-run3/NOTICE.md` lists every project, commit and licence).

### Third-party content

The committed records hold no upstream files. For each file a patch wrote, a real-suite record keeps the path,
sha256 and size, plus the project, the commit and the licence (`third_party`). The human fix is named by the
sha256 of DepBench's `solution/code.patch`. A model's patch is our own output, so a paid run keeps it as a unified
diff (`patch_diff`), with 3 lines of upstream context around each change. Scores read none of this, so they did not
change when the records were rewritten (`src/ddra/bench/fingerprint.py`). A unit test in CI fails if a committed
record embeds a file body (`tests/unit/test_results_no_third_party.py`). Earlier commits in this repository's git
history still hold the full files of run 1.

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
| `tests/faults/test_pr_kill.py` | no kill, `pr.after_proposal_post`, `publish.after_write_before_ledger`, `pr.waiting_ci`, `pr.after_outcome_edit` | 1 commit, 1 comment, 1 outcome edit, ends `APPROVED_AWAITING_HUMAN_MERGE` |

That is 13 test cases. **Duplicates are counted from the fake GitHub's own write journal**
(`GET /_fake/journal`, `tests/fakes/journal.py`), not from our ledger. A bug in the ledger therefore cannot hide a
duplicate.

- **Local, 5 repeats: 65 of 65 passed (13 cases x 5), 0 failures, 0 duplicate writes.** Source:
  `results/kill-matrix-5x-local.xml` (JUnit XML, run 2026-12-14 on `ddra-6` with the merge-conflict, run marker and
  next-step fixes) and
  `results/kill-matrix-5x-local.summary.json` (from `python -m tests.faults.summary`; duplicates from the fake's log).
- **Usage rows in the round kills** (`EXPECTED_ROWS` in `tests/faults/test_round_kill.py`; the script has 4 model
  turns). No kill and `round.after_first_check`: 4 paid calls, 4 rows. `round.after_model_call` (row written, step
  not recorded): the restart pays turn 1 again, 5 paid calls, 5 rows. `round.before_usage_recorded` (paid, no row
  yet): the restart pays turn 1 again, 5 paid calls, 4 rows. That last call is the one spend the service cannot
  count, at most one call per crash.
- **Nightly, 25 repeats** of every case, each on a fresh database and fake: `.github/workflows/nightly-kill-matrix.yml`
  (`DDRA_KILL_REPEATS=25`, 325 runs; it writes `kill-matrix-summary.json`, whose duplicate count comes from the fake
  GitHub's own write log, with the recovery times below). Each push also runs them once in `.github/workflows/ci.yml`.

### Recovery time

Measured in the same 5-repeat run (`recovery` in `results/kill-matrix-5x-local.summary.json`; code in
`tests/faults/recovery.py` and `tests/faults/timing.py`). **These are times against the fake GitHub on one laptop
(Postgres in Docker, the sandbox in Docker). Real GitHub adds network time to every call; we have no live timing.**

- The clock starts when the test spawns the restarted process (host wall and monotonic clock, taken just before).
- **Recovery latency** stops when the first step of the interrupted workflow that DBOS recorded after the restart
  completed (`DBOSClient.list_workflow_steps`, `completed_at_epoch_ms`). Steps replayed from their record keep their
  old time, so this is the first real work of the new process. It does not apply to the publisher kills: the
  publisher runs alone there, with no workflow.
- **End-to-end recovery** stops when the interrupted action is settled, as defined per kill point below
  (`SETTLED` in `tests/faults/recovery.py`). Ledger and audit times come from Postgres's clock and are moved onto the
  host clock by an offset read with `clock_timestamp()`; a value below 0 or past the restarted process's lifetime
  (+1 s) would be recorded as unmeasured, never as a time. None was (0 unmeasured).
- Median, and P95 by nearest rank (the value at rank ceil(0.95 n)). With n = 5, P95 is the slowest of the five.
- Taken from durable records only, never from log text. The "no kill" cases have no restart and are not timed.

| Kill point | Settled means | Recovery latency, median / P95 (s) | End-to-end, median / P95 (s) | n |
|---|---|---|---|---|
| `publisher:publish.after_intent` | commit ledger row `CONFIRMED` | – | 0.17 / 0.19 | 5 |
| `publisher:publish.before_write` | commit ledger row `CONFIRMED` | – | 0.17 / 0.18 | 5 |
| `publisher:publish.after_write_before_ledger` | commit ledger row `CONFIRMED` (the write found by its op key) | – | 0.17 / 0.17 | 5 |
| `publisher:publish.response_hang` | commit ledger row `CONFIRMED` (the write found by its op key) | – | 0.17 / 0.19 | 5 |
| `round:round.after_first_check` | the round's next state: turn 1's model step recorded by DBOS | 2.27 / 2.27 | 2.29 / 2.29 | 5 |
| `round:round.before_usage_recorded` | the round's next state: turn 1's model step recorded by DBOS | 2.24 / 2.36 | 2.24 / 2.36 | 5 |
| `round:round.after_model_call` | the round's next state: turn 1's model step recorded by DBOS | 2.28 / 2.74 | 2.28 / 2.74 | 5 |
| `pr:pr.after_proposal_post` | proposal post reconciled (found by its marker), `post_proposal_step` recorded by DBOS | 2.90 / 3.15 | 2.90 / 3.15 | 5 |
| `pr:publish.after_write_before_ledger` | commit ledger row `CONFIRMED` | 2.95 / 5.62 | 2.95 / 5.60 | 5 |
| `pr:pr.waiting_ci` | the run's next state: transition to `AWAITING_REVIEW` in `audit_events` | 2.92 / 3.55 | 2.96 / 3.58 | 5 |
| `pr:pr.after_outcome_edit` | outcome-edit ledger row (`<run_id>:outcome`) `CONFIRMED` | 2.91 / 3.35 | 2.91 / 3.34 | 5 |
| **All** | | 2.77 / 3.91 (n = 35) | 2.28 / 3.58 (n = 55) | |

Every number here is in the summary: per kill point (`recovery.kill_points`), pooled per kind (`recovery.groups`:
publisher, round, pr), overall, and the gap between the two measures (`recovery.settle_after_first_step_s`). The
raw rows, one per kill test, are `results/kill-matrix-5x-local.times.jsonl`.

What the numbers say: almost all of the 2 to 3 s is the restarted process starting up. The publisher restarts, which
do not start DBOS, settle in under 0.2 s; DBOS start-up was not timed on its own, so we do not split it further. Once
the process runs, the interrupted action settles within 0.040 s of its first new step, because each kill
point resumes at the step it interrupted. For the two whole-PR kill points that settle on a ledger row,
`pr:publish.after_write_before_ledger` and `pr:pr.after_outcome_edit`, the row is confirmed inside that first step,
before DBOS records the step as done, so end-to-end is a few ms below latency (by up to 0.013 s, the summary's `min`). The
whole-PR kills are slower than the round kills by about 0.6 s, and one `pr:publish.after_write_before_ledger` restart
took 5.6 s (it sets that point's P95); neither is traced. A candidate is the up-to-5 s wait for the killed process's
executor slot (`TAKEOVER_GRACE_S` in `src/ddra/workflows/dbos_setup.py`), not confirmed. The nightly job reports the
same numbers over 25 repeats on a shared runner.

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
- **Mined cases are a biased sample.** They are bumps a human fixed in source within the PR, in small npm
  projects, for a hand-picked list of packages (see "The mined real cases").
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
