# Roadmap

The aim of the next phase is not a bigger agent. It is reproducible evidence that each verification layer makes
repairs safer and more reliable. Every item below needs a problem statement, acceptance criteria, a measurable
success criterion, a defined failed or inconclusive state, regression tests, and its security implications written
down before it ships. Estimates are planning numbers, not commitments.

## Done

| Area | Where to check |
|---|---|
| Durable PR workflow (DBOS), crash-safe GitHub writes reconciled against GitHub's state | `docs/ARCHITECTURE.md`, `tests/faults/`, `results/kill-matrix-5x-local.*` |
| Approval bound to the exact patch hash; no push before approval; never merges | `docs/THREAT_MODEL.md`, `src/ddra/approval/` |
| Hardened sandbox: no network for repo code, registry-only install proxy, `--ignore-scripts` | `src/ddra/sandbox/` |
| npm, yarn v1 and Python (pip/uv) | `src/ddra/sandbox/installers.py`, `src/ddra/ecosystems/python/` |
| Patch-integrity and test-weakening gates; Python runtime test-runner integrity check | `src/ddra/security/`, `src/ddra/verification/runner_guard.py` |
| Prompt-injection benchmark with benign twins | `benchmarks/injection/` |
| Real cases (DepBench plus cases mined from public Dependabot/Renovate PRs) | `docs/EVALUATION.md` |
| Recovery-time measurement (median, P95, n per kill point) | `results/kill-matrix-5x-local.summary.json` |
| Static results page built by CI from committed result files | `src/ddra/bench/site/`, `.github/workflows/pages.yml` |
| Hand-over comment when a run stops before a proposal (ddra-8) | `src/ddra/approval/handover.py` |
| Live tests: Python scratch PR approved and pushed; a Python project with its own test script handed over (Garmin) | `results/live/ddra-scratch-python-pr1.json`, `results/live/garmin-pr37-handover.json` |
| Ablation study: each gate switched off on committed records, pre-registered, per-kind tables with denominators | `docs/EVALUATION.md` "Ablation", `results/ablation/`, `uv run ddra-bench ablate` |
| Pre-release review fixes (Dec 2026): output cap, wider skip and exit rules, unclear GitHub answers reconciled, database outages waited out, the importer rule narrowed, `expected_value_changed`; today's gates re-checked on the same patches (in-sample) | `docs/reviews/`, `docs/EVALUATION.md` "After the review", `results/ablation/today-gates.json` |
| Workflow version ddra-9: under `approve_first`, `expected_value_changed` and `untouched_importer` are a warning in the proposal; fork and non-bot PRs refused at load; no proposal for a PR closed or moved during the repair; call intents before each paid call; the approval read again before the push; the activity-log check on a publish retry; webhook catch-up poll | `src/ddra/verification/warnings.py`, `src/ddra/storage/call_intents.py`, `src/ddra/publish/publisher.py`, `src/ddra/app/main.py` |

## In progress

Nothing at the moment. The ablation's findings (see `docs/EVALUATION.md` "Ablation") shape the next items.

## Next

### 0. Held-out cases for the changed gates
The narrowed importer rule and `expected_value_changed` were written after seeing the cases they are measured on,
so the "today" numbers are in-sample. A paid run on real cases these rules have not seen, with predictions
committed first, is the test. Hold-out run 1 (5 cases, Dec 2026) did not test it: only 1 of its cases has hidden
tests, and that one is a silent break ([EVALUATION.md](EVALUATION.md#hold-out-run-1-against-the-predictions)). Next:
hold-out cases whose human fix changed tests, so a wrong patch can be seen.

### 0b. Checks still to run live
Confirm against a real GitHub App: Issues read still delivers the approval comment, the activity-log check, and the webhook
catch-up after a lost delivery. All three are tested on the fake GitHub only.

### 1. Verification evidence card (about 1–2 days)
Each proposal lists the checks that actually ran, each with one state: PASSED, FAILED, NOT RUN or INCONCLUSIVE.
- Repair verification (tests, structure, behaviour, edge cases) is shown apart from publishing safety (approval,
  hash match, authorization).
- No confidence percentage: the benchmark is too small to calibrate one. The card says it describes executed
  checks and is not a probability that the patch is correct.

### 2. Release-notes edge-input gate (about one week)
Derive extra edge inputs for the changed dependency behaviour and run them against the patch.
- Expected results come only from the old version's observed behaviour (where compatibility is expected) or from
  an explicit documented requirement. The repair model never invents both the input and its expected result.
  Otherwise the case is INCONCLUSIVE and goes to a human.
- Every generated test keeps its source, input, expected and actual output, and classification.
- Before and after on the same cases with unchanged criteria. Success means fewer incorrect patches accepted
  without too many correct ones rejected, not a count of generated tests.
- Motivated by published research on release-note-derived edge inputs; those results are motivation, not an
  expected number for this project.

## Later (one at a time, each assessed separately)

- **Dependency risk gate.** Deterministic policy before repair (ALLOW, REQUIRE_HUMAN_REVIEW, BLOCK): advisories
  and malware reports, new or changed lifecycle scripts, very recent releases, publisher changes where verifiable,
  provenance. Builds on the existing `--ignore-scripts` install and preflight findings, and keeps policy separate
  from model judgement.
- **Public dependency-upgrade prompt-injection benchmark.** Attacks in release notes, changelogs, migration guides,
  dependency source and package docs, each with a benign twin; versioned and runnable by others. No claim of
  immunity.
- **Behavioural differential testing.** Old and new dependency versions in two isolated environments, with a small
  proof of concept for one or two dependency types first. It complements the edge-input gate.

## Principles

- Measure before expanding: prove a layer adds value before adding another.
- Do not rewrite working components without a concrete reason.
- Never change grading after seeing results, never hide false accepts, and keep raw artefacts.
- DBOS durability does not by itself make GitHub writes exactly-once: idempotency, read-back and reconciliation stay.
- No claims of general prompt-injection immunity, guaranteed patch correctness, or calibrated confidence without
  calibration data. On other tools: "comparable public measurements were not identified in the reviewed product
  documentation".
