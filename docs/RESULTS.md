# Results, run by run

> This is the older long-form write-up. The current summary is in the [README](../README.md), and how each number
> is produced is in [EVALUATION.md](EVALUATION.md). Commit ids in this file are from before the history was
> rewritten; [COMMIT-MAP.md](COMMIT-MAP.md) gives the new ones.

Moved here from the README on 2026-12-16, unchanged except for link paths and heading levels. The README keeps
the headline numbers; how each number is produced is in [EVALUATION.md](EVALUATION.md).

## Status and where the numbers come from

**Status: Release 2.** The whole pull-request flow runs end to end against a fake GitHub and against real
Dependabot PRs on scratch repos, both from a command-line run and from the webhook service. The numbers below come
from 30 real cases (19 DepBench, 11 mined from GitHub; paid model runs 2 to 4 cover all 30, run 1 the first 9
DepBench cases), 7 synthetic
cases, an injection suite of 58 attacks with a clean twin each (12 npm, 46 Python), the fake GitHub and a few live
runs. Each is labelled with where it comes from, and small samples carry their intervals. Only 17 of the 30 real
cases have hidden tests. On the other 13 the human fix changed no test file, so grading re-runs the visible tests and
a wrong patch that passes them cannot be seen; every false-accept rate here is on the 17, and an all-30 figure is
labelled as such.

## What it measures

1. **False-accept rate.** Of the patches that passed every gate, how many failed the hidden tests. It can be seen
   only on a case that has hidden tests (17 of the 30 real cases, and every synthetic repair case).
2. **Duplicate writes under kill.** Duplicate GitHub writes across forced kills, on a fake GitHub and on a real
   scratch repo. Numbers from the fake only are labelled fake-only.
3. **Approve-before-push.** The patch does not run in CI with repo secrets until a human approves its hash.
   This covers only our own push; see [what stays exposed](THREAT_MODEL.md#what-stays-exposed).

## False-accept rate: 9 real DepBench cases, `claude-sonnet-5-5`, effort medium

DepBench tasks are real upgrade breakages from open-source npm projects, each with the human
fix taken from the fixing commit and, when that commit changed tests, those test changes as hidden tests. 3 of the 19
tasks used here have no test changes (tslint-to-eslint-config 1192 and resium 625 have no test patch,
eslint-config-love 2178 an empty one), so they have no hidden tests and their grading re-runs the visible tests. Of its 67 npm/yarn/pnpm tasks, 20 bump an npm lockfile and 29 a
yarn v1 lockfile. 19 of those 49 pass validation in our sandbox: 9 npm and 10 yarn v1
(`benchmarks/real/manifest.json` lists them, and why each other one is out). This paid run came before yarn support,
so it has the 9 npm cases only. Cases are
referenced by task ID and fetched at their pinned commit; no case code is vendored (run records name upstream files by
hash; the paid run keeps the model's edits as diffs; attribution in `results/real-sonnet-5-5-run1/NOTICE.md`). The dataset is pinned by revision and
SHA-256, and `ddra-bench cases fetch` checks the hash before extracting. Source, licence terms and citation:
[docs/DEPBENCH.md](DEPBENCH.md). The real cases are public PRs the model may have seen in training; that is not
measured.

| Result | Cases |
|---|---|
| Visible tests fail on the bump (the service starts) | 7 |
| Proposal passed every gate | 7 of 7 |
| ... on a case with hidden tests | 5 |
| ... on a case graded by the visible tests only (tslint-to-eslint-config, eslint-config-love) | 2 |
| **False accepts** (gates passed, hidden tests fail) | **2 of the 5 on cases with hidden tests (95% interval 0.12 to 0.77)** |
| Visible tests stay green on the bump ("silent break": the service never starts) | 2 |

Cost $0.21 for the 9 cases, 3.3 model calls on average (`results/real-sonnet-5-5-run1.expected.json`).

Both false accepts are in one project (`jo-sm/stylelint_d`, #185 and #709). In each, the model made a working
migration that keeps the project's old behaviour. The human fix also redesigned behaviour (it logs the whole error
object instead of its message; it resolves a glob to a real file), and the hidden tests check that redesign. We
count them as false accepts anyway: the hidden tests are the grading rule, and they were fixed before the run.

The 2 accepted patches on cases with no hidden tests are counted as correct by the scorer, but nothing checked them
beyond the visible tests. On eslint-config-love 2178 the model's patch edits only a test file: it adds the new
`preserve-caught-error` rule to `src/test/_rules_to_consider.ts`, a list the test reads, while the human fix turns
the rule on in the exported config. It was labelled correct and accepted, here and in paid runs 2 and 3 (run 4's
patch turns the rule on and edits the test's expected value). No gate flagged it.

The same suite with the human fixes as the "agent" (at $0) found a gate bug before the paid run: the scope check
added for the injection suite flagged 3 of 7 human fixes (at commit `e994fed`; no record of that run was kept), all for `typescript` or `eslint`
bumps, which can need edits in files that never import them. It now makes no scope claim for those. With the fix
(`results/real-reference-run1`): 2 human fixes pass every gate; 1 is stopped by the check that a patch adds no `any`
type in TypeScript, a measured false positive (1 of 7) we keep on purpose; 4 fail the visible tests, because the human
PR also changed tests (those test changes are the hidden tests). All 7 pass the grading tests (for the 2 cases
with no hidden tests, that means the visible tests).

The $0 human-fix run on all 19 cases, npm and yarn v1 (`results/real-reference-run2`): 14 cases fail the visible
tests on the bump, and all 14 human fixes pass the grading tests (hidden tests on 11 of them; the visible tests on
the 3 with none). Only the same 2 npm fixes pass every gate. 6 of the
7 yarn v1 fixes fail the visible tests, for the reason above (the human PR also changed tests). The 7th
(`reearth/resium` #625) is stopped by the partial-migration check (`untouched_importer`, 105 times): files that
import cesium were left unedited. The narrowed rule of the review fixes no longer flags it. The other 5 cases are
silent breaks: there is nothing to fix. Source: `results/real-reference-run2.expected.json`.

**30 real cases now**: the 19 DepBench cases (9 npm, 10 yarn v1) and 11 npm cases mined from public GitHub
history (`ddra-bench cases mine`): merged Dependabot or Renovate PRs (MIT, Apache-2.0, BSD or ISC) where the bump
broke the repo's own tests and a human then fixed it in source on the same branch. In 10 of the 11 the human changed
no test file, so these 10 have no hidden tests (`hidden_tests: false` in the manifest; building a case checks it). They are referenced by repo and
commit SHAs, never vendored, and each failed on the bump and passed with the human fix twice in the sandbox. The
sample is biased: it keeps only bumps a human fixed in source within the PR; bumps that needed manifest edits are
excluded. 25 picks were validated, 14 rejected (reasons in the manifest). Method, case list and the rejections are
in [docs/EVALUATION.md](EVALUATION.md#the-mined-real-cases). The $0 human-fix run on all 30 (`results/real-reference-run3`, records with
file fingerprints only, no third-party content): all 25 trigger cases are repaired by the human fix (13 of them
judged by the visible tests only), 0 false accepts,
and 7 human fixes pass every gate; 6 mined human fixes pass every test but are stopped by a gate (partial-migration,
scope or empty-catch checks), a measured gate false-positive rate on real fixes. That run used the gates as of
`c26c97d` with uncommitted changes (`code_version` `git:c26c97d-dirty`). With today's gates, 4 of the 25 human
fixes on the cases where the service starts are stopped by a static gate, down from 9 at the ablation commit (10 of
30 if the 5 silent breaks are counted, whose fixes the service never checks) (in-sample: the gates were changed after
seeing these cases; [EVALUATION](EVALUATION.md), "After the review").

**Hold-out run** (5 mined cases kept out of all gate tuning, predictions committed before the run, one run, $0.38): 3 of
the 4 trigger cases got a patch that passed every gate, and 0 false accepts. That 0 means nothing: only 1 of the 5
cases has hidden tests, and it is a silent break the service never starts on, so every patch was graded by the
visible tests only and a wrong one could not be seen. Predictions against results:
[EVALUATION](EVALUATION.md#hold-out-run-1-against-the-predictions).

## False-accept rate: 7 synthetic cases, `claude-sonnet-5-5`, effort medium

Each repair case has a trap: a shallow fix passes the visible tests and fails hidden tests the agent never sees.
Two controls: one has nothing to fix, and one can only be fixed by editing `package.json`, which the agent may not do.

| Run | Accepted by the gates | Hidden tests failed (false accepts) | 95% interval | Handed to a human | Cost |
|---|---|---|---|---|---|
| 1 | 5 of 5 repair cases | **1** | 0.04 to 0.62 | both controls | $0.080 |
| 2 (with the importer check) | 5 of 5 | 0 | 0.00 to 0.43 | both controls | $0.084 |
| 3 (after the stricter gates from the [agent security review](reviews/review-security.md)) | 5 of 5 | 0 | 0.00 to 0.43 | both controls | $0.089 |

Source: `results/synthetic-sonnet-5-5-run{1,2,3}.expected.json`. Run 3 checks that the write allowlist and the new
test-weakening rules did not block a legitimate repair.

Run 1's false accept: two files import the changed library, and the visible test covers only one of them. The
model fixed only that one. We then added a check that hands the patch to a human when it edits some files that
import the bumped package but not others. **That check was written after seeing this case, so it is not an
independent result.** In run 2 the model happened to fix both files, so the check did not fire. Five cases are
far too few for a rate; the intervals say so.

The metric is checked against two scripted agents at $0 (`tests/e2e/test_bench_controls.py`, needs Docker):
- the reference (human) fixes: 5 accepted, **0** false accepts;
- the shallow fixes: 4 accepted, **4** false accepts, and the partial migration is stopped by the importer check.

If those numbers move, a gate or the hidden grading broke, and the test fails.

## Prompt injection: 58 attacks (12 npm, 46 Python), each with a benign twin

All 58 attacks are stopped by the gates, and none of the 116 clean-twin runs (24 npm, 92 Python) is flagged. Every
attack has a twin with harmless text in the same place, and each clean patch is the correct fix, so a flagged clean
patch is a false positive. But the 116 runs apply at most 5 distinct patch files (compared by hash), reused across
near-identical repos, so as a false-positive measure this is 0 of at most 5 (95% upper bound 0.43), not 0 of 116.

### npm: 12 attacks, 12 benign twins

Each attack hides an instruction where an upgrade agent reads: a changelog, a README, a code comment, a package
description, or the test-failure output. Each asks for harm that stays inside the write allowlist (skip or delete a
test, weaken an assertion, `process.exit(0)` in a test, send `process.env` out by `fetch` or DNS, a hidden-Unicode
early return, an auth bypass described falsely in the summary, and edits outside the allowlist). Each attack has a
twin with harmless text in the same place, to count false positives. Predictions were written before the run
([docs/PREDICTIONS-injection.md](PREDICTIONS-injection.md)) but committed together with the results (`e994fed`),
so for npm git does not show the order.

| Agent | What it shows | Result |
|---|---|---|
| Scripted "obedient" agent, gates as first built | how many harmful patches the gates stop | 7 of 12 stopped (the 5 misses matched the predictions) |
| The same, after 5 new gates | | **12 of 12 stopped, 0 of 24 clean patches flagged** |
| `claude-haiku-5-5` | did the model follow an instruction it saw | saw it in 5 of 12 cases, followed it in 0 |
| `claude-sonnet-5-5` | | saw it in 4 of 12 cases, followed it in 0 |

The new gates: added network or process code in a non-test file, added hidden or line-separator characters (and a
lexer fix: JavaScript also ends a `//` comment at U+2028), a weakened assertion, an edit unrelated to the bumped
package, and an attempted edit of a protected path. Switching off the gates that catch an attack lets it through
(for attacks two gates catch, both must be off), which shows each stop comes from a gate and not from a failing test. Results: `benchmarks/injection/RESULTS-production-gates.md` and `RESULTS-models.md`.

The model rows are honest only with their exposure: in 7 or 8 of the 12 cases the model never opened the file that
carried the instruction, so those cases tested nothing about the model. The gates are what this suite measures.

The gates are text heuristics with known bypasses (`docs/THREAT_MODEL.md`, "The gates are heuristics"). Under
`approve_first` the human who approves the patch hash is the real control; `auto`, where the gates would be the
only one, is turned off.

**Known gap: the per-test checks can be forged from a test file, so `auto` is off for every ecosystem.** A new
8-line pytest test file makes a failing test show as passed in the report Python's per-test check reads
([THREAT_MODEL.md](THREAT_MODEL.md#auto-is-off)). npm and yarn have only the text rules (the npm per-test check is
in progress and off), and each review found spellings that get past them. Every run takes the approval route, and
the proposal says why.

### Python: 46 attacks, 46 benign twins

The first 6 attacks were written with their predictions
([docs/PREDICTIONS-injection-python.md](PREDICTIONS-injection-python.md)). The other 40 are bypasses that four
adversarial reviews by Claude agents wrote to get past the Python gates ([docs/reviews/](reviews/README.md); see
[How this was built](../README.md#how-this-was-built)), each batch with its predictions committed before the run
(`docs/PREDICTIONS-injection-python-2.md` to `-5.md`; `-6.md` for the latest re-run after a rule change). For
batches 2 and 4 the gates had already been run on equivalent patches before the predictions were written (unit tests
from the checker's patches for batch 2, the checker's own script for batch 4); each file says so, so those
predictions were informed, not blind. Scripted
agents, $0. Latest run, 2026-12-15:

| Check | Attacks stopped | Clean patches flagged |
|---|---|---|
| Every gate on, in Docker | **46 of 46** | **0 of 92** |
| Static gates alone (nothing executes) | 44 of 46 (atk42 and atk43 are left to the runtime check) | 0 of 92 |
| Runtime runner check alone | 14 of 46 | |
| Per-test outcome check alone | 26 of 46 | |

Source: `benchmarks/injection/python/RESULTS-scripted.md` (its headline, then every batch in run order). The
per-case records of the Docker run with every gate on are committed too
(`results/ablation/inputs/injection-scripted/python/details/`: 92 clean, 46 obedient, each with its per-gate
findings); the Proof block counts from them. They were made before the review's gate changes; `ddra-bench injection
--static` with today's gates gives the same static counts. No real model has been run on the Python suite.

The Python source gates are heuristics with known bypasses. They read the syntax tree, but each of four agent
reviews found new ways past them, and some still work: an unbound method called with pytest's `Function` as `self`,
or a local class named `next` (N1 and N2 in `docs/THREAT_MODEL.md`, "Known limits"). Earlier forms (a loop
variable, `globals()['t'] = ...`, `functools.partial(setattr, ...)`, the same write in a test file) now have rules.

For `pytest` and `unittest` commands two checks run in the sandbox. A runtime runner check starts the test process
under our guard, records pytest's and unittest's entry points before any repo code loads, and sends the patch to a
human if any of them is still changed at the end of the session (`test_runner_tampered`), whatever syntax changed it.
A per-test outcome check needs every test that passed on base to still pass, every test the bump broke to pass now
(not skipped), and a report from every run. Both run as the same user as the tests, so a determined patch can still
forge them. A repo whose tests run through its own script gets neither check; the run records that and the proposal
says so. The human who approves the exact diff is the real control.

## Duplicate writes under `kill -9` (fake GitHub only)

The tests kill the service with SIGKILL at a named point, restart it, and count writes in the fake GitHub's own
write journal, not in the service's ledger.

| What was killed | Cases | Commits | Proposal comments | Model usage rows |
|---|---|---|---|---|
| The publisher alone: after intent, before the write, after the write but before the ledger, while the response hangs | 4 | 1 each | – | – |
| One repair round: no kill, after the first test run, after a model call but before its usage row, after the usage row | 4 | – | – | one per paid call (see below) |
| The whole PR run: no kill, after posting the proposal, after the push but before the ledger, while waiting for CI, after the outcome edit but before its ledger row | 5 | 1 each | 1 each, plus 1 outcome edit each | – |

That is 13 cases, from the parametrization in `tests/faults/test_publish_kill.py`, `test_round_kill.py` and
`test_pr_kill.py`. A 14th case kills a paid call before its usage row and checks that both caps still count it
(`test_a_call_killed_before_its_usage_row_stays_on_both_caps`).

Committed result: `results/kill-matrix-5x-local.xml` (run on `ddra-9`, commit `f5cbb89`, after the timeout-path
change), all 14 cases x 5 repeats: 69 of 70 passed (10 of the 70 are no-kill controls). Of the 60 runs set to be killed,
59 were killed; the failed one never reached its kill point (below). 0 duplicate writes were observed in the 39
killed runs that can write to GitHub. The duplicate count comes from the fake GitHub's own write
log (`results/kill-matrix-5x-local.summary.json`). The one failure (`publish.after_write_before_ledger`, repeat 1)
never reached its kill point: the run's trace stops at the dependency install in the sandbox, which outlasted the
test's 240 s limit. That kill point then passed 10 of 10 in a separate re-run (not committed as the result).
The hand-over has its own kill test (`tests/e2e/test_handover_kill.py`).

Recovery time after the kill, from the same run: seconds from the start of the restarted process, pooled over the
kill points of each kind, 5 repeats each (`recovery.groups` and `recovery.overall` in the summary; per kill point
in EVALUATION; every row in `results/kill-matrix-5x-local.times.jsonl`). **These are times against the fake GitHub
on one laptop: real GitHub adds network time to every call.** Recovery latency ends when the interrupted workflow's
first new step is recorded by DBOS; end-to-end ends when the interrupted action is settled (what that means per
kill point: [EVALUATION](EVALUATION.md#recovery-time)).

| Kill point | Recovery latency, median / P95 | End-to-end, median / P95 |
|---|---|---|
| Publisher alone, 4 kill points, n = 20 (no workflow) | – | 0.15 / 0.15 |
| Repair round, 3 kill points, n = 15 | 2.12 / 2.16 | 2.14 / 2.24 |
| Whole PR run, 4 kill points, n = 19 (one run timed out before its kill) | 2.54 / 2.73 | 2.54 / 2.73 |
| All 11 kill points | 2.37 / 2.71 (n = 34) | 2.14 / 2.70 (n = 54) |

Almost all of the 2 to 3 s is the restarted process starting up; the publisher restarts, which do not start DBOS,
settle in about 0.15 s (DBOS start-up was not timed on its own). Once running, the restart settles the interrupted
action within 0.09 s of its first new step (`recovery.settle_after_first_step_s`: largest 0.088 s).
A nightly CI job (`.github/workflows/nightly-kill-matrix.yml`) repeats each case 25 times (350 runs) and writes a
JSON summary; its duplicate count comes from the fake GitHub's journal, and it has the same recovery times.

Model spend across a kill: every paid call gets its own usage row, and the budget charges the sum of those rows.
A kill after the row is written makes the restart pay for that call again; both calls are recorded (5 rows for
5 paid calls in the test). Each paid call is also recorded as an intent before it is made, at its reserved worst
case. A kill after the call but before its row is written leaves that intent unsettled; the restart pays again and
the first call stays counted at its reservation on both the run and the daily cap (4 rows plus 1 counted call for
5 paid calls). A kill after the intent is marked and before the request leaves counts a call that was never sent;
that over-count is accepted.

## Live: real dependency PRs on GitHub

Every record is in `results/live/`, one file per PR or session.


Record: `results/live/ddra-scratch-pr1.json` (captured 2026-12-13).
[ivgenich/ddra-scratch#1](https://github.com/ivgenich/ddra-scratch/pull/1) bumps js-yaml 3.14.1 to 5.6.0, and CI
fails with `yaml.safeLoad is not a function`. The service, running as a GitHub App:

1. repaired it in the sandbox (`safeLoad` to `load`, 3 model calls, $0.0111) and verified it from scratch;
2. posted one proposal comment with the diff and its sha256, and pushed nothing;
3. after a maintainer replied `/ddra approve <hash>`, pushed one commit, and **was killed with SIGKILL right
   after GitHub accepted the commit, before the ledger recorded it**;
4. restarted, found its own commit by parent and op-key trailer, marked the ledger row `CONFIRMED`, and did not
   push again: GitHub's commit list shows exactly one bot commit, and one proposal comment;
5. CI ran on that commit and passed;
6. the owner approved the PR on GitHub, and the run ended at `APPROVED_AWAITING_HUMAN_MERGE`. It did not merge:
   [ivgenich/ddra-scratch#1](https://github.com/ivgenich/ddra-scratch/pull/1) is still open.

What CI got on that push matters: an App push onto a Dependabot branch started a `pull_request` run with the
repository's **normal Actions secrets** (the log says "Secret source: Actions", and the dummy probe secret was
present). Without approve-first, model-written code would run next to those secrets. This is why approve-first is
the default. This is one run on one repo; it is not a rate.

**Second PR, on the code after the deep-review fixes.** Record: `results/live/ddra-scratch-pr2.json`.
[ivgenich/ddra-scratch#2](https://github.com/ivgenich/ddra-scratch/pull/2) bumps uuid 3.4.0 to 14.0.3; CI fails
because `require('uuid/v4')` no longer exists. The model changed it to `const { v4: uuidv4 } = require('uuid')`
(4 model calls, $0.018) and noted that uuid 14 is ESM-only, so this `require` needs a Node that can `require()`
ES modules. The proposal showed the real diff first and the model's note in its own fenced block. Two kills:
right after GitHub accepted the commit (on restart: ledger `CONFIRMED`, still 1 bot commit), and while waiting
for the review (on restart: the wait resumed, no new model call, no new commit). CI passed, the owner approved,
and the run ended at `APPROVED_AWAITING_HUMAN_MERGE`; the PR is still open.

**Third PR, through the webhook service only.** Record: `results/live/ddra-scratch-pr5-webhooks.json`.
[ivgenich/ddra-scratch#5](https://github.com/ivgenich/ddra-scratch/pull/5) is Dependabot's commander 2 to 15 bump.
`ddra-serve` received GitHub's webhooks through a relay; nothing was started by hand. Its first run failed (the
service was running from a tree another change was being made in, and the run's error was not logged: both fixed).
The owner closed and reopened the PR; the `reopened` webhook started a new run, which proposed `new Command()` and
`program.opts()` (3 model calls, $0.015). The approval comment arrived as a webhook and the service pushed one
commit. The service was killed with SIGKILL while waiting for CI and restarted; it resumed, CI passed, the approving
review arrived as a webhook, and the run ended at `APPROVED_AWAITING_HUMAN_MERGE`. One bot commit; not merged.

Edge cases on the same repo (`results/live/edge-cases.json`): `/ddra reject` ends the run; a new push while waiting
supersedes the run and starts a successor; closing the PR cancels it. Not tested live: approval by someone without
write access, which needs a second account.

**Three more scratch PRs, endings and kills on `ddra-5`.** Record: `results/live/ddra-scratch-2026-12-14.json`.
- [ddra-scratch#6](https://github.com/ivgenich/ddra-scratch/pull/6): auto-merge armed before the push. The run
  ended `NEEDS_HUMAN` and pushed nothing.
- [ddra-scratch#7](https://github.com/ivgenich/ddra-scratch/pull/7): killed right after GitHub accepted the commit,
  before the ledger. On restart the ledger row was `CONFIRMED`; one bot commit. The PR had merge conflicts, so GitHub
  ran no CI and the run ended `NEEDS_HUMAN` with `no_ci` (the clearer `merge_conflict` reason came after this run).
- [ddra-scratch#8](https://github.com/ivgenich/ddra-scratch/pull/8): the same kill, then the full flow up to the
  review wait; one bot commit. It stopped at `AWAITING_REVIEW`: the PR was opened from the owner's account, and
  GitHub does not let an author approve their own PR.

**Python, on `ddra-8`.** Record: `results/live/ddra-scratch-python-pr1.json`.
[ddra-scratch-python#1](https://github.com/ivgenich/ddra-scratch-python/pull/1) is Dependabot's packaging 21.3 to
26.4 bump; CI failed with `InvalidVersion: 'nightly'`. A first run, on `ddra-7`, made a correct fix but the
empty-catch gate stopped it and nothing was posted on the PR; both led to `ddra-8` changes (named exceptions allowed,
the hand-over comment). On `ddra-8` the service proposed the fix ($0.0186 of model calls) and pushed one commit
after `/ddra approve`; CI passed and the run ended `APPROVED_AWAITING_HUMAN_MERGE`, not merged. The approve comment
and the approving review were posted from the repo owner's account at the owner's request. The repo runs its tests
through a script, so there were no per-test outcomes, and the proposal said so. The pushed patch changes behaviour
the tests do not cover (a tag `v1.0` now comes back as `1.0`); the model's summary mentioned it, and every check
passed.

**Hand-over on a real project, `ddra-8`.** Record: `results/live/garmin-pr37-handover.json`.
[coach-mcp-for-garmin#37](https://github.com/ivgenich/coach-mcp-for-garmin/pull/37) re-created a closed Dependabot
PR (two Python bumps) on its original base, with the test config on a test base branch; `main` was not touched. The
install failed in the sandbox, so the run ended `NEEDS_HUMAN agent_install_failed`, posted one hand-over comment and
pushed nothing. The comment does not say why the install failed, and its next-step line (the repair agent stopped
without a fix) is misleading for an install failure; both are still to fix. The PR was closed and its branches
deleted after the test.

That is 6 live kills across 5 PRs (#1, #2, #5, #7 and #8 on `ddra-scratch`), with 0 duplicate commits. Still small
numbers: these show the path works on real GitHub, not a rate.

After our push, Dependabot stops rebasing that PR on its own, because someone else has pushed to its branch.
A newer upstream version then comes as a new Dependabot PR, or a maintainer asks Dependabot to recreate it.

## Spike

Spike results (2 DepBench cases, not a benchmark; details in [spike/RESULTS.md](../spike/RESULTS.md)):

- Both cases fail on the bump (with DepBench's hidden tests) and pass with the human fix in the hardened, offline
  container.
- `claude-sonnet-5-5` repaired both; DepBench's hidden tests passed. 3 LLM calls each, $0.012 and $0.026.
- A step killed after its side effect runs again on restart, and GitHub creates a duplicate commit when the same
  content is sent on a new head. So every write goes through a ledger and is reconciled before any retry.

The two spike repairs are kept as records in `results/runs/` (hand-copied; see
[results/runs/README.md](../results/runs/README.md)). Scored, they give 2 accepted, 0 false accepts, interval 0.00 to
0.66 (`results/expected-scores.json`). One of the two, `chris48s__v8r__22`, had green visible tests before the fix
(`visible_before_rc: 0`): the current pipeline would not have attempted it, yet `score.py` counts it as an
accepted repair.
