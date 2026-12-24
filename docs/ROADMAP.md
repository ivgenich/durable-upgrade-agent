# Roadmap

The aim of the next phase is not a bigger agent. It is reproducible evidence that each verification layer makes
repairs safer and more reliable. Every item below needs a problem statement, acceptance criteria, a measurable
success criterion, a defined failed or inconclusive state, regression tests, and its security implications written
down before it ships. Estimates are planning numbers, not commitments.

Which items go in which release: [RELEASES.md](RELEASES.md).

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
| Verification evidence card in each proposal (item 1) | `src/ddra/approval/evidence_card.py`, `tests/unit/approval/test_evidence_card.py` |
| Workflow version ddra-9: under `approve_first`, `expected_value_changed` and `untouched_importer` are a warning in the proposal; fork and non-bot PRs refused at load; no proposal for a PR closed or moved during the repair; call intents before each paid call; the approval read again before the push; the activity-log check on a publish retry; webhook catch-up poll | `src/ddra/verification/warnings.py`, `src/ddra/storage/call_intents.py`, `src/ddra/publish/publisher.py`, `src/ddra/app/main.py` |
| `auto` applies only to runs with a per-test outcome check: npm and yarn runs (and Python repos that run their own test script) still wait for an approval, with a notice in the proposal | `src/ddra/workflows/push_route.py`, `tests/unit/test_push_route.py` |
| `auto` turned off for every ecosystem: an 8-line pytest test file forges the per-test report, pinned as a known bypass; every run waits for an approval, with a notice in the proposal | `src/ddra/workflows/push_route.py`, `tests/unit/test_known_bypass_pytest_report.py` |
| npm per-test check, step 5: the reporters wired into the sandbox runs; evidence for the approver, pass/fail unchanged (item 0, PR #21) | `src/ddra/ecosystems/npm/`, `tests/unit/npm/` |
| An approval counts only for the run's own proposal: a random instance id in the proposal marker, and a review counts only if it is newer than the run's proposal (found live on 16 Dec, see 0b; PR #18) | [THREAT_MODEL.md](THREAT_MODEL.md) T30 |
| Workflow version ddra-11 (step 5, PR #42): per-repository settings, per-account daily caps, an allowlist in every mode, a cap check on every model-call attempt, edited approvals never count | [SETTINGS.md](SETTINGS.md), `src/ddra/core/repo_settings_file.py`, `tests/integration/test_spend_scopes.py` |
| Workflow version ddra-10: the release-notes edge-input gate called as a recorded step after verification; its state in the evidence card, evidence only (item 2) | `src/ddra/workflows/edge_steps.py`, `tests/unit/auto_rule/test_edge_inputs_route.py` |
| Live checks of Issues read and the activity-log check, 16 Dec 2026, $0 (0b) | `scripts/live_checks_bc.sh`, `results/live/live-checks-bc-20261216T192747Z.json` |
| Live check of the webhook catch-up after a lost delivery, 16 Dec 2026, $0 (0b): the lost comment stored 49 s after it was posted; a head that came both ways started one run | `results/live/webhook-catchup-2026-12-16.json` |
| The 16 Dec 2026 EC2 runs, recorded with what evidence remains (PR #51): four runs started by hand with `ddra-live`; one pushed on an old approval (the bug PR #18 fixed); no container inspected for `runsc`. Weaker than a planned run | `results/live/ec2-real-app-2026-12-16.json`, [LINUX.md](LINUX.md#what-was-tested) |
| Fixes from the 17 Dec 2026 review: shadow ledger lines ASCII and checked before publish, SHADOW.md says patches are public before grading (PR #40); workflows stop after 20 recoveries, `ANTHROPIC_BASE_URL` ignored (PR #41); a notice on the PR when the reaper ends a run (PR #44); prune keeps DBOS workflows unless exported (PR #53); an allowlist in every mode, a required daily cap and a cap check on every model-call attempt (PR #42); helper containers under the sandbox runtime (step 4) | `src/ddra/shadow/ledger.py`, `src/ddra/workflows/recovery_limit.py`, `src/ddra/workflows/notice_workflow.py`, `src/ddra/admin/dbos_export.py`, `src/ddra/storage/replay_check.py` |
| Scenario 13 live: an old approval after the owner resets the head; the new run posted its own proposal and pushed nothing. PASS, all 18 checks, $0, one run on a Mac with runc | [RESULTS-e2e-stale-approval.md](RESULTS-e2e-stale-approval.md) |
| Nightly kill matrix in the public repo (0c): each night's summary on the `nightly-results` branch since 17 Dec 2026, shown on the results page. The README and the "Crash tests" table still quote the committed local run | `.github/workflows/nightly-kill-matrix.yml`, `src/ddra/bench/site/nightly.py` |
| Step 3, operations basics: one instance per database, `/healthz` and `/metrics`, numbered migrations with adoption of an older database, prune with a 90-day default (PRs #36, #37, #38, #53) | `src/ddra/app/instance_lock.py`, `src/ddra/app/ops_routes.py`, `src/ddra/storage/migrate.py`, `src/ddra/storage/prune.py`, [OPERATIONS.md](OPERATIONS.md) |
| Step 4, packaged deployment (PR #43): a service image (399 MB) and compose stack, secrets as files, backups that survive `down -v`, a start with the sandbox engine down; the sandbox on a separate Docker host over mutual TLS, helpers under the sandbox runtime; `ddra-alert` on Linux with an opt-in dead-man ping. Review items fixed before merge: the engine-down start wait, runbook commands that name the compose profile, the certificate-expiry alert | `deploy/image/Dockerfile`, `deploy/compose/`, `deploy/remote-sandbox/`, `src/ddra/sandbox/docker_endpoint.py`, `src/ddra/alert/`, [REMOTE-SANDBOX.md](REMOTE-SANDBOX.md) |
| Two-host EC2 run, 20 Dec 2026: the five planned checks passed, plus one real repair with a restore and an engine outage; the alpine helpers seen under `runsc` (check 3); the audit's proxy rule fixed (PR #63) | [PLAN-step4-ec2.md](PLAN-step4-ec2.md), `results/live/ec2-two-host-2026-12-20.json` |
| Step 5 review items fixed before merge (PR #42): edited or hidden approvals never count and approvers match by user id; a GitHub outage at publish only reconciles, for 24 h; successors check the allowlist; caps keyed by the installing account; the approval rules tested with fixture users | `tests/unit/approval/test_approver_roles.py`, `tests/integration/test_spend_scopes.py`, `tests/integration/test_upgrade_version.py` |
| Admission limits (PR #70): at most `DDRA_MAX_ACTIVE_RUNS` runs from the inbox start work at once, at most `DDRA_MAX_CONCURRENT_INSTALLS` installs, and a used-up Docker network pool waited out; migration `0003_admission`, still `ddra-11`. The 50-PR burst rerun on the Mac with the limits | [OPERATIONS.md](OPERATIONS.md#load-limits), [RESULTS-burst-1.md](RESULTS-burst-1.md#after-the-limits-20-dec-2026) |
| Off-host backup copies, opt-in (`DDRA_BACKUP_COPY_TO`, PR #71): after each backup the dump is encrypted and authenticated with a key file (AES-256-GCM), copied to an S3 bucket (built-in client) or through a `SOURCE DESTINATION` command, read back and compared; the result is recorded, shown in `/healthz` and `/metrics`, and alerted on after 36 hours. A copy is restored only after its integrity check passes. Mac, systemd and compose. Tested with unit tests, a local S3-compatible server (versitygw) and `cp`, and the compose `backup-copy` job on a Mac; not on AWS S3, B2 or R2, nor by a timer on a Linux host. Old copies are left to the bucket's lifecycle rules | `src/ddra/offhost/`, `tests/unit/offhost/`, `tests/integration/test_offhost_e2e.py`, `scripts/offhost_e2e.sh`, [OPERATIONS.md](OPERATIONS.md#off-host-backup-copies), [THREAT_MODEL.md](THREAT_MODEL.md) T33 |
| `ddra-live` reads the repo settings and refuses an unlisted repo (PR #72) | `src/ddra/live/run_pr.py`, [RUNBOOK.md](RUNBOOK.md#start-a-run-by-hand-with-ddra-live) |
| Paid benchmark runs refuse uncommitted code; the README row "Correct human fixes the gates stop" (PR #73, ideas 2 and 3) | `src/ddra/bench/provenance.py`, `tests/unit/test_dirty_guard.py`, `src/ddra/bench/site/headline.py` |
| The README's wrong-patch, human-fix and cost rows from clean reruns at tag v0.3.0 (PRs #83, #85, idea 1); the 8 false accepts of those runs annotated (PR #84) | [EVALUATION.md](EVALUATION.md#the-clean-rerun-at-v030), `src/ddra/bench/site/clean.py`, `results/false-accepts.json` |
| `ddra-admin runs retry` (PRs #79, #86, idea 14): a new waiting run for each PR an outage ended, under the service's own rules; runs an outage ended no longer count toward the 3 runs per head | `src/ddra/admin/retry_create.py`, `src/ddra/storage/head_runs.py`, [RUNBOOK.md](RUNBOOK.md#restart-the-runs-an-outage-ended-ddra-admin-runs-retry) |
| `ddra-admin doctor owner/repo` (PRs #80, #86, idea 13): read-only, one line per check, each refusal reason mapped to a line | `src/ddra/admin/doctor/`, [OPERATIONS.md](OPERATIONS.md#why-does-a-repo-get-no-run) |
| Migration `0004_repo_case` (PR #81): one active run per PR in any letter case, two `audit_events` indexes; it refuses on a case clash and needs the service stopped | `src/ddra/storage/migrations/0004_repo_case.sql`, `tests/integration/test_migrate_repo_case.py`, [UPGRADING.md](UPGRADING.md#from-v030-to-v040) |
| A renamed repo is skipped, not the whole poll pass; the stuck-run check reads DBOS's steps by primary key (PR #82) | `src/ddra/github/errors.py` (`MovedError`), `src/ddra/app/poller.py`, `src/ddra/mac/report.py` |
| The upgrade test from the last release, in CI (idea 17) | `tests/upgrade`, [RELEASES.md](RELEASES.md#the-upgrade-test-in-ci) |
| `CITATION.cff` (PR #84, idea 4) and the `upgrade-notes` CI job (PRs #84, #86, idea 17) | [CITATION.cff](../CITATION.cff), `scripts/upgrade_notes.py`, [RELEASES.md](RELEASES.md#upgrade-notes-in-ci) |

## In progress

- v0.8.1 came out on 24 Dec 2026, v0.8.0, v0.7.0, v0.6.1 and v0.6.0 came out on 23 Dec 2026, v0.5.0 and v0.4.0 on 22 Dec 2026, v0.3.0 on 20 Dec 2026. What each holds: [RELEASES.md](RELEASES.md). Still
  `ddra-11`.
- Waits for people: the blind test of the human approver (idea 7).
- Waits for the owner's decision: the npm write rule
  ([the options](EVALUATION.md#what-the-npm-write-rule-blocks)) and Poetry (idea 12).
- Not shown live yet: a revoked App key and the GitHub contact alert, a PR branch deleted during our push, the hourly
  retry of a refused status check, any upgrade between releases on a real host, a real PR by a listed bot (idea 6), the status check
  after green CI (idea 15), a case-only repo rename on GitHub, an App-token request on a renamed repo, and the Linux and
  compose forms of `runs retry`.

## What still stands between this and other operators

Checked on 17 Dec 2026, updated on 20 Dec 2026. The core design (approval bound to the patch hash, checks outside the model, the
write ledger) held up under review. These are the gaps, with what closes each.

| Gap | What closes it | Planned |
|---|---|---|
| Run once in the setup others would use (compose, a separate sandbox host, gVisor), on 20 Dec 2026, for one real repair; never for weeks | 4 weeks of continuous uptime there, with the alert and backup timers running | Partly |
| No repair yet of a real PR that was not prepared for it; in shadow mode only 3 of 11 cases reached the model | The shadow ledger fix and the install failures that were the sandbox's own (both done), then weeks to months of nightly runs (step 6) | Yes |
| No repository outside the author's own has had a repair pushed | One outside repository, with its maintainer's consent | No |
| No operator other than the author has run it | An outside operator installs it from the docs alone and reports back | No |
| Upgrades end work in progress | A comment when a run is retired (done, PR #44); [runs that finish across an upgrade](#runs-that-finish-across-an-upgrade-about-one-to-two-weeks) | Comment done; the rest written up, not scheduled |
| Alerts and backups live on the host they watch | A dead-man ping to an outside URL (built in step 4, opt-in, not yet run on a real host); off-host backup copies (built, PR #71, opt-in: encrypted, read back, alerted when stale; tested against a local S3-compatible server, not a cloud bucket or a real host's timer) | Partly |
| Load was measured once, on a Mac at $0 ([RESULTS-burst-1.md](RESULTS-burst-1.md)); one check at a time by default | Built (PR #70): an active-run limit (`DDRA_MAX_ACTIVE_RUNS`), an install limit (`DDRA_MAX_CONCURRENT_INSTALLS`), and a wait and retry when Docker runs out of networks ([OPERATIONS.md](OPERATIONS.md#load-limits)); measured on the Mac. Not done: a per-repo share; successor runs (after a head moved) and `ddra-live` runs still start at once, past the limit, and successors go through the admission only at the next workflow version bump; a load test on Linux or the two-host setup | Partly |
| The recovery path (`ddra-live`) skipped the repo settings | Fixed in v0.3.0 (PR #72): `ddra-live` loads the repo settings and refuses an unlisted repo; `runs retry` (idea 14, PR #79) restarts the runs an outage ended under the service's own settings | Fixed; `runs retry` done in v0.4.0 |
| Everything is shared: one App key, one Anthropic key, one sandbox host, one check slot | Per-tenant API keys or workspaces, per-tenant sandbox hosts, fairness for the check slot | No; not a 1.0 criterion |
| Code leaves through Anthropic's public API only; only public package registries are reachable | A Bedrock or Vertex option; private registries through the egress proxy | No; not a 1.0 criterion |

The rows describe main. The headline numbers now come from clean runs at tag v0.3.0 (idea 1, done). What 1.0
needs: [RELEASES.md](RELEASES.md#what-10-means).

## Next

Open items from before the idea review. Their order: `auto` behind a stronger rule, the npm outcome check, then
evidence that can carry a rate (items 0 to 0b). They matter even with a single operator. Done parts are in the
Done table above.

### `auto` behind pristine test files and a canary, after adversarial review
`auto` is off for every ecosystem: a test file can forge the per-test results
([THREAT_MODEL.md](THREAT_MODEL.md#auto-is-off)). It comes back only behind a stronger rule.
Built, and off by default (`DDRA_AUTO_RULE=off`; it needs `DDRA_PUSH_POLICY=auto` too):
- Done: the run that decides the route uses the test files from the PR head, not the patched ones. A patch goes to
  a person when it touches a test path, a file the base run collected a test from (`tests.py`, doctests in
  source), a doctest, or a pytest plugin module the head names. A test the patch adds elsewhere shows up as a new
  test id and goes to a person too.
- Done: a harness canary test that must fail is added to that run; if the report shows it passed, or it is missing,
  the run goes to a person. Python with pytest only.
- Done: forgery tries from test files, `conftest.py`, config, plugin modules, collected source files and doctests,
  source files, tamper then restore and `atexit`, each with a test
  ([THREAT_MODEL.md](THREAT_MODEL.md#the-auto-rule-off)).
- Known limit: source code that changes only the target test and spares the canary passes the rule. Pinned in
  `tests/unit/auto_rule/test_known_limits.py`.
- Left: see [step 7](#7-auto-back-on-behind-the-evidence-about-a-week-after-step-6).

### 0. Per-test outcome check for npm
The biggest safety gap. Python compares each test's result on base, head and head + patch, so a skipped or weakened
test is caught however it is spelled. npm has only text rules, and the reviews kept finding spellings that get past
them.
- Read per-test results from the runner's own report (jest and vitest JSON, mocha and node:test reporters) and
  compare base, head and patched the way the Python path does (`src/ddra/verification/outcomes.py`).
- Rule: a test that existed and ran before must still exist and run after, unless the patch is explicitly flagged
  for it.
- The text rules stay, as warnings; they stop being the only guard.
- Its results are evidence and warnings for the approver. It does not turn `auto` on: test files were shown to
  forge it too (worker result messages; tamper-then-restore), so `auto` waits for the rule above.
- Done: built and wired in, evidence only (PR #21, Done table).
- Left: measure it on a new hold-out set registered before any run (0a); the 5 hold-out cases of run 1 were
  measured against the old gates.

### 0a. Held-out cases for the changed gates
The narrowed importer rule and `expected_value_changed` were written after seeing the cases they are measured on,
so the "today" numbers are in-sample. A paid run on real cases these rules have not seen, with predictions
committed first, is the test. Hold-out run 1 (5 cases, Dec 2026) did not test it: only 1 of its cases has hidden
tests, and that one is a silent break ([EVALUATION.md](EVALUATION.md#hold-out-run-1-against-the-predictions)). Next:
hold-out cases whose human fix changed tests, so a wrong patch can be seen.
- A case counts only if its hidden test set is non-empty; cases without one stay labelled apart (as the 13 are now).
- Hold-out cases are never used to tune a gate, so the "now" figures are not in-sample.
- Mining round 2 found no new cases: 2,024 PRs screened, 6 picked, 1 with test changes, 0 valid.
- Shadow mode on new public Dependabot PRs: see step 6.
- More real cases with hidden tests, so a rate can be stated beyond the 17 gradeable cases and one model.

### 0b. Checks still to run live
Confirm against a real GitHub App: Issues read still delivers the approval comment, the activity-log check, and the webhook
catch-up after a lost delivery. Issues read and the activity-log check are done live; the catch-up is in part
live.
- Every crash and approval test so far ran against the fake GitHub. A small scripted run against a scratch repo
  covers the findings that depend on real API behaviour. The runs done live are in the Done table.
- Still to do: a lost `opened` or `synchronize` (it needs a new bot head, which no cheap action produces).

### 1. Verification evidence card
Built: each proposal has a card of the checks that ran outside the model (`src/ddra/approval/evidence_card.py`).
Each check has one state: PASSED, FAILED, NOT RUN or INCONCLUSIVE.
- Repair verification (base, head and head + patch test runs, the per-test comparison, the test runner check, the
  integrity, scope and risk rules, the release-notes edge inputs since ddra-10) is shown apart from publishing safety (PR head unchanged, approval of the hash,
  the approver's write access, the read again before the push).
- Every state and number comes from the run's recorded step outputs, so a replay builds the same card. No
  repository text goes in.
- No confidence percentage: the benchmark is too small to calibrate one. The card says it lists executed checks
  and is not a probability that the patch is correct.
- Still to do: the publishing rows are NOT RUN on the proposal, because those checks run after it. The outcome edit
  does not update the card yet. Not yet seen on a live proposal.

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

Built (`src/ddra/release_notes/`, tests in `tests/unit/release_notes/`):
- The notes are input from the package's publisher, so they are cleaned by fixed rules before anything uses them.
  The model now reads every changelog file through the same rules ([THREAT_MODEL.md](THREAT_MODEL.md) T31). The
  rules are narrow, so code and ordinary text the repair needs come out unchanged.
- Inputs are calls written in code in the notes for the bumped range, with literal arguments only, to a name the
  patch uses. No model writes them. The probe passes the arguments as JSON and looks names up as properties, so
  nothing from the notes runs as code.
- Each input is PASS, FAIL or INCONCLUSIVE, with its source, input, expected result and its source, actual result
  and reason. npm and yarn only.

- Called by the workflow since ddra-10: one recorded step after verification (`src/ddra/workflows/edge_steps.py`).
  Its state and reason are a row in the evidence card. It never changes the route under `approve_first`; under
  `auto` with the rule on, FAILED or INCONCLUSIVE sends the run to a person. An error in it, or a lost snapshot,
  gives INCONCLUSIVE and never ends the run. In a grouped PR only the bump the run repairs is checked. The new version writes the notes and prints the results, so a PASS never replaces the
  approval ([THREAT_MODEL.md](THREAT_MODEL.md), known limitation 13).

Still to do:
- Run it in Docker on real cases and on a live PR, and the before and after comparison on the same cases. The
  wiring is tested with the sandbox stubbed only.
- Inputs that go through the project's own functions. Today they call the dependency directly, so they test what
  the patch relies on, not the patch's code.
- Python packages, and notes from GitHub releases (the reader for API text is built, nothing fetches it yet).

## Then: ready for other operators (decided 17 Dec 2026)

The owner decided to take on what other operators would need. Steps 3, 4 and 5 are merged (Done table). Each step
is its own pull request with two independent reviews, and its own problem statement, acceptance criteria and
failed state, as above. Sizes are planning numbers, not commitments.

Still open from step 4:
- The host-install timers (`deploy/linux/systemd`: alerts, backup, prune) pass `systemd-analyze verify` but have
  not run on a Linux host. Of the compose timers, the alert timer ran on the EC2 service host (check 5); the
  backup job ran by hand, and the prune timer did not run
  ([ec2-two-host-2026-12-20.json](../results/live/ec2-two-host-2026-12-20.json)).

### 5. Isolation between repositories and installations
Merged (PR #42, Done table). Still open:
- Open: fairness between installations. One installation with many PRs can hold the check slot others wait for;
  their spend stays apart, their waiting does not ([SETTINGS.md](SETTINGS.md#fairness-between-installations)).
- Open: e2e scenario 06 on real GitHub. It needs, from the owner, a second real GitHub account that has read access
  (or none) on `ivgenich/ddra-scratch-pytest`, and a token of that account in a file named by
  `DDRA_E2E_SECOND_TOKEN_FILE`, used for the one comment it posts. Until then scenario 06 is SKIPPED
  ([PREDICTIONS-e2e-matrix.md](PREDICTIONS-e2e-matrix.md), scenario 6). A reviewer who is not the owner, live,
  would need the same account given write access (not admin) and a play of its own; the matrix has none yet.

### 6. A measured repair rate (weeks to months of nightly runs)
- Shadow mode collects new cases every night, within the owner's caps, and grades them as upstream fixes merge.
  Grading waits for a person to fix the same PR, and many failing bot PRs are never fixed that way, so a rate
  with a useful interval (50 or more graded cases) is weeks to months away, not one or two weeks. A paid shadow
  run on 17 Dec 2026 (run 49987789927) attempted 11 cases: 0 graded, 5 could not install.
- Done on 20 Dec 2026, at $0 (sandbox install only, no model call): the 5 install failures of run 49987789927.
  3 were ours and all 3 install now: two needed the repo's `legacy-peer-deps` (fixed on 17 Dec), and one was the
  yarn pin check on npm's bundled packages, which also refused the files yarn adds when it unpacks a pinned copy
  on top of a bundled one (fixed now, with the rule kept exact). 2 were the PR's own: a lockfile npm 10 rejects,
  which the project's own CI (npm 10) rejects too, and a tarball host the proxy blocks. npm 10 against npm 11
  lockfiles is real, but the sandbox keeps the npm of the repo's node major: npm 11 would hide such a PR's break.
  The 18 Dec run's 2 failures: the same hiero break, and one whose error was hidden by Docker's pull progress
  (`docker run --quiet` now) ([SHADOW.md](SHADOW.md)).
- More cases with hidden tests, so a rate can carry a denominator and an interval.
- The case cap may need to rise: since the per-call reservation, a request over about 33,300 tokens cannot start
  under the $0.50 default, and after $0.10 spent, one over about 14,300 cannot. In the two nightly runs with the
  reservation (18 and 19 Dec, 14 cases) no case ended `BUDGET_EXCEEDED`; the most one case spent was $0.0728.
  The owner sets the cap (`DDRA_SHADOW_CASE_USD`) ([SHADOW.md](SHADOW.md)).
- No rate is stated before there are enough graded cases to state it with its interval.

### 7. `auto` back on, behind the evidence (about a week, after step 6)
- A canary for unittest and for the npm runners.
- A check of test results made outside the process that runs the patched code (the pinned known limit in
  `tests/unit/auto_rule/test_known_limits.py`).
- One more adversarial review round, then the owner's decision, on the scratch repositories only at the start.

### Runs that finish across an upgrade (about one to two weeks)
- Problem: a new workflow version ends every run in flight, including runs waiting for an approval. Since PR #44
  each such PR is told, but the run is lost: the maintainer must push a new commit or close and reopen the PR.
- Done when: a run waiting for an approval, CI or a review under the old version finishes under the new one
  after an upgrade that changes `APPLICATION_VERSION`, with no second proposal and no second push. The approach is
  not chosen yet.
- Measure: in an upgrade test with runs in every waiting state, none ends `workflow_version_retired`; then once on
  a real host.
- Failed: a run is lost, posts twice, or pushes on an approval of a different patch.
- Tests: `tests/integration/test_upgrade_version.py` extended to each waiting state, plus a kill during the upgrade.
- Security: the approval must stay bound to the patch hash across the versions.

## From the idea review of 20 Dec 2026

Four reviewers (two proposed, two tried to refute) produced the ideas below, numbered "Idea 1" to "Idea 18" so
they do not clash with the items and steps above. Each fact was checked against the repo before it was written
here; the file is named next to it.

Which release takes which ([RELEASES.md](RELEASES.md)):
- Done in v0.3.0: ideas 2 and 3 (#73), and the `ddra-live` part of idea 14 (#72).
- v0.4.0: ideas 1 (#83), 13 (#80), 14 (#79), 4 (#84), 5 (#87) and the CI check of idea 17 (#84) are done.
  Also done: the `audit_events` indexes and a `lower(repo)` one-run-per-PR index (migration
  `0004_repo_case`, #81), the poller on a 301 for a renamed repo and a faster `report.stuck_runs` (#82).
- v0.5.0: ideas 6 (#92), 8 in part (#113), 12 (#98, #99, #113), 15 (#95), 16 (#94) and the upgrade test of idea 17 (#91).
- v0.6.0: none of the ideas; fixes and operator tools from a review of the whole project (#118, #119, #120).
- v0.6.1: none of the ideas; two fixes, for restarts and for the stop in a container (#124).
- v0.7.0: none of the ideas; secrets kept from the model, unknown settings refused, the approver in the audit trail
  (#126, #127), and a page on data (#128).
- v0.8.0: idea 9 (#131, #132), and fixes for outages, budgets, metrics and data (#130).
- v0.8.1: none of the ideas; fixes for `ddra-live` and the log, from a run on a Linux server (#134).
- Later or research: ideas 7 (moved from v0.5.0: no participants yet), 10, 11, 18.

Sizes are planning numbers. Any paid run needs the owner's OK and a cap the owner sets.
Each idea lists: the problem, done when (acceptance), the measure of success, failed or inconclusive, tests, and
security.

### Quick wins

**Idea 1. Re-run the headline numbers in CI from a tagged commit (about two days, plus a paid run).**
- Problem: "10 of 30 accepted patches were wrong" comes from Sonnet runs 2 to 4, all on uncommitted code
  (`git:72efad4-dirty`, `git:90bd38f-dirty`, `git:258ee47-dirty`; [EVALUATION.md](EVALUATION.md#proof-full-generated), "Why a human
  approves patches"; README proof block: "The runs used uncommitted code"). Paid calls already run in Actions:
  `nightly-shadow.yml` does it when the variable `DDRA_SHADOW_PAID` is "1" and its secret is set.
- Done when: a manual workflow runs `ddra-bench run --suite real` from a tag, commits the records, and every record's
  `code_version` is that tag with no `-dirty`.
- Measure: the README row cites the new run; the old runs stay committed and labelled.
- Failed or inconclusive: the run stops at its cap, or a case cannot install; it is reported as such, never mixed with
  the old runs.
- Tests: the workflow refuses to run with no cap; a site test fails if the headline cites a `-dirty` run.
- Security: the API key is a repo secret used by one job; the job runs on `workflow_dispatch` only. Owner: the OK and
  the cap. Runs 2 to 4 cost $3.94 for 3 x 30 cases ([EVALUATION.md](EVALUATION.md#the-real-depbench-cases)).
- Status: done for the numbers. The human-fix run and three claude-sonnet-5-5 runs ran from tag v0.3.0, for
  $2.5238; every record says `code_version` `git:v0.3.0`, and the README rows cite them
  ([EVALUATION.md](EVALUATION.md#the-clean-rerun-at-v030)). The old runs stay committed and labelled. Not built: the
  manual workflow in Actions; the rerun ran on the author's machine. The 8 false accepts of these runs are
  annotated in `results/false-accepts.json`, so the per-case page gives each one's kind. The site test is
  `test_headline_rows_cite_no_uncommitted_run` in `tests/unit/site/test_headline.py`: it fails if a committed
  record behind the wrong-patch, human-fix or cost row names any code version but `git:v0.3.0`, a `-dirty` one
  included. `ddra-bench site` itself does not refuse a `-dirty` record; it labels it ("The runs used uncommitted
  code").

**Idea 2. Paid runs refuse uncommitted code (hours). Done in v0.3.0 (#73).**
- Problem: `code_version()` records `git describe --dirty`, but nothing stops a paid run on a dirty tree
  (`src/ddra/bench/provenance.py`).
- Done when: `ddra-bench run` with a paid agent exits before any call if the version ends in `-dirty`, unless
  `--allow-dirty`; that flag is written into every record.
- Measure: no new paid record has `-dirty` without `allow_dirty: true`.
- Failed: a paid run starts on a dirty tree without the flag.
- Tests: dirty tree refused; flag stamped; scripted agents (`reference`, `shallow`) not affected.
- Security: none beyond honest records.
- Built (#73): `ddra-bench run` and `ddra-bench injection` with a `claude-*` agent, `ddra-bench shadow repair` when
  paid, and the live e2e matrix with a real-model scenario refuse uncommitted code before any model call.
  Untracked files under `src/`, `scripts/` and `benchmarks/` count. `--allow-dirty` runs anyway, prints a banner,
  and stamps `dirty_diff` (a hash of the changes) into each record. `ddra-serve` and `ddra-live` are not checked:
  they write no benchmark record.

**Idea 3. The false-reject rate next to the false-accept rate in the README (about a day). Done in v0.3.0 (#73).**
- Problem: the README proof block shows wrong patches accepted, not correct fixes stopped. The block is generated
  (`src/ddra/bench/site/headline.py`, `headline_rows`), so the change goes in the generator, not the README.
- Correction to the review: "gates wrongly block 18 of 25 correct human fixes" is the gates of `git:c26c97d-dirty`
  with the visible tests: they accepted 7 of 25, and 10 of the 18 stops came from old visible tests. Today's static
  gates stop 4 of 25, in-sample ([EVALUATION.md](EVALUATION.md#proof-full-generated), "Correct patches the gates stop" and
  "The same patches under today's gates"). The row shows both, each with its scope.
- Done when: `ddra-bench site --readme` writes the row; `--check-readme` passes in CI.
- Failed: the row lacks its denominator, its interval or the in-sample note.
- Tests: `tests/unit/site/test_headline.py` for the row, its numbers and the banned words.
- Security: none.
- Built (#73): the README row "Correct human fixes the gates stop", next to the wrong-patches row, generated from
  the committed data: 18 of 25 stopped with the gates at `c26c97d-dirty` (10 by old visible tests, 8 by static
  gates); today's static gates stop 4 of 25, in-sample. The generator raises a site error if the two case sets
  differ.
- Left: the row has no interval; the intervals are in EVALUATION.md. By the "Failed" rule above this is not done
  yet. Adding them to the row is a small follow-up; it is not in v0.4.0.

**Idea 4. CITATION.cff and a Zenodo DOI per release (hours). File done in v0.4.0; the DOI is the owner's switch.**
- Problem: there is no `CITATION.cff`, so the work cannot be cited by version.
- Done when: `CITATION.cff` is in the repo and a release gets a DOI.
- Measure: GitHub shows "Cite this repository"; the DOI resolves to the release.
- Failed: the file does not validate, or no DOI appears after a release.
- Tests: a check that the file parses and its version matches `pyproject.toml`.
- Security: none. Owner: switching the repo on in Zenodo.
- Status: `CITATION.cff` is in the repo (0.3.0, now 0.4.0) and validates with `uvx cffconvert --validate`;
  `tests/unit/test_citation.py` checks its version and license against `pyproject.toml`. No DOI until the owner
  switches the repo on in Zenodo.

**Idea 5. A signed image on GHCR with build provenance (about two days).**
- Problem: no image is published; compose uses `${DDRA_IMAGE:-ddra:local}`, so each operator builds it
  (`deploy/compose/compose.yaml`). No workflow pushes or signs an image.
- Done when: a tag builds `deploy/image/Dockerfile`, pushes it to GHCR by digest, and attaches a provenance
  attestation; the compose README says how to verify it.
- Measure: `gh attestation verify` passes on the published digest.
- Failed: the build is not repeatable from the tag, or the attestation does not verify.
- Tests: the workflow runs on a test tag; compose starts from the pulled digest.
- Security: the workflow gets `packages: write` and `id-token: write` only on tags. The package is public.
- Status: done ([image.yml](../.github/workflows/image.yml)); it ran on the v0.4.0 tag on 22 Dec 2026.
  It signs the image digest with keyless cosign, and BuildKit adds the provenance attestation and an SBOM to the
  image index. The check is `cosign verify` (deploy/compose/README.md "The published image"), not
  `gh attestation verify`: a GitHub attestation needs `attestations: write`, which the job does not get. Not yet
  shown: compose started from the pulled digest.

**Idea 6. Repos name their own update bots (about two days). Done in v0.5.0 (#92); not shown live.**
- Problem: only `dependabot[bot]` and `renovate[bot]` were accepted, fixed in code.
- Built: `extra_update_bots` per repo in the settings file, and one author rule for every path
  ([SETTINGS.md](SETTINGS.md#update-bots)). Shown with tests against Postgres and the fake GitHub. Not shown: a real PR
  by a listed bot on GitHub, by webhook or by poll.
- Done when: the operator's settings file (`DDRA_REPO_SETTINGS`) can list more bot logins per repo.
- Measure: a PR by a listed bot starts a run; a PR by anyone else is refused as today.
- Failed: a human author passes as a bot.
- Tests: a listed name without `[bot]` refused at load; a login that matches but whose user type is not `Bot`
  refused; a list in a file inside the repo ignored.
- Security: the list comes only from the operator's root-owned file, never from the repo. Entries must end in
  `[bot]`, and the payload's user type must be `Bot`, so a human login cannot be listed as a bot.

### Research

**Idea 7. Measure the human approver (weeks, needs people). Not started; moved out of v0.5.0 on 22 Dec 2026.**
- Problem: safety rests on a person approving each patch, and no one has measured how well people tell right from
  wrong patches with the evidence card.
- Done when: a blind study is pre-registered and run. Material: the accepted patches on the 17 graded cases from
  idea 1's clean-tag rerun, not the `-dirty` runs (25 accepted, 8 of them wrong, from 4 cases,
  [EVALUATION.md](EVALUATION.md#the-clean-rerun-at-v030)).
- Who: developers who review dependency PRs, recruited by the owner. How many: set in the pre-registration, with
  the reason, before anyone is asked; no number is assumed here.
- Consent: written; says what is recorded (decision, time, short reason), that names are not published, and that
  anyone may stop at any time.
- Blinding: the participant does not know which patches are wrong or how many; cards are built from the recorded
  runs, hidden-test results left out, in a random order fixed in advance; the person who scores sees only ids.
- Measure: wrong patches approved and right patches rejected, each with its denominator and interval, per person
  and pooled.
- Inconclusive: too few people or too few wrong-patch cases for an interval that says anything; then counts only.
- Tests: the card builder leaves out the grade; the order file is committed before the sessions.
- Security: no repository secrets on the cards; results kept without names. Owner: recruiting and consent.

**Idea 8. Compare models on the 17 graded cases, case by case (days, plus paid runs). Partly done.**
- Status: one run of Sonnet 5.6 beside Sonnet 5.5, 22 Dec 2026
  ([EVALUATION.md](EVALUATION.md#three-sonnet-runs-for-v050)). No Opus or Haiku run.
- Problem: real cases ran on Sonnet 5.5, and once on Sonnet 5.6. Haiku 5.5 ran on the injection suite only
  (`results/injection-haiku-5-5-run*`); Opus 5.5 is priced (`src/ddra/pricing/anthropic-2026-12-13.json`) but
  never ran.
- Done when: Opus and Haiku runs, from a tag (idea 1), with per-case tables next to Sonnet's.
- Measure: per case, accepted and wrong; no ranking, since 17 cases are too few.
- Failed or inconclusive: a run stops at its cap; it is reported per case.
- Tests: the site shows per-case rows for each model from committed records.
- Security: none new. Owner: the OK and the cap for each paid run.

**Idea 9. A signed approval attestation on each push (about a week).**
- Problem: the approval of the patch hash is in the database and the PR comments, not in a record others can check.
- Done when: each push carries an in-toto statement (patch hash, approver id, run id, the evidence card's hash),
  signed and published.
- Measure: an outside tool verifies the signature and the hash against the pushed commit.
- Failed: a push without an attestation, or one that does not verify.
- Tests: tamper with each field and the check fails.
- Security: a self-hosted service has no ambient identity for keyless signing, so a key must be held and rotated;
  that key becomes a new secret to protect.
- Status: built, off by default (`DDRA_ATTEST_KEY_PATH`, [ATTESTATION.md](ATTESTATION.md)). Not published anywhere by ddra: the
  operator gives out the records. A push that lacks what a record needs gets none, and the reason is said. securesystemslib
  1.6.0 verified the signature of one record made with test data. A record of a live push on a scratch pull request is in `results/live/` (#132).

**Idea 10. "Bring your own agent" (`--agent cmd:<path>`) (days).**
- Problem: `--agent` takes the two scripted agents and named Claude models only (`src/ddra/bench/run_cli.py`).
- Done when: an outside program can propose the patch and the same gates grade it.
- Measure: the reference agent wrapped as a command gives the same records as `--agent reference`.
- Failed: the outside program can change what the gates see.
- Tests: the wrapped reference agent; a program that writes outside its tree is refused.
- Security: the program is untrusted code, so it runs in the sandbox, never on the host. No public leaderboard:
  17 graded cases are too few to rank.

**Idea 11. A standalone report-only `ddra-verify` (days).**
- Problem: the gates run only inside the service and the benchmark.
- Done when: `ddra-verify` runs the gates on a given patch and prints the evidence card; it never writes to GitHub.
- Measure: the same findings as the benchmark on the committed records.
- Failed: a finding differs from the benchmark's on the same patch.
- Tests: parity on the committed records.
- Security: same sandbox as the service. No GitHub Action until fewer correct fixes are stopped: today's static gates
  stop 4 of 25 human fixes, in-sample ([EVALUATION.md](EVALUATION.md#proof-full-generated)).

**Idea 12. Real Python cases and a paid run (weeks).**
- Problem: there was no real Python case: all 10 DepBench pip tasks are out of scope, so the pytest gates have not
  met a real model's patch ([EVALUATION.md](EVALUATION.md#python-projects-uv-pip)).
- Correction to the review: Poetry support would not by itself add 3 cases. 3 of the 10 are refused for a poetry
  lockfile (`lockfile_unsupported`); support would take them to the next screens (pins, hidden tests, install),
  which they may still fail. Check that at $0 before building a third installer ([DECISIONS.md](DECISIONS.md)).
- Status: 2 real cases pass `ddra-bench cases validate`, out of 18,493 PRs read. tschm/pyhrp 279 passed with the
  service as it was. Its hidden tests add no check to the visible ones. 28 PRs were dropped only for a Poetry lock,
  not run in the sandbox. More picks were lost because the project is not installed (8) or a test package is missing
  (7) than to any other cause. The paid run repaired both cases. The service now writes a project's own name and version for
  `importlib.metadata`; that made 1 of the 8 valid (inverse/cert-host-scraper 334, in-sample).
- Done when: at least one real Python case passes `ddra-bench cases validate`, then a paid run on it.
- Measure: per-case results with hidden tests; no rate from so few cases.
- Failed: no case survives the screens; then this is reported and Poetry is not built.
- Tests: the screen counts are reproduced by `cases validate --suite real/python`.
- Security: a new installer would need the same no-network and `--ignore-scripts` rules. Owner: the paid run.

### Production

**Idea 13. `ddra-admin doctor owner/repo` (days). Done in v0.4.0 (#80, #86).**
- Problem: `ddra-admin` has `migrate` and `prune` only (`src/ddra/admin/cli.py`); an operator cannot ask why a
  repo gets no run.
- Done when: a read-only command reports: installed on the repo, the installation's permissions, on the allowlist,
  lockfile kind supported, push policy and approvers in effect.
- Scope: the per-repo "why no run" check only. Host checks (settings, database, sandbox engine, TLS expiry) stay
  with the start-up refusals, `/healthz` and `ddra-alert`.
- Measure: each refusal reason the service has maps to one doctor line.
- Failed: doctor says ready and the service refuses the repo.
- Tests: one per refusal reason, against the fake GitHub.
- Security: read-only; prints no token or key.

**Idea 14. `ddra-admin runs retry` (days). Done in v0.4.0 (#79, #86).**
- Problem: after an outage the RUNBOOK says to start each failed PR by hand with `ddra-live`
  ([RUNBOOK.md](RUNBOOK.md#start-a-run-by-hand-with-ddra-live)), one PR at a time. Until v0.3.0 `ddra-live` also
  skipped the repo settings; since #72 it reads them and refuses an unlisted repo. What is left is the hand
  restart, and running `ddra-live` with the service's own settings on each host.
- Done when: `runs retry` restarts failed runs from the database under the service's own settings, as the
  service would.
- Measure: a repo taken off the list gets no retry; a capped account stays capped; only listed approvers count.
- Failed: a retry starts a run the service would refuse.
- Tests: those three cases, plus a retry of a run that is still active refused.
- Security: the hole in the recovery path is closed in v0.3.0 (#72): `ddra-live` reads the repo settings and
  refuses an unlisted repo ([RUNBOOK.md](RUNBOOK.md#start-a-run-by-hand-with-ddra-live)). `runs retry` (#79)
  now replaces restarting each PR by hand.

**Idea 15. Status as a GitHub Check on the PR (days). Done in v0.5.0 (#95, #96).**
- Problem: the run's state is in comments only. The App asks for `checks: read` (`src/ddra/live/setup_app.py`).
- Done when: each run writes a check run with its state and a link to the proposal.
- Measure: the check matches the run's state at each step.
- Failed: a stale or wrong check state after a crash.
- Tests: crash between the state change and the check write, then reconcile.
- Security: needs `checks: write`, a new permission every installation must accept. As a required check it blocks
  merging the bot PR until the run ends, so a person who does not want the repair needs a way out.
- Status: built, off by default (`DDRA_STATUS_CHECK`, `src/ddra/status_check/`). A reconciler outside the workflow writes
  the check, with no migration and no new workflow version. The state-by-state, crash and two-process tests run
  on Postgres and a fake GitHub (`tests/integration/test_status_check.py`). The way out is `/ddra reject`, or taking the
  check off the required list ([OPERATIONS.md](OPERATIONS.md#the-status-check)). Run live on a
  scratch PR on 22 Dec 2026 ([RELEASES.md](RELEASES.md)). Not shown: the states after green CI.

**Idea 16. Metrics scraped from another container, and per-gate counters. Done in v0.5.0 (#94).**
- Correction to the review: the service refuses by Host header, not by source address (`src/ddra/app/ops_routes.py`,
  `local_host_only`). The compose alert container already reads `/healthz` from another container by sending
  `Host: 127.0.0.1` (`src/ddra/alert/healthz.py`).
- Problem: a Prometheus scrape sends the service's own name as Host and gets 403. `/metrics` has no per-gate counters
  (`src/ddra/app/metrics.py`).
- Done when: an operator setting lists extra Host names allowed; counters per gate and finding.
- Measure: a scrape from the compose network works; a rebinding Host still gets 403.
- Tests: allowed and refused Host names; the counters against recorded runs.
- Security: the Host check guards against DNS rebinding from a browser; extra names must be exact, never wildcards.
- Status: built. `DDRA_METRICS_HOSTS` opens `/metrics` to exact names, and `/healthz` stays on the loopback names
  (`src/ddra/app/host_check.py`). `ddra_gate_findings_total{code,outcome}` is read from the transitions the workflow
  already records, with no migration and no workflow change (`src/ddra/app/gate_counts.py`). There is no `gate` label:
  the code says which rule fired. A Prometheus 3.17.0 container scraped the service's web app by name over a Docker
  network, and an unlisted name got 403. Not shown: the shipped compose file, a real host, or counts from real PRs.

**Idea 17. Upgrade path between releases (days). Done in CI; no upgrade has been run on a real host.**
- Problem: the v0.2.0 notes list no upgrade steps. Since v0.2.0, main added migrations `0002_isolation` and
  `0003_admission`, made an allowlist and `DDRA_BUDGET_USD_PER_DAY` required at start (`src/ddra/core/config.py`,
  `missing_for_service`), and moved to `ddra-11`, which retires runs in flight. v0.3.0 ships
  [UPGRADING.md](UPGRADING.md), written by hand; nothing checked it then.
- Done when: each release has upgrade notes ([RELEASES.md](RELEASES.md)) and CI upgrades a database made by the
  last release.
- Measure: the upgrade test passes from the last tag's schema.
- Failed: a release needs a step the notes do not list.
- Tests: `tests/upgrade` starts from the last tag; `tests/integration/test_migrate_upgrade.py` starts from the
  schema before numbered migrations.
- Security: the notes say which new settings narrow access, so no one upgrades into an open service.
- Status: CI now fails a PR that adds a migration, changes `APPLICATION_VERSION` or changes a setting operators must
  act on, unless its added lines in UPGRADING.md name each change (`scripts/upgrade_notes.py`,
  [RELEASES.md](RELEASES.md#upgrade-notes-in-ci)). Run on past history, it passes the PR that added `0004_repo_case`
  (#81) and v0.2.0 to v0.3.0, and fails v0.1.0 to v0.2.0, which shipped with no upgrade notes.
- Status of the upgrade test: built (`tests/upgrade`, a CI shard of its own,
  [RELEASES.md](RELEASES.md#the-upgrade-test-in-ci)). The last release's own code makes and fills the database, and
  this tree's code upgrades it. v0.3.0 to v0.4.0 is covered too, with the refusal of `0004_repo_case`. Not covered:
  a real host, the steps written in UPGRADING.md, v0.2.0 to v0.3.0 from a v0.2.0 database, and a release's settings
  changes.

**Idea 18. Monorepos and pnpm, measured before built ($0 to measure).**
- Problem: pnpm is refused (`src/ddra/security/lockfile_kind.py`), and how often that matters is not known.
- Done when: shadow discovery's drop counts (`src/ddra/shadow/discover.py`, `reasons`) and the refusal reasons
  of real runs are summed over the nightly runs.
- Measure: the share of failing bot PRs each refusal costs. Build only what the numbers justify.
- Inconclusive: too few nights to say.
- Tests: the count script over committed ledgers.
- Security: a new package manager would need the same proxy and `--ignore-scripts` rules.

### Dropped

- **A warm-standby server.** Postgres is the single point of failure, not the service: a standby that shares the
  database adds a second instance without removing it. Off-host backup copies (built, PR #71) are the cheaper step.
- **Independent re-labelling of wrong patches.** The false-accept count rests on the hidden tests, not on the
  labels; the labels (7 behavioural mismatch, 3 incorrect patch) only sort the 10 wrong patches
  ([EVALUATION.md](EVALUATION.md#proof-full-generated)), so a second labeller would not change the rate.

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
