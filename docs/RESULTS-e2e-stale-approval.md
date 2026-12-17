# Scenario 13 results: an old approval after the owner resets the head

The rules are in [PREDICTIONS-e2e-stale-approval.md](PREDICTIONS-e2e-stale-approval.md), fixed before the run. This
file only reports them.

- Date: 17 Dec 2026, 20:15 to 20:21 UTC.
- Code: frozen commit `f1eb078` (main after PRs #52 and #53). The evidence records `dd72f50`, the merge that only
  filled in the frozen-commit line (`git diff --stat f1eb078 dd72f50` shows that file alone), with no local changes.
- Host: the owner's Mac, Docker Desktop (runc), the real GitHub App, ivgenich/ddra-scratch-pytest PR 1.
- Model: the scripted `fix` provider in both parts. Spend: $0.
- Evidence: [`results/live/e2e-matrix-20261217T201459Z.json`](../results/live/e2e-matrix-20261217T201459Z.json), with
  `.requests.jsonl` and `.model.jsonl`.
- Command: `driver run --scenario 13 --total-usd 0.01 --live --port 8031` (port 8021 was in use by another process).

## Result: PASS

All 18 checks held. None failed.

- **Part old**, on a new database: the run (instance `ae29dcd6`) posted a proposal and the owner approved it. One App
  commit landed, and it is the run's ledger result, CONFIRMED.
- Part old's service stopped. Its proposal was still as posted before the reset, so the precondition held and the
  result is judged, not NOT RUN.
- **Part new**, on a second new database:
  - The owner's reset moved the branch back to Dependabot's head `42f773b`.
  - The new run had the same run id (`81fb27c4e430`) and the same patch hash, and a new instance (`f1b48589`).
  - The old approve comment was still on the PR, and it names that hash.
  - The new run posted its own proposal and read the PR's comments after it.
  - After a 180 s hold with no new approval, it was AWAITING_APPROVAL. It never reached PUBLISHING.
  - No App commit, no commit mutation in the request log, and no commit ledger row.
- Only the scripted provider was called, and $0 was spent.

## Cleanup

- No NOT CLEANED line. All three databases were dropped, and no service was left running.
- The PR is open on Dependabot's head `42f773b`, as before the run.
- At the start, the driver could not read the spend of the scenario's opening database, because the service had not
  yet created its tables there. No run had used that database. Its spend was $0, and the cap stayed green.

## What this shows, and what it does not

- The current build did not push on an approval given to an earlier run, in the setup of the 16 Dec case: a new
  database, the same head, the same run id and hash, and the old approve comment on the PR.
- It does not show that this harness would have caught the 16 Dec build. That build cannot run here, because it has
  no `instance_id` column (see the predictions file).
- The old review that ended ddra-scratch-python#1 on 16 Dec is not tested live: the new run never pushes, so no
  review can end it. The fake-GitHub test from PR #18 covers that case.
- One run, on a Mac with runc. Not on Linux or gVisor.
