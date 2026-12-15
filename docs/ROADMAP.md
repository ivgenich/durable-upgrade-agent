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

## In progress

1. Merge the mined real cases into the benchmark and re-score them with unchanged criteria.
2. Live tests on real repositories: a Python scratch repository (a full proposal → approval → push → CI flow), and
   a Python project whose tests run through its own script (a hand-over is expected).

## Next

### 1. Ablation study (about 1–2 days)
Run the same cases with each existing verification layer switched off and on, reusing the existing gate flags and
recorded patches, with no new paid model calls where the recorded artefacts are enough.
- Metrics: repair success, false accepts, false positives, correct patches rejected, incorrect patches accepted,
  inconclusive cases, time, and model calls and cost where they apply.
- Every denominator is named: false accepts among accepted patches, false accepts among all cases, and false
  positives among legitimate repairs are reported separately.
- Same cases, unchanged grading, raw outputs kept. A configuration that cannot be evaluated fairly is reported as
  such, not left out.
- A gap analysis (done, partial, in progress, not implemented, with file references) and the experiment plan are
  reviewed before any code is written.

### 2. Verification evidence card (about 1–2 days)
Each proposal lists the checks that actually ran, each with one state: PASSED, FAILED, NOT RUN or INCONCLUSIVE.
- Repair verification (tests, structure, behaviour, edge cases) is shown apart from publishing safety (approval,
  hash match, authorization).
- No confidence percentage: the benchmark is too small to calibrate one. The card says it describes executed
  checks and is not a probability that the patch is correct.

### 3. Release-notes edge-input gate (about one week)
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
