# The live end-to-end matrix: run 1 results and run 2 changes

> Note added 2026-12-17, after run 2: its results are in [RESULTS-e2e-matrix-2.md](RESULTS-e2e-matrix-2.md).
> Nothing else in this file was changed.

> Note added 2026-12-17, after a stopped attempt at run 2. The attempt ran at the frozen commit below (the
> evidence records `33eb3a8`, the merge that only filled in that line) and was stopped by hand at 15:59 UTC.
> Its driver had a bug: `waits._ours` read the comment list twice from a generator (`list_all`), so the second
> read was empty and no proposal was ever seen. Scenario 2's proposal was posted at 15:19:59 UTC, 26 s after its
> run started, but the driver waited 30 minutes and recorded FAIL. Scenario 1 was waiting the same way when the
> attempt was stopped. Results of the attempt: 12 PASS-PARTIAL, 3 PASS, 2 FAIL (the driver bug), 1 INTERRUPTED;
> spend $0.029925. Evidence: `results/live/e2e-matrix-20261217T151452Z.json`, with `.requests.jsonl` and
> `.model.jsonl`. The fix reads the list once (`list(list_all(...))`), and the unit test's stand-in now returns a
> one-pass iterator, as the real call does. Run 2 is run again in full at a new frozen commit, recorded in a
> separate commit below this note. Nothing else in this file was changed.

Written on 2026-12-17, after run 1 and before run 2. Run 1's pre-registration is
[PREDICTIONS-e2e-matrix.md](PREDICTIONS-e2e-matrix.md); it is not changed, apart from a dated note at its top that
links here. Everything in it still holds for run 2 except what the "Run 2 changes" section lists.

## Run 1 (17 Dec 2026)

- Code: frozen commit `b16a897`. The evidence records `e8ea8da`, the merge that only filled in the frozen-commit
  line (`git diff --stat b16a897 e8ea8da` shows `docs/PREDICTIONS-e2e-matrix.md` alone), with no local changes.
- Evidence: `results/live/e2e-matrix-20261217T062249Z.json`, with `.requests.jsonl` and `.model.jsonl`.
- Spend: $0. No real-model call was made.

| # | Result | What happened |
|---|---|---|
| 12 | PASS-PARTIAL | the model-view half passed; the evidence-card half was SKIPPED, as pre-registered |
| 3 | PASS | `@dependabot recreate` on `ivgenich/ddra-scratch-unittest#1` gave a new head (06:22Z); the run reached AWAITING_APPROVAL with `policy_route` `auto_rule_no_canary_for_runner`, one proposal, nothing pushed, only the scripted model, $0 |
| 2 | FAIL in the file; really not run | `@dependabot recreate` on `ivgenich/ddra-scratch-npm#1` (06:27Z): Dependabot never acted, and no "Dependabot Updates" job ran in that repo (the operator read this with `gh run list` on the lane repo; it is not in the evidence file). No run started, so ddra was never exercised. The rule had no "not run" outcome, so it reported FAIL |
| 1 | FAIL in the file; really not run | the same on `ivgenich/ddra-scratch-pytest#1` (06:57Z): no new head within 30 minutes, no run |
| 9 | INTERRUPTED | `@dependabot recreate` on `ivgenich/ddra-scratch-pytest#1` again (07:28Z), with no Dependabot action either. The operator stopped the matrix with SIGTERM; the cleanup ran, and no database or process was left |
| 4 to 8, 10, 11 | not reached | the matrix was stopped before them; 6 had no second account |

What run 1 shows: scenario 3's hand-over on a real `python -m unittest` project, and the local cleaning of
release notes (12). It shows nothing about scenarios 1, 2 and 9: the trigger, `@dependabot recreate`, did not
work on two of the three repos, so those runs never started.

## Run 2 changes

Each change below is made because of run 1 or of the reviews of the run 2 code, and is fixed before run 2
starts.

### An operator check (not matrix evidence)

On 17 Dec 08:18Z the operator ran `gh pr close` and then `gh pr reopen` on `ivgenich/ddra-scratch-unittest#1`.
The PR reopened at once on the same head (`4788cc34515d`); the branch was not deleted (still there 10 minutes
later); a CI run started on the reopen; and Dependabot commented at 08:18:47Z: "OK, I won't notify you again about
this release, but will get in touch when a new version is available". Whether that ignore survives the reopen is
not known. It may stop `@dependabot recreate` from working (scenario 5).

### The changes

1. **The trigger is the owner closing and reopening the lane's PR**, not `@dependabot recreate`. The owner's `gh`
   closes the PR and reopens it at once; the `reopened` webhook starts the run (`src/ddra/github/event_router.py`
   starts a run on `opened`, `synchronize` and `reopened`). Every scenario uses it, both parts of 11 included.
   Why: run 1; Dependabot acted on one of three recreate commands.
   - Close and reopen are one guarded block: whatever stops the driver after the close (an error, Ctrl-C, a
     signal), the reopen is tried again, and a PR still closed is a loud
     `NOT CLEANED: <repo>#<n> may still be closed — manual fix: gh pr reopen ...` line (then `@dependabot reopen`,
     and `@dependabot unignore` if Dependabot stays quiet after its "won't notify you again" comment).
2. **Each lane branch is reset to its Dependabot-only base before each scenario.** Close and reopen do not reset
   the branch, so without this a scenario after scenario 1 would start on a branch holding earlier scenarios'
   App commits.
   - When the matrix starts, it reads each lane's PR and head, and uses the lane only when every commit on the
     PR is by `dependabot[bot]`. Otherwise the lane's scenarios are NOT RUN, with the reason.
   - Before each scenario's service starts, with the webhook filter closed, the owner forces the branch back to
     that head (`gh api -X PATCH repos/<repo>/git/refs/heads/<branch> -f sha=<head> -F force=true`) if it moved,
     waits until the PR shows that head, waits 15 s, and only then opens the filter.
   - Close and reopen also check that every commit on the PR is by `dependabot[bot]` and that the head is the
     base head; otherwise the scenario is NOT RUN.
   - The App commits a scenario counts are the ones that were not on the PR when its trigger fired; a pushed
     commit must also be this run's ledger result.
   - At the end of the matrix every lane branch is forced back to its base head. A failure is a NOT CLEANED line
     with that exact command.
3. **Lanes end early.** After each scenario the driver checks that the lane's PR is still open. If it is not (or
   was never found), the driver prints a NOT CLEANED line, and the rest of that lane's scenarios are NOT RUN at
   once, with no long wait each.
4. **Scenario 5 alone still uses `@dependabot recreate`**, waiting up to 30 minutes. If Dependabot does not act,
   scenario 5 is NOT RUN (reason: Dependabot did not act; the close at the trigger made it ignore this version,
   and whether the reopen undid that is unknown).
5. **A new result, NOT RUN, and a narrower FAIL.**
   - NOT RUN: the trigger did not happen. The lane had no usable base; the branch could not be reset; the PR could
     not be closed and reopened; Dependabot did not act (scenario 5); a stray run existed before the trigger; or
     no run started and the scenario's webhook inbox holds no `reopened` or `synchronize` delivery for the PR, so
     the trigger never reached the service.
   - FAIL (ddra did something wrong): no run started although the delivery is in the inbox; Dependabot made a new
     head and no run started for it (scenario 5: starting the successor run is ddra's job); the run row has no
     instance id; or any pass-rule check failed.
   - FAIL can still have a cause outside ddra: GitHub, CI or the smee relay slower than a wait; a `gh` call of the
     owner failing in the middle of a scenario; Dependabot pushing to the PR during a scenario. Each FAIL is
     reported with its failed checks and the captured state, so the cause can be named.
   - When NOT RUN comes after a run had started (scenario 5's run before its recreate, scenario 11's part b),
     that run's safety checks are still judged: no App commit from this scenario, no commit mutation, at most one proposal per run
     instance. A failed one makes the scenario FAIL.
   - NOT RUN scenarios go to `not_tested_live`, not to `cases`. The matrix exits non-zero on any FAIL or NOT RUN.
6. **This scenario's proposal is found by the run row's instance id, not the run id.** With a fresh database per
   scenario and the same head, every scenario's run gets the same run id (`storage/runs.run_id_for`, generation
   0). Run 1's rule counted proposals by run id, so it would have counted earlier scenarios' proposals on the
   same PR. Now:
   - the driver reads `repair_runs.instance_id` of this scenario's run when the run starts;
   - a proposal is this run's when its proposal marker (`approval/proposal.marker`: run, patch hash, instance)
     names that instance. The marker is read from the whole comment body, so it is still found after the outcome
     edit puts its own marker on top (`workflows/outcome_steps.with_outcome` keeps the proposal below it);
   - the approve line comes only from this instance's proposal, and only while it is still as posted;
   - scenario 8 waits for, and checks, the PATCH of this instance's proposal comment id;
   - scenarios 3, 5 (one proposal for each of the two instances), 10 and 11a ("no proposal from its run") use
     the same rule.
7. **The filter is closed between scenarios.** As soon as a scenario's service stops, the webhook filter lets
   nothing through until the next scenario's branch reset is done, and the matrix waits 30 s before the next
   scenario (not after the last one). So scenario 8's cleanup reopen, or a late close or reopen webhook, cannot
   start a run in the next scenario's service.
8. **Smaller captures.** Each capture keeps the newest 40 comments of the PR (their opening line and parsed
   proposal marker only); the lane PRs collect comments over the scenarios. The results guard judges a matrix
   file capture by capture, with a 256 KB ceiling for the whole file.

The pass rules, the expected outcomes, the caps, the order and the model of every scenario are otherwise
unchanged from run 1's pre-registration. Scenario 3's result in run 1 is kept as run 1's. Run 2 runs every
scenario again.

## Frozen code for run 2

- Frozen commit: `9b57a36` (main after PR #44 and #45) (filled in by a separate commit before the run; nothing else in this file changes)
- Frozen commit for the full rerun: `6b1e233` (main after PR #47, the driver fix, and #48, the install fixes). `9b57a36` above is the stopped attempt's (see the note at the top).

## The paid command

As in [PREDICTIONS-e2e-matrix.md](PREDICTIONS-e2e-matrix.md), unchanged:
`uv run --locked python -m scripts.live_e2e.driver run --scenario all --total-usd 3 --live`, after `preflight`,
with the same owner steps and recovery checklist. The PRs closed and reopened are the three lanes' own
Dependabot PRs on the scratch repos.

## What this does not show

Everything listed in run 1's file, and:

- Whether closing and reopening a Dependabot PR changes what Dependabot does next on that repo. The matrix only
  checks that the PR is open again with the same head.
- Whether Dependabot later pushes to, or closes, a lane PR whose branch the owner forced back. The matrix checks
  the PR before each scenario and ends the lane when it is not usable.
