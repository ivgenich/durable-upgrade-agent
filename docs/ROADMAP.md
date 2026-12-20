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
| Verification evidence card in each proposal (item 1) | `src/ddra/approval/evidence_card.py`, `tests/unit/approval/test_evidence_card.py` |
| Workflow version ddra-9: under `approve_first`, `expected_value_changed` and `untouched_importer` are a warning in the proposal; fork and non-bot PRs refused at load; no proposal for a PR closed or moved during the repair; call intents before each paid call; the approval read again before the push; the activity-log check on a publish retry; webhook catch-up poll | `src/ddra/verification/warnings.py`, `src/ddra/storage/call_intents.py`, `src/ddra/publish/publisher.py`, `src/ddra/app/main.py` |
| `auto` applies only to runs with a per-test outcome check: npm and yarn runs (and Python repos that run their own test script) still wait for an approval, with a notice in the proposal | `src/ddra/workflows/push_route.py`, `tests/unit/test_push_route.py` |
| `auto` turned off for every ecosystem: an 8-line pytest test file forges the per-test report, pinned as a known bypass; every run waits for an approval, with a notice in the proposal | `src/ddra/workflows/push_route.py`, `tests/unit/test_known_bypass_pytest_report.py` |
| npm per-test check, step 5: the reporters wired into the sandbox runs; evidence for the approver, pass/fail unchanged (item 0, PR #21) | `src/ddra/ecosystems/npm/`, `tests/unit/npm/` |
| An approval counts only for the run's own proposal: a random instance id in the proposal marker, and a review counts only if it is newer than the run's proposal (found live on 16 Dec, see 0b; PR #18) | [THREAT_MODEL.md](THREAT_MODEL.md) T30 |
| Workflow version ddra-11 (step 5, PR #42): per-repository settings, per-account daily caps, an allowlist in every mode, a cap check on every model-call attempt, edited approvals never count | [SETTINGS.md](SETTINGS.md), `src/ddra/core/repo_settings_file.py`, `tests/integration/test_spend_scopes.py` |
| Workflow version ddra-10: the release-notes edge-input gate called as a recorded step after verification; its state in the evidence card, evidence only (item 2) | `src/ddra/workflows/edge_steps.py`, `tests/unit/auto_rule/test_edge_inputs_route.py` |
| Live checks of Issues read and the activity-log check, 16 Dec 2026, $0 (0b) | `scripts/live_checks_bc.sh`, `results/live/live-checks-bc-20261216T192747Z.json` |

## In progress

- v0.2.0 is out (17 Dec 2026): the fixes from the 17 Dec review on main, e2e run 2 and scenario 13 passed.
- Step 4 (packaged deployment, remote sandbox) is merged (PR #43), after a rebase onto v0.2.0 and two more reviews.
  Step 5 (isolation between repositories and installations) is merged (PR #42, 18 Dec 2026), after a rebase
  onto main, two reviews and two rounds of checks on the fixes. Workflow version is now `ddra-11`.
- The packaged stack ran on two EC2 hosts (20 Dec 2026): the five planned checks passed, plus one real repair with
  a restore and an engine outage on the way; the audit's proxy rule was fixed (PR #63). About $0.16 in all
  ([ec2-two-host-2026-12-20.json](../results/live/ec2-two-host-2026-12-20.json)).
- e2e matrix run 2 is done (17 Dec 2026): 10 PASS, 1 PASS-PARTIAL as pre-registered, 1 SKIPPED (no second
  account), on a Mac with runc, for $0.03 ([RESULTS-e2e-matrix-2.md](RESULTS-e2e-matrix-2.md)).

## Now: fixes from the 17 Dec 2026 review

An outside review of main (8c6a69a) and of the step 4 and 5 branches was checked claim by claim against the code
and GitHub. They go ahead of step 4 or 5 merging and ahead of e2e run 2. Sizes are planning numbers.

On main:

- **The shadow ledger can be broken for good.** `shadow/ledger.py` writes U+2028, U+2029 and U+0085 raw and reads
  with `splitlines()`, which splits on them. A check-run name, a PR title or an error text can carry them. The
  repair and grade jobs publish to the public append-only branch even when their ledger check fails, and the
  publish step refuses to change published lines, so a bad line stays until the branch is rewritten by hand. Fix:
  write with `ensure_ascii=True`, read by `\n` only (in `read()` and `check_append_only()`), and check every added
  line before publishing. Size: hours.
- **A version bump strands approvals without a word.** Done (PR #44). The reaper ended a run of an older workflow
  version with `workflow_version_retired`, posted nothing, and left the proposal comment looking open. Now every run
  the reaper ends gets a notice workflow under the current version: it edits the proposal to state the ending and
  the next step (push a new commit, or close and reopen the PR), or posts a hand-over when there was no proposal.
  Once per run, and it survives a crash (`workflows/notice_workflow.py`). Letting old runs finish across an
  upgrade is a larger item (about one to two weeks) and is not planned yet.
- **A crash loop can pay for the same model call again**, up to DBOS's default of 100 recoveries. Every call is
  counted, but a replayed call does not check the cap again (the reservation step is recorded, so it is not re-run).
  Fixed by PR #42 (step 5, merged): a cap check on every attempt. Done meanwhile (PR #41): both workflows now stop after 20
  recoveries (21 runs at most, `workflows/recovery_limit.py`), and the drainer cancels the repair round with its run.
- **Shadow patches are public before the human fix**, while SHADOW.md says the humans never see them. Fix: the
  docs, or hold patches off the public branch until grading. Done (PR #40): SHADOW.md now says the patches are
  public before grading, and the ledger fix above is in the same PR.
- **`ANTHROPIC_BASE_URL` is honoured silently** by the SDK, so a stray or inherited variable can send code and the
  API key elsewhere. Done (PR #41): the client always uses `https://api.anthropic.com` and logs a warning when the
  variable is set.
- **Prune deletes model transcripts without an export.** With `--apply`, DBOS workflow rows go even without
  `--export-audit` (their step outputs hold the model turns); only audit and evidence rows wait for an export.
  Fix: export them too, or keep them. Done (PR #53): without `--export-audit` the DBOS workflows are kept and
  counted. With it, each workflow, its children and their step outputs are written to the export file before DBOS
  deletes them, and a run whose workflows changed during the export is kept (`admin/dbos_export.py`,
  [OPERATIONS.md](OPERATIONS.md#pruning)).
- **Helper containers do not use gVisor.** The containers that copy files into and out of sandbox volumes run
  under runc even with `DDRA_SANDBOX_RUNTIME=runsc`; some run as root with chown rights. Step 4 adds the runtime
  flag; it has not run on real gVisor.
- **Webhook mode has no repository allowlist and the daily cap defaults to none.** Fixed by PR #42 (step 5, merged): an
  allowlist in every mode, and `ddra-serve` refuses to start without `DDRA_BUDGET_USD_PER_DAY`.

Live evidence:

- **A push went out on an old approval on 16 Dec 2026.** On ivgenich/ddra-scratch#2 the bot pushed (0162937) at
  16:20 UTC, after the owner reset the head at 16:13 UTC; the last `/ddra approve` and the last PR review were from
  13 Dec. PR #18 (merged at 17:14 UTC the same day) fixed the code.
  No live run has repeated that case since. e2e run 2 (17 Dec 2026) did not include it. Scenario 13 now does: a
  run pushes on an approval, the owner resets the head, and a new run on a fresh database must post its own
  proposal and push nothing without a new approval. Its rules are in
  [PREDICTIONS-e2e-stale-approval.md](PREDICTIONS-e2e-stale-approval.md). Done (17 Dec 2026): PASS, all 18 checks,
  $0 ([RESULTS-e2e-stale-approval.md](RESULTS-e2e-stale-approval.md)). One run, on a Mac with runc.
- **The 16 Dec EC2 run is not recorded.** Done (17 Dec 2026): what evidence exists is in
  [ec2-real-app-2026-12-16.json](../results/live/ec2-real-app-2026-12-16.json) and in [LINUX.md](LINUX.md#what-was-tested).
  It is weaker than a planned run: the VM and its databases are gone, the runs were started by hand with
  `ddra-live`, and no container was inspected for `runsc` during them. Two of the three pushes or ends used an old
  approval or review (the bug PR #18 fixed). It does not count as the run in the setup others would use.

Step 5 (PR #42) fixed these four items before it merged:
- An approver list that an edited comment could bypass. An edited or hidden approval comment never counts, and
  approvers are matched by user id (`approval/decision.py`; `test_an_approval_edited_by_anyone_does_not_count`,
  `test_an_old_comment_edited_into_an_approval_later_does_not_count`).
- A GitHub outage at push time that ended a publish after about 28 minutes. The retries now reconcile for 24 hours,
  as main does, and never write without a fresh read of the approval (`workflows/pr_workflow.py`, `_publish`;
  `test_a_github_outage_during_the_publish_recheck_only_reconciles`,
  `test_an_unread_reject_and_an_unlanded_write_never_write_again`).
- Successor runs that skipped the allowlist. `create_successor` checks it, and the drainer starts no successor
  while the sandbox engine is down (`test_a_repo_taken_off_the_list_gets_no_successor`,
  `test_while_held_no_new_run_or_successor_starts`).
- Caps keyed by installation id, so a reinstall started a fresh cap, and the id cached for the life of the process.
  Caps are now keyed by the GitHub account that installed the App, which a reinstall keeps; the installation id is
  looked up again with each new token and after a 401 ([SETTINGS.md](SETTINGS.md#budgets);
  `test_a_reinstall_under_the_same_account_keeps_its_cap`,
  `test_a_reinstalled_app_gets_its_new_installation_when_the_token_is_renewed`).

The `ddra-10` to `ddra-11` bump retires in-flight runs with #44's notice on each PR
(`test_new_version_retires_the_run_and_frees_the_pr[ddra-10-ddra-11]`).

Step 4 (PR #43) fixed three items found in review before it merged. The service waits when the sandbox engine
is down at start, and starts no run until it answers (`app/sandbox_start.py`, `tests/app/test_engine_down_at_start.py`).
Every runbook command names the compose profile, so recovery no longer starts only Postgres. The install steps turn
on the alert timer, which warns 21 days before the sandbox TLS certificates expire (`alert/host_checks.py`). Still
open: helper containers have never run on real gVisor (above). Compose mounts the repo-settings file; the loader
accepted it in the service image as compose mounts it (root, group 10100, 0640, read-only), on 18 Dec 2026.

## What still stands between this and other operators

Checked on 17 Dec 2026. The core design (approval bound to the patch hash, checks outside the model, the
write ledger) held up under review. These are the gaps, with what closes each.

| Gap | What closes it | Planned |
|---|---|---|
| Run once in the setup others would use (compose, a separate sandbox host, gVisor), on 20 Dec 2026, for one real repair; never for weeks | The two-host EC2 run is done; weeks of real use are not | Partly |
| No repair yet of a real PR that was not prepared for it; in shadow mode only 3 of 11 cases reached the model | The shadow ledger fix and the install failures that were the sandbox's own (both done), then weeks to months of nightly runs (step 6) | Yes |
| Upgrades end work in progress, silently | A comment when a run is retired (above); runs that finish across an upgrade | Comment yes, the rest no |
| Alerts and backups live on the host they watch | A dead-man ping to an outside URL (built in step 4, opt-in, not yet run on a real host); off-host backup copies (built 20 Dec 2026, opt-in: encrypted, read back, alerted when stale; tested against a local S3-compatible server, not on a cloud bucket or a real host's timer) | Partly |
| Load was measured once, on a Mac at $0 ([RESULTS-burst-1.md](RESULTS-burst-1.md)); one check at a time by default | Built: an active-run limit (`DDRA_MAX_ACTIVE_RUNS`), an install limit (`DDRA_MAX_CONCURRENT_INSTALLS`), and a wait and retry when Docker runs out of networks ([OPERATIONS.md](OPERATIONS.md#load-limits)). Not done: a per-repo share; successor runs (after a head moved) still start at once, past the limit, and go through the admission only at the next workflow version bump; a load test on Linux or the two-host setup | Partly |
| Everything is shared: one App key, one Anthropic key, one sandbox host, one check slot | Per-tenant API keys or workspaces, per-tenant sandbox hosts, fairness for the check slot | No |
| Code leaves through Anthropic's public API only; only public package registries are reachable | A Bedrock or Vertex option; private registries through the egress proxy | No |

## Next

The order: `auto` behind a stronger rule, the npm outcome check, then evidence that can carry a rate (items 0 to 0c). They matter even with a
single operator. The two "only if others will run it" items under "Later" are worth their cost only if the service
is offered to others.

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
- Left: more adversarial review, then the owner's decision. A canary for unittest and the npm runners. A check of
  results made outside the process that runs the patched code, which the known limit needs.

### 0. Per-test outcome check for npm (next release)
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
- Measured on a new hold-out set registered before any run: the 5 hold-out cases of run 1 were measured against
  the old gates.

### 0a. Held-out cases for the changed gates
The narrowed importer rule and `expected_value_changed` were written after seeing the cases they are measured on,
so the "today" numbers are in-sample. A paid run on real cases these rules have not seen, with predictions
committed first, is the test. Hold-out run 1 (5 cases, Dec 2026) did not test it: only 1 of its cases has hidden
tests, and that one is a silent break ([EVALUATION.md](EVALUATION.md#hold-out-run-1-against-the-predictions)). Next:
hold-out cases whose human fix changed tests, so a wrong patch can be seen.
- A case counts only if its hidden test set is non-empty; cases without one stay labelled apart (as the 13 are now).
- Hold-out cases are never used to tune a gate, so the "now" figures are not in-sample.
- Mining round 2 found no new cases: 2,024 PRs screened, 6 picked, 1 with test changes, 0 valid.
- Next evidence step: shadow mode on new public Dependabot PRs (run, record, never post or push). Discovery, the
  append-only ledger, the grader, the report and the nightly workflow are built ([SHADOW.md](SHADOW.md)). The
  paid run of 17 Dec 2026 attempted 11 of 16 cases (6 repaired, 5 could not install) and stopped at the night cap:
  the 5 install failures were each booked at the $0.50 case cap ($2.7170 booked, $0.2170 as priced). A failed case
  now books its priced calls, an install failure ends `NOT_REPAIRABLE` at $0 and is never graded, and each call
  reserves its derived worst case.
- More real cases with hidden tests, so a rate can be stated beyond the 17 gradeable cases and one model.

### 0b. Checks still to run live
Confirm against a real GitHub App: Issues read still delivers the approval comment, the activity-log check, and the webhook
catch-up after a lost delivery. Issues read and the activity-log check are now done live; the catch-up is in part
live.
- Every crash and approval test so far ran against the fake GitHub. A small scripted run against a scratch repo
  covers the findings that depend on real API behaviour.
- Done on 16 Dec 2026, recorded on 17 Dec
  ([ec2-real-app-2026-12-16.json](../results/live/ec2-real-app-2026-12-16.json)): on AWS EC2, with the real App and
  `DDRA_SANDBOX_RUNTIME=runsc`, four runs started by hand with `ddra-live`. Two pushes on a same-day approval with green
  CI, one push on an approval from 13 Dec (the approval-reuse bug, fixed by PR #18), and one hand-over for merge
  conflicts. 13 model calls, $0.066. The VM and its databases were deleted, so the record rests on GitHub and the
  session log.
- Done on 16 Dec 2026, $0 in model cost
  ([webhook-catchup-2026-12-16.json](../results/live/webhook-catchup-2026-12-16.json)): `ddra-serve` in webhook
  mode with the catch-up every 60 s, the real App, deliveries through a smee relay. A comment posted while the relay
  was stopped never reached the service; GitHub's delivery log shows it was sent. The next catch-up pass stored it
  49 s after the comment's `created_at` (GitHub gives it to the second) and routed it as the webhook would (a wake
  of the PR's active run). A head that arrived both ways (`reopened` by webhook, then the catch-up) started one
  run. The record has the launch settings to repeat it.
- Done on 16 Dec 2026, $0 in model cost
  ([live-checks-bc-20261216T192747Z.json](../results/live/live-checks-bc-20261216T192747Z.json)): Issues read and
  the activity-log check, with the real App and a scripted model (`scripts/live_checks_bc.sh`). The App had Issues:
  read; the `/ddra approve` comment reached the service by webhook (1 delivery) and the run pushed. Three service
  processes, killed at two failpoints: GitHub writes per phase 0/1/0, one activity-log read in phase 2, one App
  commit on the branch, the ledger CONFIRMED after 2 attempts. That run recorded the App's permissions, not the
  installation's; the script now records both.
- Still to do: a lost `opened` or `synchronize` (it needs a new bot head, which no cheap action produces).

### 0c. Kill matrix nightly in the public repo
Run the kill matrix on a schedule in the public repository and keep its summaries, so the crash-safety figures
stay current with the code. Built: `.github/workflows/nightly-kill-matrix.yml` runs nightly (one run at a time) with
a scripted model and the fake GitHub. Its `publish` job commits each night's summary, pass or fail, to the
[`nightly-results`](https://github.com/ivgenich/durable-upgrade-agent/tree/nightly-results/results/nightly) branch,
never to main. The pages workflow runs after each nightly run, fetches that branch, and the results page shows the
latest summary in a "Nightly" section (`ddra-bench site --nightly DIR`, `src/ddra/bench/site/nightly.py`).
Not yet seen on GitHub: no nightly run has happened yet, so the branch and the page section are untested live.
The README and the "Crash tests" table still quote the committed local run.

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

The owner decided to take on what other operators would need. Step 3 is merged. Steps 4 and 5 were built early,
on branches; neither merges before the fixes under "Now" are done, the e2e matrix passes on real GitHub, and
v0.2.0 is out. In this order. Each step is its own pull request with two independent reviews, and its own
problem statement, acceptance criteria and failed state, as above. Sizes are planning numbers, not commitments.

### 3. Operations basics (a few days)
- Done: a hard refusal to start a second instance against the same database (a Postgres lock held for the
  service's life), with a test that starts two. Where to check: `src/ddra/app/instance_lock.py`,
  `tests/app/test_single_instance.py`, `tests/integration/test_instance_lock.py`, [OPERATIONS.md](OPERATIONS.md)
  "One instance per database".
- Done: a health endpoint and metrics: runs by state, spend in the last 24 h, inbox depth, the age of the last poll
  or delivery, and the sandbox runtime check where one is required (Linux with gVisor; on the Mac nothing checks
  that Docker runs, since the service starts it on demand). Where to check: `src/ddra/app/ops_routes.py`,
  `tests/app/test_ops_endpoints.py`, [OPERATIONS.md](OPERATIONS.md) "Health and metrics". An alert that reads `/healthz` on
  Linux came with step 4 (`ddra-alert`); the Mac alert agent still reads the database only.
- Done: schema migrations as numbered, versioned steps with a schema-version table, not SQL applied at start-up. An
  upgrade test from today's schema. A database from before is adopted without running the baseline again. Check:
  `src/ddra/storage/migrate.py`, `src/ddra/storage/migrations/`, `tests/integration/test_migrate_upgrade.py`,
  `tests/integration/test_migrate_rules.py`, [OPERATIONS.md](OPERATIONS.md#schema-migrations).
- Done: pruning of the DBOS and audit tables, with a stated retention (90 days by default, dry run unless
  `--apply`). Check: `uv run ddra-admin prune`, `src/ddra/admin/`, `src/ddra/storage/prune.py`,
  `tests/integration/test_prune.py`, [OPERATIONS.md](OPERATIONS.md#pruning).

### 4. Packaged deployment and a smaller blast radius (about a week)
- Done: a service image and a compose file that start the service and Postgres together, with migrations on
  start, a liveness healthcheck that does not depend on the sandbox engine, hardened containers (uid 10100,
  read-only root, no capabilities), a nightly backup job and an off-by-default prune timer (with no export it deletes only processed inbox rows,
  since PR #53). The egress proxy is not
  a compose service: the service starts one per install on the sandbox engine, as before. Secrets reach the
  containers as files (`*_FILE`), not environment variables; backups survive `down -v`; the service starts with
  the sandbox engine down, reports it on `/healthz`, and starts no new run until it answers. Image size: 399 MB
  (Python 3.14.11, docker CLI and buildx). Check: `deploy/image/Dockerfile`, `deploy/compose/`,
  `src/ddra/app/liveness.py`, [deploy/compose/README.md](../deploy/compose/README.md).
- Done: the sandbox on a separate Docker host over mutual TLS (`DOCKER_HOST`); the service refuses plain TCP. No
  sandbox code used a bind mount: files move as tar streams on stdin and stdout, so the same calls work on both.
  Docker contexts get the same TLS rules. The helper containers now run under the sandbox runtime too: in a
  Lima VM with gVisor, `tests/sandbox` 243 passed with every helper on `runsc`. On a Mac against a second engine
  reachable only over TLS: `tests/e2e/test_pr_flow.py` 5 passed and `tests/sandbox` 241 passed, the same counts as on the local
  engine. These counts predate the sandbox tests PR #48 added; their fixture now sends files on stdin too, and they
  have not been run against a remote engine. Check: `src/ddra/sandbox/docker_endpoint.py`, `tests/unit/test_docker_endpoint.py`,
  `tests/unit/test_helper_runtime.py`, `deploy/remote-sandbox/`, `scripts/remote_sandbox/test_engine.sh`,
  [REMOTE-SANDBOX.md](REMOTE-SANDBOX.md) (threat model change and known gaps).
- Done (20 Dec 2026): checked on two short-lived EC2 hosts, deleted afterwards ([PLAN-step4-ec2.md](PLAN-step4-ec2.md),
  [ec2-two-host-2026-12-20.json](../results/live/ec2-two-host-2026-12-20.json)).
- Done: alerts on Linux. `ddra-alert` runs the Mac checks plus `/healthz`, backup age, free disk and sandbox
  certificate expiry, sends through a webhook or a command, and can ping an outside dead-man URL; a systemd timer
  for the host install and one for the compose stack. Tested with a stub command and a stub webhook, and in the
  compose stack; the timers pass `systemd-analyze verify` but have not run on a Linux host. Check:
  `src/ddra/alert/`, `tests/unit/test_linux_alert.py`, `tests/unit/test_linux_alert_host.py`,
  `deploy/linux/systemd/ddra-alert.*`, [LINUX.md](LINUX.md#alerts), [RUNBOOK.md](RUNBOOK.md#linux-and-the-compose-stack).
- Done (20 Dec 2026): off-host backup copies, opt-in (`DDRA_BACKUP_COPY_TO`). After each backup the dump is encrypted
  and authenticated with a key file (AES-256-GCM), copied to an S3 bucket (built-in client) or through a
  `SOURCE DESTINATION` command, read back and compared; the result is recorded, shown in `/healthz` and `/metrics`,
  and alerted on after 36 hours. A copy is restored only after its integrity check passes. Mac, systemd and compose.
  Tested with unit tests, a local S3-compatible server (versitygw) and `cp`, and the compose `backup-copy` job on a
  Mac; not on AWS S3, B2 or R2, nor by a timer on a Linux host. Old copies are left to the bucket's lifecycle rules.
  Check: `src/ddra/offhost/`, `tests/unit/offhost/`, `tests/integration/test_offhost_e2e.py`,
  `scripts/offhost_e2e.sh`, [OPERATIONS.md](OPERATIONS.md#off-host-backup-copies), [THREAT_MODEL.md](THREAT_MODEL.md) T33.

### 5. Isolation between repositories and installations (about a week)
- Done: per-repository settings: push policy, daily budget, and an allowlist that applies in webhook mode and poll
  mode alike. A root-owned TOML file (`DDRA_REPO_SETTINGS`), validated strictly at start, unknown keys refused,
  refused too if the service's own user can write it (one override for a Mac); or `DDRA_REPOS` as before. A repo
  not listed is ignored, and the service refuses to start with no list or no daily cap. Where to
  check: [SETTINGS.md](SETTINGS.md), `src/ddra/core/repo_settings.py`, `src/ddra/core/repo_settings_file.py`,
  `tests/unit/test_repo_settings.py`, `tests/integration/test_inbox_allowlist.py`.
- Done: per-installation budgets and credentials. A budget is keyed by the id of the GitHub account that installed
  the App (one installation per account), recorded on each run when its repair begins (migration 0002), so a
  renamed or moved repo moves no spend and a reinstall does not start a fresh cap. Its daily cap counts only its
  own runs, under the service-wide cap. Each repo's token comes from its own installation, scoped to that repo.
  Where to check: `src/ddra/storage/spend_scope.py`, `tests/integration/test_spend_scopes.py`,
  `tests/unit/test_installation_isolation.py`.
- Done: a cap that is read on replay. The model step reads the run's cap and the daily caps again on every attempt,
  so a crash loop stops paying at the cap. Shipped as workflow version `ddra-11` (with the publish re-check below). Where
  to check: `src/ddra/storage/replay_check.py`, `tests/integration/test_replay_cap.py`,
  `tests/faults/test_crash_loop.py` (real kills and DBOS recovery, in the nightly kill matrix).
- Done in tests: the approval rules with fixture users (non-writers, a writer who is not the owner, the owner, a bot
  with write access, users whose access changed after the proposal), for the approval comment and the PR review.
  A bot's review no longer counts as an approval. A repo may list its approvers; a machine user follows the same
  rules as a person. Approvers are matched by user id; an edited approval comment never counts. The approval is
  read again before every publish retry (`ddra-11`); an outage during that read keeps reconciling. Where to check:
  `tests/unit/approval/test_approver_roles.py`, `tests/unit/test_pr_workflow_paths.py`.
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
