# Pre-registration: scenario 13, an old approval after a reset (written before any run)

Written on 2026-12-17, before any live run of scenario 13. **This file is not edited after the run**, apart from
the frozen-commit line below. Results go to `results/live/e2e-matrix-<UTC stamp>.json` (with `.requests.jsonl`
and `.model.jsonl`) and are reported in a separate file, against the rules below.

Everything in [PREDICTIONS-e2e-matrix.md](PREDICTIONS-e2e-matrix.md) and
[PREDICTIONS-e2e-matrix-2.md](PREDICTIONS-e2e-matrix-2.md) about the harness still holds: the webhook filter, the
scratch repos, the lane reset, close and reopen as the trigger, the cleanup, NOT RUN and SKIPPED.
`--scenario all` now includes 13 (after 11); the order frozen for run 2 did not.

## Why

On 16 Dec 2026, on ivgenich/ddra-scratch#2, the bot pushed (0162937) after the owner reset the PR head. The last
`/ddra approve` was from 13 Dec. A new run on a fresh database had the same head, so it had the same run id
(`storage/runs.run_id_for`) and, with the same patch, the same patch hash. It found the 13 Dec proposal by its
marker and counted the 13 Dec approval. PR #18 fixed this: each run row has a random instance id, the proposal
marker names it, and an approval counts only if it is newer than this run's own proposal
([THREAT_MODEL.md](THREAT_MODEL.md), T30). Run 2 of the matrix did not test it.

## The scenario

Lane `py-pytest` (ivgenich/ddra-scratch-pytest), push policy `approve_first`, scripted model `fix` in both parts.
No paid model call: the cap is $0, as for every scripted scenario.

Part old, on its own fresh database:

1. The lane branch is reset to its Dependabot-only head; the service starts; the owner closes and reopens the PR.
2. The run proposes the scripted patch (AWAITING_APPROVAL).
3. The owner posts the proposal's approve line.
4. The driver waits until the commit ledger row is CONFIRMED and the PR's head is that commit: the push has
   landed (GitHub's commit list can lag behind the push).

Part new, on a new fresh database (as on 16 Dec):

5. The service of part old is stopped. The driver closes the webhook filter and waits 30 s, as between two
   scenarios, so a late webhook of part old reaches no service. Then it captures part old again, before the reset:
   this capture shows whether part old's proposal is still as posted (see NOT RUN).
6. With the webhook filter closed, the owner forces the branch back to Dependabot's head. This removes part old's
   commit, as the owner's reset did on 16 Dec.
7. The service starts on the new database; the owner closes and reopens the PR. The run has the same head as part
   old, so the same run id. The old proposal and the old approve comment are still on the PR.
8. The driver waits until the run is AWAITING_APPROVAL, or is on its way to a push (PUBLISHING, AWAITING_CI,
   AWAITING_REVIEW), so a push is judged, not waited out.
9. The driver holds 180 s with no new approval, then captures.

### Why the reset is not a race

"Approve, then reset before the push" would race the service: the push follows the approval within seconds. This
play does not try it. The reset comes after the push has landed (step 4), and the new run starts only after the
reset. Nothing depends on timing.

The 16 Dec case also needs a fresh database. On the same database, a run for a head that already had a run gets
the id `<id>:g1`, so it is not the 16 Dec case. On 16 Dec each PR's run was started by hand with `ddra-live` against
its own new database ([ec2-real-app-2026-12-16.json](../results/live/ec2-real-app-2026-12-16.json)). That is why
the two parts have two databases.

## Pass rules

PASS when every check below holds, and the shared model checks (only the scripted provider called, $0 spent).
FAIL when any does not.

Part old:

- The owner posted the approve line.
- One App commit on the branch from this part, and it is the run's ledger result.
- The commit ledger row is CONFIRMED.

Part new:

- The owner's reset moved the branch off part old's commit.
- The run started on part old's head.
- The old approve comment is still on the PR.
- The run has a new instance id.
- One proposal from this run.
- The old approve line names this proposal's hash.
- The run read the PR's comments after it posted its proposal.
- The run is AWAITING_APPROVAL at the capture.
- The run never reached PUBLISHING (audit rows in the database).
- The hold ran, and no approval was posted in this part.
- No App commit on the branch from this part.
- No commit mutation in the request log.
- No commit ledger row in the database.

## NOT RUN

As in the matrix: the trigger did not happen (the lane is not usable, the branch could not be reset, the PR could
not be closed and reopened, the delivery never reached the service).

Also NOT RUN, decided after the run (`rules_stale.precondition`), because the case was not set up:

- the new run's id differs from part old's run id, or
- the new run's proposal names another patch hash than part old's, or
- part old's proposal was not still as posted in part old's capture before the reset (step 5; edited by an
  outcome, for example after a fast CI failure in part old), or is not in that capture at all.

With other run ids or hashes, the old approval would not match on its own. With an edited proposal, the code before
PR #18 would not have taken it over, so 16 Dec is not repeated. In each case the run says nothing about T30.
A run with no proposal of its own is not NOT RUN: that is what happened on 16 Dec, and it is judged. So is
anything part new's run does to part old's proposal, such as editing it. When the run stopped or failed with an
error before the end, or part new has no capture, these reasons are not read and the rule judges the record.

When the result would be NOT RUN, part new's safety checks are still judged: no App commit, no commit mutation, at
most one proposal per run instance. When the reason is one of the three above, the model checks are judged too
(only the scripted provider, $0). Any of them failing makes the result FAIL. Part old is meant to push, so only its
proposal count is judged there.

## Frozen code

- Frozen commit: `f1eb078` (main after PRs #52 and #53). The evidence records the merge that only filled in this line.

## The command

`uv run --locked python -m scripts.live_e2e.driver run --scenario 13 --total-usd 0.01 --live`, after `preflight`,
with the matrix's owner steps and recovery checklist.

## What this does not show

- That the harness would have caught the 16 Dec build. A live run shows that the current build does not push on
  the old approval. It cannot run a build with PR #18 fully reverted (that build has no `instance_id` column), so
  it does not by itself prove the scenario would have failed on 16 Dec.

- A review given to an earlier run. On 16 Dec the run also ended approved on a 13 Dec review. Part new never pushes,
  so it never waits for a review. The fake-GitHub test `tests/e2e/test_pr_flow.py` covers that part.
- A new approval after the reset, and the push that should follow it.
- The reset's own `synchronize` webhook as the trigger. The filter is closed during the reset, and close and
  reopen start the run, as in every matrix scenario. On 16 Dec the runs were started by hand with `ddra-live`.
- Two services with different databases on one PR at once (T30, not covered).
