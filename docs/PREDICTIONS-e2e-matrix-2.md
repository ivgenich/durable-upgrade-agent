# The live end-to-end matrix: run 1 results and run 2 changes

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
| 2 | FAIL in the file; really not run | `@dependabot recreate` on `ivgenich/ddra-scratch-npm#1` (06:27Z): Dependabot never acted, and no "Dependabot Updates" job ran in that repo. No run started, so ddra was never exercised. The rule had no "not run" outcome, so it reported FAIL |
| 1 | FAIL in the file; really not run | the same on `ivgenich/ddra-scratch-pytest#1` (06:57Z): no new head within 30 minutes, no run |
| 9 | INTERRUPTED | `@dependabot recreate` on `ivgenich/ddra-scratch-pytest#1` again (07:28Z), with no Dependabot action either. The operator stopped the matrix with SIGTERM; the cleanup ran, and no database or process was left |
| 4 to 8, 10, 11 | not reached | the matrix was stopped before them; 6 had no second account |

What run 1 shows: scenario 3's hand-over on a real `python -m unittest` project, and the local cleaning of
release notes (12). It shows nothing about scenarios 1, 2 and 9: the trigger, `@dependabot recreate`, did not
work on two of the three repos, so those runs never started.

## Run 2 changes

Each change below is made because of run 1, and is fixed before run 2 starts.

1. **The trigger is the owner closing and reopening the lane's PR**, not `@dependabot recreate`. The owner's `gh`
   closes the PR and reopens it at once; the `reopened` webhook starts the run (`src/ddra/github/event_router.py`
   starts a run on `opened`, `synchronize` and `reopened`). This is used by every scenario, both parts of 11
   included. Why: run 1's evidence above; Dependabot acted on one of three recreate commands.
   - Dependabot on close: closing a Dependabot PR is expected to make Dependabot comment that it will ignore that
     version, and reopening it is expected to undo that. This is not verified here. If GitHub refuses the reopen
     (for example, Dependabot deleted its branch), the PR stays closed: the driver prints
     `NOT CLEANED: <repo>#<n> may still be closed — manual fix: gh pr reopen ...` and the scenario is NOT RUN.
     The same happens if GitHub does not show the PR open again within 120 s.
   - Before it closes the PR, the driver checks that the scenario's fresh database has no run yet. If one exists
     (a stray webhook), the scenario is NOT RUN.
2. **Scenario 5 alone still uses `@dependabot recreate`**: it needs a new Dependabot head while a run waits. It
   waits up to 30 minutes. If Dependabot does not act, scenario 5 is NOT RUN (reason: Dependabot did not act),
   not FAIL.
3. **A new result, NOT RUN.** When the trigger itself never happened, the scenario is NOT RUN with the reason,
   never FAIL. This covers: no run started within 15 minutes of the trigger, the reopen failed, a stray run
   existed before the trigger, no open lane PR, a lane PR that the evidence cites, and Dependabot not acting
   (scenario 5). A FAIL now means ddra did something wrong. NOT RUN scenarios go to `not_tested_live` in the
   evidence file, not to `cases`. The matrix still exits non-zero on any FAIL or NOT RUN.
4. **This scenario's proposal is found by the run row's instance id, not the run id.** With a fresh database per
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
5. **The filter is closed between scenarios.** As soon as a scenario's service stops, the webhook filter lets
   nothing through until the next scenario begins, and the matrix waits 30 s before that. So scenario 8's
   cleanup reopen (and any late close or reopen webhook) cannot start a run in the next scenario's service.

The pass rules, the expected outcomes, the caps, the order and the model of every scenario are otherwise
unchanged from run 1's pre-registration. Scenario 3's result in run 1 is kept as run 1's. Run 2 runs every
scenario again.

## Frozen code for run 2

- Frozen commit: `________` (filled in by a separate commit before the run; nothing else in this file changes)

## The paid command

As in [PREDICTIONS-e2e-matrix.md](PREDICTIONS-e2e-matrix.md), unchanged:
`uv run --locked python -m scripts.live_e2e.driver run --scenario all --total-usd 3 --live`, after `preflight`,
with the same owner steps and recovery checklist. The PRs closed and reopened are the three lanes' own
Dependabot PRs on the scratch repos.

## What this does not show

Everything listed in run 1's file, and:

- Whether closing and reopening a Dependabot PR changes what Dependabot does next on that repo. The matrix only
  checks that the PR is open again with the same head.
