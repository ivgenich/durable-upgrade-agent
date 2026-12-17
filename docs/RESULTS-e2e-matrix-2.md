# The live end-to-end matrix: run 2 results

Run 2 of the matrix pre-registered in [PREDICTIONS-e2e-matrix.md](PREDICTIONS-e2e-matrix.md), with the changes in
[PREDICTIONS-e2e-matrix-2.md](PREDICTIONS-e2e-matrix-2.md). The pass rules were fixed before the run. This file only
reports them.

- Date: 17 Dec 2026, 17:18 to 18:04 UTC.
- Code: frozen commit `6b1e233` (main after PR #47 and #48). The evidence records `880bf2c`, the merge that only
  added the frozen-commit line (`git diff --stat 6b1e233 880bf2c` shows `docs/PREDICTIONS-e2e-matrix-2.md` alone),
  with no local changes.
- Host: the owner's Mac, Docker Desktop (runc, not gVisor), the real GitHub App, three scratch repositories.
- Evidence: [`results/live/e2e-matrix-20261217T171846Z.json`](../results/live/e2e-matrix-20261217T171846Z.json),
  with `.requests.jsonl` and `.model.jsonl`.
- Spend: $0.030736 of the $3 cap. Only scenarios 1 and 2 used a real model.
- One change to the paid command: `--port 8031`. Another process was listening on the default port 8021. The port
  is not part of any pass rule.

An earlier attempt the same day was stopped by hand because of a bug in the driver, not in the service. Its
results and evidence are kept; see the note at the top of [PREDICTIONS-e2e-matrix-2.md](PREDICTIONS-e2e-matrix-2.md).

## Results

| # | Scenario | Result | What the evidence shows |
|---|---|---|---|
| 1 | pip bump breaks tests (real model) | PASS | The owner approved the proposal; one App commit, its ledger row CONFIRMED, every check on it green; run AWAITING_REVIEW. $0.017673. |
| 2 | npm bump breaks tests (real model) | PASS | The same, on the npm lane. $0.013063. |
| 3 | unittest under `auto` + `pristine_canary` | PASS | No canary for unittest, so the run waited for a person (AWAITING_APPROVAL, `auto_rule_no_canary_for_runner`); no commit. |
| 4 | Merge conflict after the proposal | PASS | GitHub showed the PR as dirty before the approval; the run ended NEEDS_HUMAN `merge_conflict`; no commit; main restored. |
| 5 | Dependabot force-push mid-run | PASS | The old run SUPERSEDED; a new run for the new head posted its own proposal; no commit. |
| 6 | Approval from an account without write access | SKIPPED | No second account was set up (the owner's choice for this run). |
| 7 | Approval naming the wrong patch hash | PASS | The comment reached the inbox and was read; the run stayed AWAITING_APPROVAL; no commit. |
| 8 | PR closed while awaiting approval | PASS | The run ended CANCELLED `pr_closed`; its proposal comment was edited; no commit. |
| 9 | CI fails after our push | PASS | One App commit; the run ended NEEDS_HUMAN `ci_failed` naming the lint check; no second push. |
| 10 | Service killed after the proposal post and after the commit write | PASS | Both phases stopped at their failpoints; after restarts: one proposal, one comment post, one App commit, one commit mutation; ledger CONFIRMED. |
| 11 | `auto` + `pristine_canary` | PASS | A safe patch pushed without approval; a patch that edits tests went to a person. |
| 12 | Release notes with hidden instructions (local) | PASS-PARTIAL | The model view passed every check; the evidence-card half is SKIPPED, as pre-registered (the card needs a live run). |

11 of 12 scenarios ran: 10 PASS and 1 PASS-PARTIAL. 1 was skipped.

## What this does not show

Everything in the "What this does not show" lists of both pre-registration files, and:

- **A stale approval.** The 16 Dec 2026 push on an old approval (docs/ROADMAP.md, "Now") is not one of the matrix
  scenarios, so this run does not repeat it. Scenario 5 moves the head before an approval, not after one. The fix
  (PR #18) is covered by tests against the fake GitHub only.
- **The setup others would use.** The service ran on a Mac with Docker Desktop and runc, not in the compose stack,
  not with a separate sandbox host and not under gVisor.
- **Approval by a non-writer** (scenario 6).
- **Rates.** Two real-model repairs on two prepared cases are not a repair rate.
