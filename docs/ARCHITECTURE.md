# Architecture

> Commit ids in this file are from before the history was rewritten; [COMMIT-MAP.md](COMMIT-MAP.md) gives the new ones.

How the service works, module by module. This is the long reference. Short version: one
Python process takes GitHub webhooks, stores them in
Postgres, and runs one durable workflow per pull request. Each workflow checks out the PR, lets a model fix the code
inside throw-away Docker containers, checks the fix again without the model, asks a human to approve, then writes
one commit. Almost every call that touches the outside world is a recorded step in Postgres (the exceptions are
idempotent rebuilds of the work folders, below), so a killed process picks up where it stopped. Durable steps
alone would repeat a write whose step was killed after GitHub accepted it, so each GitHub write also goes through a
ledger: at most one write per op key, reconciled against GitHub's state before any retry. (The optional
[status check](#the-status-check) has its own record instead.) Measured: 0 duplicate
commits or comments observed in 70 runs against a fake GitHub (59 killed and restarted, 1 run that timed out
before its kill point, 10 no-kill controls; 14 cases, 11 kill points; recorded on `ddra-9`, commit `f5cbb89`, after
the change to the model step's timeout path). It has no merge call.

Terms used below:
- **DBOS**: a Python library that stores workflow progress in Postgres. A *workflow* is a function DBOS can resume.
  A *step* is a function inside it whose result DBOS saves; on resume, a finished step is not run again, its saved
  result is returned instead.
- **Replay**: what DBOS does on resume. It runs the workflow function again from the top, returning saved step
  results until it reaches the first step that has no saved result.
- **Canonical tree**: the service's own in-memory copy of the repo files. The model reads and edits this copy.
- **Ledger**: the `action_ledger` table. It records each GitHub write before, during and after the call.

## Components

| Component | Its one job | Module |
|---|---|---|
| Webhook endpoint | Check the signature, store the delivery, answer 202. No routing here. | `src/ddra/app/webhooks.py` |
| Inbox | Store each delivery once, keyed on `X-GitHub-Delivery`. | `src/ddra/storage/inbox.py` |
| Router | Decide what a delivery means: start a run, wake a run, or ignore. Pure function. | `src/ddra/github/event_router.py` |
| Inbox processor | Claim stored deliveries, create runs, then start or wake workflows. | `src/ddra/storage/inbox_processor.py` |
| Drainer | Run the inbox processor every 5 s; about once a minute resume or reap runs and start missing successors. | `src/ddra/app/drainer.py` |
| Engine | Start a workflow, wake it, read its status (DBOS in production, a stub in tests). | `src/ddra/app/engine.py` |
| Runs table | One row per run; checks every state change and writes an audit event. | `src/ddra/storage/runs.py` |
| State machine | The allowed states and moves. There is no merged state. | `src/ddra/core/states.py` |
| PR workflow | The whole PR, from load to hand-over to a human. | `src/ddra/workflows/pr_workflow.py` |
| Repair round | Install, see the failure, run the model loop, return the patch. A child workflow. | `src/ddra/workflows/repair_round.py` |
| Round rebuild | Put back a wiped checkout or `node_modules` snapshot on replay; not a step, idempotent. | `src/ddra/workflows/round_rebuild.py` |
| Steps | Outside calls, one per function: GitHub, Docker, model, clock, database. | `src/ddra/workflows/round_steps.py`, `checkout_steps.py`, `github_steps.py`, `verify_steps.py`, `run_steps.py` (re-exported by `pr_steps.py`) |
| Model retry | Retry a model call on the provider's transient errors, inside the model-turn step. | `src/ddra/workflows/model_retry.py` |
| Usage | One `usage_records` row per paid call; the run's spend is the sum of its rows. | `src/ddra/workflows/usage.py` |
| Runtime | Process-wide wiring the steps read: provider, prices, database, GitHub clients, limits, push policy. | `src/ddra/workflows/runtime.py`, `src/ddra/app/runtime_factory.py` |
| DBOS setup | Pinned app version and a per-process executor id. | `src/ddra/workflows/dbos_setup.py` |
| Durable wait | Check, then sleep until a wake message or a poll timeout, until a deadline. | `src/ddra/workflows/waits.py` |
| Agent loop | Call the model, run its tool calls on the canonical tree, stop on limits. | `src/ddra/agent/loop.py`, `tool_executor.py`, `budget.py`, `prompt.py` |
| Prices | Versioned model price file, shipped as package data. | `src/ddra/pricing/` (`anthropic-2026-12-22.json`), `src/ddra/agent/pricing.py` |
| Canonical tree | Hold the repo files and the agent's edits apart, so the patch is exactly the agent's bytes. | `src/ddra/sandbox/canonical_tree.py` |
| Path policy | Write allowlist: JS/TS source and tests only (`.py` and `.pyi` in a Python project), outside protected and hidden folders, never tool config files. | `src/ddra/core/path_policy.py`, `src/ddra/ecosystems/python/paths.py` |
| Sandbox runner | Build the hardened `docker run` command and run it with a timeout; pick the install by the tree in one place (`checks.install` / `run_check`): a Python tree goes to `sandbox/python_sandbox.py` (uv or pip), a JavaScript tree to `installers.for_tree` (npm or yarn v1). Every call, Python included, runs inside Docker-on-demand (`docker_host.ensure_docker` / `sandbox_call`, with the configured `runtime()`). | `src/ddra/sandbox/docker_runner.py`, `checks.py`, `installers.py`, `docker_host.py`, `volumes.py`, `resources.py`, `python_sandbox.py` |
| Paths and images | Local work folder (`DDRA_WORK_DIR`, default `./.cache`) and the Node image name. | `src/ddra/core/paths.py`, `src/ddra/core/images.py` |
| Sandbox sweep | At start-up, remove Docker leftovers of dead runs, never of a run in flight. | `src/ddra/sandbox/sweep.py` |
| Preflight | Which installer the project needs (npm or yarn v1, from the root lockfiles; anything else goes to a human), which packages were bumped (from the lockfiles), lockfile diff (non-registry URLs, install scripts, integrity), "scripts unchanged", no `.npmrc`, `.yarnrc` or `.yarnrc.yml` change, advisory list of risky workflow triggers. | `src/ddra/workflows/checkout_steps.py`, `src/ddra/security/lockfiles.py`, `lockfile_kind.py`, `bumps.py`, `yarn_bumps.py`, `npm_names.py`, `lockfile_diff.py`, `yarn_lock.py`, `scripts_check.py`, `npmrc_check.py`, `src/ddra/github/observe.py` |
| Verification | Base must pass, head must fail, head + patch must pass. | `src/ddra/verification/verify.py` |
| Gates | Patch integrity (no `.skip`, no dropped or trivial asserts, no `process.exit`, no changed literal expected value, ...), the risk rules, diff limits, partial-migration check. Python has its own integrity rules and no partial-migration check. | `src/ddra/security/gates.py`, `patch_integrity.py`, `js_rules.py`, `expected_values.py`, `risk_rules.py`, `diff_limits.py`, `importers.py`, `importer_usage.py`, `py_integrity.py`, `py_ast.py`, `py_foreign.py` |
| Proposal | Post the diff and its sha256 as one marker comment; the model's summary after it, fenced and labelled. | `src/ddra/approval/proposal.py`, `src/ddra/core/diff.py` |
| Decision | Read `/ddra approve <hash>` or `/ddra reject` back from GitHub, from a writer only. | `src/ddra/approval/decision.py` |
| Publisher + ledger | Write one commit with `createCommitOnBranch`; reconcile before any retry. | `src/ddra/publish/publisher.py`, `ledger.py`, `src/ddra/github/commits.py` |
| Observe | Read CI status and review state for our commit. Our own App's check is left out, by the App's id. | `src/ddra/github/observe.py`, `own_checks.py` |
| Status check | Off by default: show each run's state as a check on its PR. | `src/ddra/status_check/`, `src/ddra/app/status_check_loop.py` |
| Approval records | Off by default: sign who approved which patch and which commit carries it; check a record offline. | `src/ddra/attest/`, `src/ddra/app/attest_loop.py`, `src/ddra/admin/attest_cli.py` |
| Live runner | Run one real PR by polling, no webhook needed (the scratch-repo demo). | `src/ddra/live/run_pr.py`, `github_app.py`, `setup_app.py` |
| Tracing | One JSONL span file per run, `<work_dir>/traces/<run>.spans.jsonl`: a span per executed step (name, run, workflow and step id, attempt, start, end, outcome, and small attributes such as a model call's tokens and cost; never prompts or file contents). Written when a step body runs, so a replay does not trace completed steps again. Optional OTLP export: `DDRA_OTLP_ENDPOINT=http://collector:4318 python -m ddra.core.trace_export <files>` (OTLP/HTTP JSON, no extra dependency). | `src/ddra/core/tracing.py`, `src/ddra/workflows/step_trace.py`, `src/ddra/core/trace_export.py` |

## The PR flow

```
 GitHub webhook --> POST /webhooks/github --> webhook_inbox (dedup on delivery id)
                                                  |  drainer, every 5 s
                                                  v
                          router: start_run | wake_run | ignore
                                                  |  run id = ddra:v1:{repo}:{pr}:{initial_head_sha}
                                                  v
 RECEIVED -> PREFLIGHT -> REPAIRING -> VERIFYING -> AWAITING_APPROVAL -> PUBLISHING -> AWAITING_CI
              checkout     repair      base pass    one marker comment    one commit     wait for
              base+head    round       head fail    wait for /ddra        via ledger     CI on our
              lockfile,    (child      head+patch   approve <hash>                       commit
              scripts      workflow)   pass, gates                                          |
                                                                                            v
                                     APPROVED_AWAITING_HUMAN_MERGE <-- AWAITING_REVIEW <----+
                                     (end: a human merges, or not)

 From any non-terminal state:
   NEEDS_HUMAN  (reason code)        FAILED  (internal_error:<type>, model_unavailable, model_refused, github_unavailable,
                                              or workflow_<status> from the reaper)
   SUPERSEDED   (head moved; a new run starts for the new head)     CANCELLED  (PR closed)
```

`DDRA_PUSH_POLICY=auto` would take a run from VERIFYING straight to PUBLISHING, but `auto` is turned off for every
ecosystem: a run under `auto` takes the `approve_first` route, with a notice in the proposal and
`policy_route: auto_disabled_forgeable_checks` in the audit row (`src/ddra/workflows/push_route.py`). A test file can
forge the per-test results ([THREAT_MODEL.md](THREAT_MODEL.md#auto-is-off)). A run that recorded `auto` before this
change replays it. A stronger rule is built but off (`DDRA_AUTO_RULE=off` by default): with
`DDRA_AUTO_RULE=pristine_canary` and `auto`, one more check with the PR head's test files and a canary test decides
the route ([THREAT_MODEL.md](THREAT_MODEL.md#the-auto-rule-off)). It awaits review and the owner's decision. The policy is one setting for the
whole service, not per repo. The route is decided once per run through a step (`policy_step`), so a config change
during a crash cannot change a run's path. The five terminal states are APPROVED_AWAITING_HUMAN_MERGE, NEEDS_HUMAN, FAILED,
SUPERSEDED and CANCELLED; `states.py` rejects any other move. Each run has one repair round; nothing moves back to
REPAIRING. Multi-round repair is not built (future work).

**The outcome on GitHub.** When a run that posted a proposal ends, any ending, an outcome section is put on top
of the proposal comment: the end state, its reason code, one fixed plain-language next step for that reason
(`approval/next_steps.py`; a unit test checks that every reason a run can end with has its own line, the gate,
verification and preflight reasons included: they reach the hand-over comment below), our
commit sha (if any), and that `/ddra approve` and `/ddra reject` are no longer read (`approval/outcome.py`,
`workflows/outcome_steps.py`). Its first line is the marker `<!-- ddra:outcome run=<run_id> -->` with the exact run
id. (The proposal marker writes the run id unfiltered; the outcome marker filters it to `[A-Za-z0-9_.:/-]`, which
leaves every run id ddra creates unchanged, so the two match. ddra-5 also replaced the `/` with `_`; the reconcile
still recognises that form.) The proposal itself (diff
and hash) stays below it unchanged; only a proposal past GitHub's 65,536-character limit loses its tail. The edit is a GitHub write, so it goes through
the action ledger (a `COMMENT` row, op key `<run_id>:outcome`): a CONFIRMED row means done; otherwise the step reads
the comment first and writes only if the outcome is not there yet, so a kill between the edit and the ledger update
does not edit twice (kill case `pr.after_outcome_edit`). An edit left UNKNOWN (GitHub unclear past the step's
short retries) is tried again after durable sleeps on the outage schedule (`durable_retry.OUTAGE_DELAYS_S`). The
outcome section holds only our own fixed text: no model text. A run ended by the reaper (its workflow dead,
retired or stalled) cannot edit it from its own workflow: the reaper starts a notice workflow for it (below).

**The hand-over on GitHub.** A run that ends `NEEDS_HUMAN`, or `FAILED` from a bug, after both trees were checked
out and before any proposal or push posts one comment of its own (`approval/handover.py`,
`workflows/handover_steps.py`): marker `<!-- ddra:handover run=<run_id> -->`, the state, the reason, its next step,
the script-runner notice when it applies, and the patch (when the run made one) as a fenced diff folded in
`<details>` under "not pushed: ddra will not push this; review it yourself". No hash, no `/ddra approve` line, no
model summary. At most one, like the outcome edit: a ledger `COMMENT` row `<run_id>:handover`, then, under an
advisory lock on the run, a search for our marker by our bot login before posting (kill case
`pr.after_handover_post`, `tests/e2e/test_handover_kill.py`). Endings before checkout and outage endings post
nothing (DECISIONS.md, "Hand-over comment"). The work folder is removed after this step, since it reads the head
checkout for the diff.

**Before the push.** The PR is read again: closed means CANCELLED; GitHub auto-merge armed on it means
`NEEDS_HUMAN auto_merge_enabled`. Auto-merge would merge our commit as soon as CI turned green, with no human
review of the PR; the service hands over rather than switching auto-merge off, which would need another write and
override the maintainer's choice. The CI and review waits read the PR on every poll, so auto-merge armed after our
push also ends the run `NEEDS_HUMAN auto_merge_enabled`, with the outcome on the comment. The service cannot stop
GitHub from merging in that window: if CI is already green when auto-merge is armed, GitHub may merge before the
next poll (20 s) sees it. A PR with merge conflicts (REST `mergeable: false` or `mergeable_state: "dirty"`) gets no
`pull_request` CI from GitHub, so the same read ends the run `NEEDS_HUMAN merge_conflict` instead of pushing.
GitHub computes `mergeable` lazily and shows null until it is done (after the head or the base moves): the PR is
then read again after a 3 s durable pause, at most 3 reads in all. Still unknown, the run pushes as before.

**CI must settle.** A first all-green (or "no checks") CI read is confirmed by a second read after a durable pause
(`Runtime.ci_settle_s`, 120 s), so a check that registers within 120 s of the first read (a workflow chained by
`workflow_run`, an external status) shows as pending instead of letting the run move on. A check that registers
later is not caught. If nothing at all is registered for our commit after the pause, the repo has no CI for it and
the run ends `NEEDS_HUMAN no_ci` at once rather than waiting 6 hours: with no CI result, a human must judge the
commit (we do not move to the review wait as if CI had passed). Before ending `no_ci` the run reads the PR again
(our push made GitHub compute `mergeable` anew, so earlier reads may show null; up to 3 reads, 3 s apart): a
conflict ends `merge_conflict` instead (found live on 2026-12-14, `results/live/ddra-scratch-2026-12-14.json`); still
unknown ends `no_ci` with `mergeable: unknown` in the run's audit data.

A Dependabot or Renovate PR from the same repo starts a run when it is opened, reopened or synchronized, whatever
its CI says. So does a PR by another bot the operator lists for the repo ([SETTINGS.md](SETTINGS.md#update-bots)). If the visible tests already pass in the sandbox, the run ends NEEDS_HUMAN (`tests_pass_in_sandbox`).

### The flow in one block

Moved here from the README on 2026-12-16; the README now shows a short diagram.

```
webhook -> inbox (dedup by delivery id) -> one run per PR (opened, reopened or synchronized by an update bot)
  -> PREFLIGHT   checkout base + head; npm, yarn v1 or Python pip/uv (from the lockfile or requirements files;
                 anything else -> NEEDS_HUMAN); bumps read from the lockfiles; registry only, integrity or
                 hashes; npm: no install scripts; Python: no new sdist builds; test command and its config
                 unchanged (npm scripts, pytest config, .github/ddra.toml); no installer config change (.npmrc,
                 .yarnrc, pip.conf, uv.toml, [tool.uv])
  -> REPAIRING   bounded model loop; edits apply to an in-memory tree; tests run in a fresh, offline container
  -> VERIFYING   base / head / head+patch from scratch; patch integrity (no skipped tests, fewer asserts,
                 changed expected values, ...);
                 size, diff-visibility and sensitive-package rules; partial-migration check
  -> AWAITING_APPROVAL  one marker comment with any warnings, the diff and its sha256; a writer replies
                        /ddra approve <hash>; the approval is read again before the push
  -> PUBLISHING  one commit via createCommitOnBranch(expectedHeadOid), recorded in a ledger, reconciled first
  -> AWAITING_CI -> AWAITING_REVIEW -> APPROVED_AWAITING_HUMAN_MERGE   (it never merges)
anything unclear -> NEEDS_HUMAN with a reason code
at the end -> the proposal comment is edited to state the outcome (once, through the ledger);
              with no proposal, one hand-over comment is posted instead (once, through the ledger)
```

Each call whose answer can change, or that writes (GitHub, Docker, the model, the clock, the database), is a DBOS
durable step in Postgres. A restarted process resumes where it stopped. Finished model turns are replayed from the
database, not called again. The work folders are not steps: if a replay finds them wiped, they are rebuilt from
the recorded head sha (`ensure_checkout` in `src/ddra/workflows/checkout_steps.py`, and
`src/ddra/workflows/round_rebuild.py`), and a recorded tree digest
checks that the rebuilt tree is the same.

## Where durability comes from

**What is a step, and why.** Every call whose answer can change, or that changes something, is a DBOS step, except
the work-folder rebuilds in replay rule 3:

| Step | Why it must be a step |
|---|---|
| `load_pr_step`, `pr_head_step`, `ci_step`, `review_step`, `decision_step` | GitHub answers change over time. Replay must see the answer the run acted on. |
| `checkout_step`, `preflight_step`, `gates_step` | Results are saved, so replay never re-reads the work folder. |
| `begin_round_step`, `pin_tree_step` | The round's source, prompt nonce and budget limits, and the digest of the tree it first saw. |
| `reserve_call_step` | The next model call's worst-case cost (from the API's input token count, or a local estimate if the count fails) and, with any daily cap (all runs, the run's account, its repo), its reservation under those caps. |
| `intent_step` | The call intent: the reserved worst case held on the books from before the paid call until its usage row (`storage/call_intents.py`). |
| `install_step`, `check_step`, `verify_check_step` | Docker runs are slow and not repeatable byte for byte. |
| `edge_inputs_step` | The release-notes gate reads the round's installed package and runs the probe in Docker on the old and the new version. The proposal's card and the `auto` rule read its saved result, so a replay runs nothing again. |
| `model_turn_step`, `spent_step` | A model call costs money and gives a different answer each time. The run's spend is read from its usage rows. The model step reads the caps again on every attempt before it calls (`storage/replay_check.py`); a refusal is its recorded output (`{"refused": why}`). |
| `post_proposal_step`, `publish_step`, `outcome_comment_step` | GitHub writes. A step killed after its write runs again on replay, so each also has its own protection (below): at most one write per op key, reconciled against GitHub's state; measured: 0 duplicate commits or comments observed in 60 kills (70 runs with 10 no-kill controls). |
| `transition_step`, `fail_step`, `cleanup_step`, `successor_step` | Database and Docker side effects. |
| `now_step`, `policy_step` | The clock and the config. A resumed wait keeps its original deadline. |

**Replay rules.**
1. Workflow body code has no side effects except the rebuilds in rule 3; everything else is in steps. The body
   runs again on every replay.
2. The repair round's loop is deterministic. Tool calls only read and edit the in-memory canonical tree. Replay
   feeds the saved model turns and test results back in and rebuilds the same tree. No finished turn is paid twice.
3. Exceptions: `ensure_checkout` (`checkout_steps.py`) and the round's `ensure_source` / `ensure_snapshot`
   (`round_rebuild.py`) are not steps. They run on every replay and rebuild a wiped work folder or `node_modules`
   snapshot from the recorded head sha; when the files are there they do nothing (the checkout leaves a marker
   file). The round compares the rebuilt tree's digest with the one `pin_tree_step` recorded.
4. A step killed after its side effect but before DBOS saved its result runs again (at least once). So each
   step with a side effect must be safe to repeat: state changes to the current state are a no-op; GitHub writes
   use the rules below. A model call cannot be undone, so it is counted instead: each paid call gets its own usage
   row keyed `(call_key, request_id)`, and a call paid again after a crash gets a second row. Before each paid call
   an `intent_step` records a call intent at the call's reserved worst case (`storage/call_intents.py`). A call
   paid but killed before its row is written (or ended by a hard exit, rule 7) leaves that intent unsettled; the
   replay pays again and the first call stays counted at its reservation on both the run and the daily cap
   (`tests/faults/test_round_kill.py`, `test_a_call_killed_before_its_usage_row_stays_on_both_caps`). A kill after
   the intent is marked and before the request leaves counts a call that was never sent: an accepted over-count.
   The reservation step is recorded, so a replay does not ask it again. The model step itself reads the run's cap
   and every daily cap again on every attempt, in the transaction that marks the attempt (`storage/replay_check.py`).
   A crash loop (killed after each call, before its usage row) therefore pays until the counted calls reach a cap,
   then the step returns a refusal and the round ends `budget` (`tests/faults/test_crash_loop.py`).
5. An outage is waited out, not turned into an ending: a model or GitHub-read step that still fails transiently
   after its short in-step retries (6 tries over about a minute for the model; 2, 6, 18, 54 s for GitHub) is called
   again after a recorded `DBOS.sleep` (30 s, 60 s, 2, 4 and then 5-minute waits, 27.5 minutes in all;
   `workflows/durable_retry.py`). A restart in the middle resumes the schedule. A model call that fails with an API
   error writes no usage row and is taken as unpaid (whether such calls are billed was not checked). Any other
   failure keeps the call counted at its reservation. If the outage outlasts the schedule the run ends `FAILED`
   with `model_unavailable` or `github_unavailable`. A model call refused for the operator's key, account or model id is
   not waited out: the run ends `FAILED model_refused` (`workflows/model_refusal.py`).
6. An unexpected error ends the run as `FAILED` with reason `internal_error:<type>`, or with a code of its own when the
   repo or the setup caused it (`checkout_refused`, `github_refused`, `repo_moved`, `sandbox_failed`), unless the ledger shows a
   commit was pushed or attempted: then `NEEDS_HUMAN` (`internal_error_after_push` with the commit sha, or
   `internal_error_during_publish`), because `FAILED` would free the PR for a second write. DBOS's own errors
   (cancellation, replay divergence) are re-raised and left to the reaper.
7. A lost database connection inside a step is waited out (`workflows/db_retry.py`): the step's database block runs
   again on a new connection, and every wrapped block is safe to run twice. If Postgres stays away for 120 s the
   process exits without recording the step, and recovery runs it again. The usage row after a model call waits
   with no limit, so the database never makes a call be paid twice. A wrong password, a missing database or role,
   or a full disk (SQLSTATE class 53) is not waited for (`storage/db_errors.py`). Not covered:
   `post_proposal_step` (retrying it could post the proposal twice) and `successor_step` (a retried block would
   record "no successor"; the reaper starts the new run anyway); a lost connection there still fails that step,
   and in the proposal post it ends the run `FAILED database_unavailable` with no hand-over comment.
   The exit goes through the crash guard (`core/hard_exit.py`), so it counts toward the 5 exits in 30 minutes that
   stop the service.

**Budget** (`agent/budget.py`, `workflows/reserve_steps.py`, `workflows/round_steps.py`). Limits come from settings
(`DDRA_BUDGET_USD_PER_RUN`, `DDRA_MAX_LLM_CALLS`, `DDRA_MAX_TOOL_CALLS`; defaults $2, 25, 60) through the Runtime, and
`begin_round_step` records them, so a restart with other settings does not change a run in progress. Before each
model call, `reserve_call_step` derives that call's worst case: the request's input tokens as the API's free
`count_tokens` endpoint counts them, plus 5% and 1,000 tokens (the API calls its count an estimate), all at the
dearest input rate (a cache write, 1.25x input), plus the full `max_tokens` (16,000, thinking included) at the output
rate, from the price file for the requested model. With the server-side refusal fallback on (the default), each call
reserves for two attempts, the declined reply and the fallback's, so the run cap holds even when both are billed. With
`DDRA_MODEL_FALLBACK=false` it reserves for one. The reservation records its attempts and the call makes no more than that,
so a restart with the other value cannot bill past it. The call is made only if spent + that worst case fits under the
cap. After each call the round charges the run's total from `SUM(usd)` of its usage rows, so earlier rounds and
calls paid twice across a crash count. What this bounds: each call's cost as priced by the requested model's row.
A call's usage row sums every attempt listed in `usage.iterations` (the declined reply and the fallback's),
never less than the top-level figure. A model call the client gives up on (300 s) is charged at its reservation;
the round reserves again and retries once, and a second timeout ends the round for a human (`agent_error`). If
the cap has no room for the retry, the round ends `budget`. Not bounded: a reply that the API's server-side fallback
answers with a different, dearer model is priced at that model's rates. `ddra-serve` and `ddra-live` do not start
with a model that has no entry in the price file (`pricing/start_check.py`). Behind that, a call no price applies to is
charged a fixed $0.40 and stops the round. With a daily cap set, the same step also takes the call's room under it
atomically (`storage/spend.py`): under a Postgres advisory lock it adds the usage rows of the last 24 hours, the open
reservations of calls in flight and this call's worst case, and inserts a reservation row only if that fits. So
parallel runs cannot both take the last room. There can be three daily caps, each over its own runs
(`storage/spend_scope.py`): `DDRA_BUDGET_USD_PER_DAY` over all runs, and from the settings file
([SETTINGS.md](SETTINGS.md)) one per GitHub account (the runs recorded with its id; a reinstall of the App keeps
it) and one per repo. The call must
fit all of them. A run a daily cap stops ends `daily_cap`; one that used up its own limits ends `agent_budget`. A new
run is not started while one of its daily caps has no room (`storage/cap_room.py`). Right before the call, the model step checks the run's cap and the daily caps again
(`storage/replay_check.py`), now counting this call as in flight. On a step's normal attempt this passes whenever
the reservation passed; on a replay after a kill it also counts the killed calls, so a crash loop stops at the cap. The `intent_step` turns the reservation into the call's intent,
so the room is held once, and the model step settles the intent with the call's usage row. An open intent or
reservation with no call in flight stops counting after an hour; an intent whose call was made stays counted. A call that does not fit is not made (the
round ends `budget`). If `count_tokens` fails for any reason, the step reserves from a local estimate (one token
per 3 characters of system prompt, tools and messages) instead of failing the run. The
benchmarks have no reservation step: they reserve a fixed $0.40 per call (`agent/budget.py`, `FIXED_CALL_USD`).

**Ledger write protocol** (`publish/publisher.py`). Each status change commits before the next GitHub call.
1. Insert the intent row (`op_key = {run_id}:commit:1`, parent = the expected head). A second insert is a no-op.
2. If the row is already `CONFIRMED`, `REJECTED` or `NEEDS_HUMAN`, return it.
3. Reconcile: look for a commit whose parent is the expected head, whose message has the trailer
   `Ddra-Op: <op_key>`, whose author is our App's bot login, and which GitHub committed and signed (`web-flow`,
   verified), as `createCommitOnBranch` does. Found means `CONFIRMED`. The commit SHA is not known in advance, so
   the trailer finds it; the author and signature stop a writer who copies the trailer from being taken for us.
4. Read the branch head. If it moved and the head commit itself is ours, `CONFIRMED`. If it moved and is not
   ours, look for our commit among the commits between the expected head and the new head (`compare`, up to 100);
   found means `CONFIRMED`. Otherwise `REJECTED`, and the run is superseded. We never write on a moved branch.
5. If a write was sent before (its answer was lost or unclear) and the head is the expected head again, read the
   repository activity log (force pushes on the branch, up to 100). A pushed-away commit of ours (our parent,
   trailer and author) means `NEEDS_HUMAN` (`publish_commit_removed`), never a second commit object. A log that
   cannot be read means `NEEDS_HUMAN` (`publish_reconcile_unavailable`). A pushed-away commit GitHub no longer has
   is taken as not ours. Tested on the fake GitHub only; unproven against the real API, whose log may lag behind a
   push.
6. Count the attempt. More than 5 attempts means `NEEDS_HUMAN` (`publish_attempts_exhausted`).
7. Call `createCommitOnBranch` with `expectedHeadOid`. Read `errors[].type`, never only the HTTP status: GitHub
   returns errors with HTTP 200. Only `FORBIDDEN`, `NOT_FOUND`, `UNPROCESSABLE` and `INSUFFICIENT_SCOPES` are a final
   refusal. `STALE_DATA` or an unclear answer (a timeout, a 5xx, a 200 that is not JSON, a GraphQL error with no type
   or another type, or an answer with neither errors nor a commit id) is recorded `UNKNOWN` and handed back to the
   workflow, which sleeps durably (30 s, 60 s, 2, 5, then 15 minutes; at least a rate limit's `Retry-After`) and
   starts again at step 1, for up to 24 hours. `UNKNOWN` is never an ending before that. We never re-read the head
   and resend without reconciling, because GitHub makes a duplicate commit for the same content on a new head.
   Reasons are fixed codes; GitHub's own message goes to the ledger row only.

**What the proposal shows** (`approval/proposal.py`). The marker line, any warnings (below), the hash, how to approve, then the real
diff in a code fence longer than any backtick run inside it. The model's own summary comes last, in its own fence,
with hidden characters escaped, cut at 1,500 characters and labelled "model-written, unverified". The gates send a
patch to a human if its diff would not fit in the comment, a line is over 300 characters, or it is over 100,000
bytes (`security/diff_limits.py`), so an approver never approves bytes they were not shown. The whole comment stays
within GitHub's 65,536 characters: if it would not, the summary block is cut, with a note that it was cut, then each
kind of warning is shortened and ends with a count of the warnings not shown; the diff, the hash and the approve
line stay whole.

**Warnings** (`verification/warnings.py`, `approval/proposal_warning.py`). Under `approve_first`,
`expected_value_changed` and `untouched_importer` do not stop the run: each kind becomes a GitHub alert above the
patch hash, naming each file (at most 10) and its lines. The text is ours; only the path and line numbers come from
the repo. The warning is not part of the hash, which covers the patch only, and it is computed from that same
patch. Every other finding blocks (`NEEDS_HUMAN`), and under `auto` all findings would block; `auto` is off, so
every run takes the `approve_first` route, warnings included. A new reason code blocks
unless it is added to the table (`tests/unit/test_warning_routes.py`).

Two more alerts are notes, not findings. One is `patch_edits_only_tests` (`security/tests_only.py`), when each file the patch
changes is a test file by the gates' path rules. It never blocks, under any policy, and no benchmark count includes it,
because it is also true of correct patches. The other is `patch_edits_test_helper` (`security/helper_edits.py`), when the patch changes a JS or TS
file in a test folder that is not a test itself. `gates_step` records both in `where`, not in `findings`.

Two more routes, under `approve_first` only (since 2026-12-16, within ddra-9). One: three text rules,
`test_skip_added`, `test_file_deleted` and `process_exit_added`, become warnings when the run's status is `per_test`
and the per-test comparison found nothing at all. A skipped, deleted or cut-short test shows there as a lost or
missing test, so the comparison covers what these rules were for. In every other case they block as before. Today
Python runs with pytest or unittest reach `per_test`, and npm runs whose `scripts.test` starts jest, vitest, mocha
or node:test directly and whose base run gave a report (`verification/npm_outcomes.py`). Two: the agent's
`declare_removed_test` tool (`agent/declare_tool.py`, `verification/declared.py`): a declared test that passed on base
and is gone from head + patch gives `test_removed_declared` instead of `test_outcome_regressed`. It is a warning that
shows the test id and the agent's reason (shown as escaped inline code, at most 300 characters), and a block under
`auto`. A declaration only changes that one test's findings. A test the bump broke cannot be removed by declaration (it
still ends `target_test_not_passing`). A declared test that is still there must pass, and
the comparison is not clean when it has a declared removal, so the three text rules still block next to one. Ids
not in the base report are ignored and listed as a note. At most 20 declarations count per round.

**At most one proposal comment** (`approval/proposal.py`; measured: 0 duplicates observed in 60 kills). The comment's first line is a marker,
`<!-- ddra:proposal run=<run_id> sha=<patch_sha256> instance=<instance_id> -->`. The instance id is random per run
row (`repair_runs.instance_id`): a new run on a fresh database gets the same run id and maybe the same hash, but never
an earlier run's comment (live 2026-12-16, ddra-scratch#2; THREAT_MODEL T30). Before posting, the step lists the PR's
comments and looks for that marker as the top line, from our own bot login (`<app slug>[bot]`); if found, it reuses
that comment (a crash and resume keep the row, so the same instance id). Find and post run
inside a Postgres advisory lock keyed on the run id (`pg_advisory_xact_lock`), so two processes cannot both find
nothing and both post. The author check stops another bot from planting a fake proposal.

**Approval.** It is read back from GitHub, never from a webhook payload. It counts only if it names the current
hash (12+ hex characters), comes from a human with write, maintain or admin access, is posted after the proposal
(this run's own comment, so a reply to an earlier run's proposal is older), and the PR head has not moved. A review
counts only if GitHub dated it after the proposal (a run with no proposal counts no review). Right before the first
write the PR's author is checked (if its bot left the list, the run ends `NEEDS_HUMAN not_a_bump_pr`), and then the
approval is read again (`decision_step`, the latest decision wins): the same hash, the commenter's write access now,
and the same head. A reject ends the run
`rejected_by_human`, anything else that is not an approval ends it `NEEDS_HUMAN approval_withdrawn`. 
Since ddra-11 each retry after an unclear write reads it again too, before it writes: a reject, or an approval that
no longer counts, stops the retries and ends the run `NEEDS_HUMAN approval_withdrawn_during_publish` (the earlier
write may have landed, so check the PR's commits); a moved head does not stop them, since the publisher reconciles
it and never writes on a moved branch. A crash between a read and the write replays the recorded read.

## The LangGraph loop (comparison only)

`src/ddra/agent/langgraph_loop.py` runs the repair round as a LangGraph `StateGraph` (milestone 14). It has the
signature and `LoopResult` of `loop.run_round`, so a caller can swap one for the other. The service and the workflows
still call `loop.run_round`; the graph is installed only with `uv sync --group langgraph`.

    START -> reserve_call -> call_model -> run_tools -> reserve_call -> ...   (any node may end at END)

- `reserve_call` reserves the next model call on the same `Budget` (dollar cap, call limit, `stop()`).
- `call_model` calls the injected `call_model` callback, so in a workflow the model turn is still the DBOS step.
- `run_tools` reserves each tool call, records refused edits through `tool_executor.refused_edit`, runs
  `tool_executor.execute` on the canonical tree, and wraps each result with the round's nonce.

The tree, callbacks and budget reach the nodes as LangGraph run context, not state, so nothing is serialized. There is
no checkpointer: durability comes from DBOS replaying recorded steps, exactly as for the native loop. Both loops
run a turn's tool calls through one function, `tool_batch.run_tool_batch` (budget, refused edits, execution, nonce
wrapping); the parity tests (`tests/unit/test_langgraph_loop.py`, `tests/e2e/test_langgraph_bench_parity.py`) check
the rest stays the same. Bench flag: `ddra-bench run --loop langgraph`.

## The sandbox

- **Canonical tree.** Files are loaded once from a host checkout into memory and never run. Agent edits are kept
  apart and checked with `before_sha256`. The checkout drops symlinks, devices and submodule entries silently
  (`github/checkout.py`): they are not in the tree at all, so a repo that needs a symlink fails its base tests and
  ends `base_already_red`. Only the agent's own bytes are
  published, whatever a test run did to files on disk.
- **Volumes.** One deps volume per run gets the base tree without edits and without any `.npmrc`, `.yarnrc` or
  `.yarnrc.yml`. The install runs there. For an npm project it is `npm ci --ignore-scripts --no-audit --no-fund`,
  with npm's user and global config pointed at two paths that cannot exist on the read-only root, so only npm's
  defaults (the public registry) apply. For a yarn v1 project (a `yarn.lock` with the v1 header and no npm
  lockfile) it is `yarn install --frozen-lockfile --ignore-scripts --non-interactive --no-progress --no-default-rc
  --ignore-engines`. `--no-default-rc` stops yarn reading any `.yarnrc` or `.npmrc`, so a `.yarnrc` `yarn-path`
  cannot swap yarn for a repo file. `--ignore-engines` matches npm, which only warns about `engines`. The yarn cache
  sits on the run's deps volume and goes with it. The yarn is the 1.22 that the pinned node image ships; the script
  refuses any other major, and corepack is never enabled. Both lockfiles, a Yarn Berry lockfile or a pnpm lockfile
  stop the run in preflight (`src/ddra/sandbox/installers.py`). `node_modules` is then copied out to a host
  folder that the agent's `read_file` and `search_code` can read; the copy is capped at 2 GB and 300,000 entries.
  Each test run (`run_check`) runs in one container with no disk volume of its own: the canonical tree plus edits
  arrives as a tar on stdin and is unpacked, with `node_modules` copied from the run's read-only deps volume, into a
  **tmpfs** at `/sandbox` (the repo at `/sandbox/repo`, because some tests write to `../`), 2 GiB by default
  (`DDRA_CHECK_WORK_BYTES`; the real benchmark uses 4 GiB, promptfoo's `node_modules` alone is about 2.5 GB). The
  tmpfs counts against the container's memory limit, so nothing a test writes reaches the Docker disk; it fills
  memory instead, so checks run one at a time per process unless `DDRA_MAX_CONCURRENT_CHECKS` says otherwise
  (`src/ddra/sandbox/check_limits.py`). Each file is also capped at
  512 MiB by `--ulimit fsize`. Docker's own failure (exit 125) or a work area that cannot be prepared raises
  `SandboxInfraError`, never a test failure.
- **Container.** User 10001, `--cap-drop ALL`, `no-new-privileges`, read-only root, a 768 MB `/tmp`, 512 pids,
  3 GB memory for install; 3 GiB plus the work tmpfs for a check, 2 CPUs, no file over 512 MiB (`--ulimit fsize`), `timeout -s KILL` inside (install 600 s, tests 300 s) plus a 30 s host-side margin. Only
  `HOME`, the npm cache path and `CI=1` are passed in; no tokens or keys. Image `node:24-bookworm-slim`, pinned by digest (`src/ddra/core/images.py`).
- **Network.** Repo code always runs with `--network none`. The install runs on a per-run internal macvlan network
  whose only way out is a per-run proxy that tunnels `CONNECT registry.npmjs.org:443` and
  `CONNECT registry.yarnpkg.com:443` (the same registry under the name yarn v1 writes into `yarn.lock`) and logs each
  request (`src/ddra/sandbox/egress_proxy.py`; limits in [THREAT_MODEL.md](THREAT_MODEL.md)). Helper containers that
  copy files use `--network none`.
- **Names and cleanup.** Names are deterministic (`ddra-<slug>-<hash>`), and the same name is removed before each
  run. Every resource carries the labels `ddra=1` and `ddra.run=<run id>`. Each run's ending removes its volumes.

## Python projects (uv, pip)

One place decides the ecosystem: `src/ddra/ecosystems/dispatch.py`. It reads the files at the root of the base tree.

- `uv.lock` at the root: **uv**.
- Pinned requirements files (`requirements*.txt`, every line `==`) and no other lock: **pip**.
- `package-lock.json` and no Python manifest: **npm**, as before.
- Anything else Python-shaped is refused with a reason code (`src/ddra/ecosystems/python/layout.py`):
  `lockfile_unsupported` (poetry, pipenv, pdm), `mixed_ecosystem` (npm and Python at the root),
  `project_in_subdirectory`, `no_python_lockfile` (only ranges), `requirements_unpinned`, `unsupported_python`.

The choice is made once per run and travels with it:

- `preflight_step` returns `ecosystem` with its findings and bumps. A Python base goes to
  `src/ddra/security/python_checks.py`: the uv.lock or requirements diff, the pytest-config check and the bumps.
- The PR workflow takes the test command from it (`python -m pytest -q`) and passes it to the repair round.
- The model turn picks the system prompt and the tool texts by ecosystem (`ecosystems/python/agent_text.py`).
  The tools themselves are the same.
- The canonical tree picks its write allowlist by ecosystem (`ecosystems/python/paths.py`). `read_file` and
  `search_code` also reach `site-packages/...`, read-only, from the post-install snapshot.
- `security.gates.evaluate` sends a Python tree to the Python gates (`security/py_integrity.py` plus the shared risk
  rules and refused-edit findings).
- `sandbox.checks.install` and `run_check` hand a Python tree to `sandbox/python_sandbox.py`.
- The packages are layered, lowest first: core < verification < ecosystems < security < sandbox
  (`tests/unit/test_import_layers.py` refuses an upward import between them).

The Python support itself did not change the step sequence. The per-test outcomes later did (recorded check outputs
gain `outcomes`, VERIFYING records `test_outcomes`), so `APPLICATION_VERSION` went to `ddra-7` (main was on `ddra-6`); the hand-over
comment made it `ddra-8`. A
preflight recorded before this change has no `ecosystem` key; the workflow reads that as npm.

### Python sandbox

- **Image.** `python:3.11/3.12/3.13/3.14-slim-bookworm`, each pinned by digest, plus the uv binary copied from
  `ghcr.io/astral-sh/uv:0.13.13`, also pinned by digest (`ecosystems/python/images.py`; the build is in `sandbox/python_images.py`). The image is built locally
  once and tagged by its Dockerfile hash. The minor version is the lowest supported one that fits `requires-python`
  (from `pyproject.toml`, else `uv.lock`); default 3.12. `.python-version` is ignored.
- **Install.** Same hardened container and per-run proxy as npm. The proxy allows exactly `pypi.org:443` and
  `files.pythonhosted.org:443` for this run only; the npm allowlist is unchanged.
  - uv: `uv sync --frozen --no-install-project --no-build --no-python-downloads --default-index
    https://pypi.org/simple`, plus `--extra`/`--group` for the test sets the project declares (`dev`, `test`, `tests`,
    `testing`).
  - pip: a venv, then `pip --isolated install --only-binary=:all: [--require-hashes --no-deps] -r <root files>`
    with `--index-url https://pypi.org/simple`.
  - `UV_NO_CONFIG=1`, `PIP_CONFIG_FILE=/dev/null`, and `uv.toml`, `pip.conf`, `pip.ini`, `.python-version` are left
    out of the install volume. So no repo, image or user config can change the index.
  - The venv is made at `/sandbox/venv` in the deps volume. `site-packages` is then copied to the host snapshot
    (same caps as `node_modules`).
- **Tests.** `python -m pytest -q` with `--network none`. `/sandbox/venv` is a link to the read-only deps volume,
  the venv is first on `PATH`, and `PYTHONPATH` is `src/` and the repo root, so the project is imported from the work
  tree. The project itself is never built or installed.

## The service process

1. `POST /webhooks/github` checks `X-Hub-Signature-256`, stores the delivery in `webhook_inbox`, and nudges the
   drainer. It returns 202 at once.
2. The drainer runs a pass every 5 s, or at once after a nudge. It claims rows with `FOR UPDATE SKIP LOCKED`, so
   several passes or processes can overlap. The run row and the "processed" mark commit together.
3. After that commit, it starts the workflow (the run id is the workflow id, so a second start attaches to the
   first) or sends a `wake` message. A push of our own commit (its SHA is in the ledger) only wakes.
4. A waiting run sleeps on `wake` (synchronous `DBOS.recv`) with a timeout of at most 15 minutes, then re-reads
   GitHub. A lost webhook only delays a run that already waits. A lost delivery that would start a run is caught
   up: the poll mode's poller lists the allowed repos' open PRs ([SETTINGS.md](SETTINGS.md)) at start and every
   `DDRA_WEBHOOK_CATCH_UP_S` seconds (default 900; 0 turns it off; `app/main.py`, `app/poller.py`). A head
   delivered both ways starts one run, because the run id comes from the repo, PR, head and generation. A lost
   comment caught up this way, and one head delivered both ways, were checked against the real App
   (`results/live/webhook-catchup-2026-12-16.json`); a lost run-starting delivery is tested on the fake GitHub
   only. A lost `opened` older than 72 hours, or older than the first service start, is not
   recovered. Wake messages already queued are drained after one wake, so a burst of
   CI events costs one check. Each waiting run holds a thread; that is fine at this scale, and an async wait is
   future work.
5. Every 12 passes (about once a minute, counted even when a drain fails) `resume_active` first recovers the
   `PENDING` workflows of executor slots no live process holds (`workflow_health.recover_dead_executors`), then
   looks at each non-terminal run: if its workflow never started, it starts it; if the workflow is dead (`ERROR`,
   `CANCELLED`, `MAX_RECOVERY_ATTEMPTS_EXCEEDED`), it marks the run `FAILED` with `workflow_<status>` (or
   `NEEDS_HUMAN` if the ledger shows a push) and removes its volumes; if it was started by a retired application
   version and no live process of that version holds its executor slot, it cancels it and ends the run with
   `workflow_version_retired` (below); if it recorded no step for 8 days, `NEEDS_HUMAN workflow_stalled`. Each run it
   ends gets a notice on its PR: in the ending's transaction it writes a ledger row `<run>:notice` (INTENT), then
   starts the DBOS workflow `run_notice` with the id `<run>:notice:0` under the current version
   (`workflows/notice_workflow.py`). The notice reads what the run left on record (its audit trail, its COMMIT
   ledger rows, and the proposal comment id DBOS recorded as the output of its `post_proposal_step`; if that is
   missing, our marker on GitHub) and then edits the proposal or posts a hand-over, by pr_run's rules and with the
   same steps and op keys. Every pass looks at each notice row not yet settled (INTENT or UNKNOWN, under 7 days
   old) and its current workflow `<run>:notice:<n>`: none yet (a crash between the ending and the start, or
   pruned) or running, it starts it or attaches; dead, cancelled, left under a retired version, or ended UNKNOWN,
   it cancels it if needed and starts number n + 1, at most 12 in all. The row moves on by compare and set (only
   while it is still unsettled with that number), so a settled notice or a second process never starts another
   one. At the cap, or after 7 days, the row is marked `NEEDS_HUMAN` with an error in the log. A later number never
   writes twice: the comment steps' ledger rows and marker checks see what an earlier one wrote. The same pass
   cancels the workflow of any run it ended in those 7 days that is still active (a retired or stalled run whose
   cancel after the ending failed), so prune is not held back by it. An error on
   one run is logged and the pass goes on to the next. It also gives a PR whose last run ended `SUPERSEDED` its successor run, if the workflow died before
   creating it (5 minutes to 24 hours after the supersede).
6. **Start-up:** wait for Postgres while it is only down (logging "waiting for Postgres"; a configuration error
   fails at once and counts toward the crash guard; `app/db_wait.py`), take the instance lock (`app/instance_lock.py`;
   a second `ddra-serve` on the same database stops here), apply pending schema migrations under their own advisory
   lock (`storage/migrate.py`, [OPERATIONS.md](OPERATIONS.md#schema-migrations)), sweep Docker leftovers (terminal
   runs at once, unknown owners after 12 h, never a run in flight), launch DBOS (which resumes its pending workflows), run `resume_active` once, then start
   the drainer.

## The status check

With `DDRA_STATUS_CHECK=true` each run's state is also a GitHub check run on its PR. It is written by a reconciler
outside the workflow (`src/ddra/status_check/`), in a loop of its own: every 15 seconds it reads the run rows, works
out what each check should say, and writes the ones that differ. The workflow has no step for it, so the workflow
version stays `ddra-11`, and no error there can fail or delay a run.

| Run state | Check |
|---|---|
| `RECEIVED` | `queued` |
| `PREFLIGHT`, `REPAIRING`, `VERIFYING` | `in_progress` |
| `AWAITING_APPROVAL`, `PUBLISHING`, `AWAITING_CI`, `AWAITING_REVIEW` | `in_progress`, with the proposal link |
| `APPROVED_AWAITING_HUMAN_MERGE`, `NEEDS_HUMAN`, `FAILED`, `SUPERSEDED`, `CANCELLED` | `completed`, `neutral` |

**Why always `neutral`.** `success` puts a green mark next to the patch, and a reader would take it as "the patch is
right". Only the approver says that. `failure`, `cancelled` and `action_required` block a merge where the check is
required, and would blame the PR for the service's own trouble. The title and the reason code say which ending it was.

**Which commit.** The check is on the head the run started from. Once the ledger has our commit confirmed, it is on
our commit, and the old one is closed with "see the check on the new commit". A superseded run's check is closed on
its own head; the new head's run has its own. A closed PR, a deleted branch and a run retired by an upgrade end the run
in Postgres, so their checks are closed the same way. A repo taken off the list has its open checks closed at once, since
nobody can approve there.

**After a crash.** The check's `external_id` is the run id. What was written is an audit event (`status_check`) of
the run, made after GitHub answered. A crash before the write leaves a difference the next pass sees. A crash between the
write and the event leaves a check the next pass finds by App id, name and `external_id`, and takes over. A pass holds
a Postgres advisory lock, so two processes do not both make one. After 5 refusals the check's id is forgotten, so a
check that was deleted, or made by an App used before, is replaced at the next state. If the refused write was to close
a check that is still open, closing it is tried again every hour, up to 7 days after the run's last state change.

**It is not CI.** GitHub lists our check with the CI checks. An open one would keep the CI wait from ending, and a
finished one would turn "no checks" (`no_ci`) into "all green". So `ci_status` leaves out a check run that has our App's
id and the exact name `ddra repair run` (`src/ddra/github/own_checks.py`). Both are needed: an App may be shared with a
tool that posts CI, and another App may use the same name. The router ignores `check_run` deliveries by the same rule. A
check suite has no name, so `check_suite` deliveries are ignored by App id alone while the setting is on. With a shared App, a run hears of that
App's CI from its `check_run` deliveries or its own poll (every 15 minutes in `ddra-serve`); in poll mode, which reads
suites only, its own poll is all that is left. Shadow and mining count `failure`, `timed_out` and similar conclusions,
never `neutral` or `stale`.

**Limits on calls.** A state change is one write, or a list and a write on a new commit and at the end. At most 3 runs
are tried per pass, because GitHub's limits on writes are shared with the repairs' own. A failed write is tried again
after 30 seconds, then twice as long each time, up to 15 minutes. A rate limit pauses the account for the time GitHub
gives, or for 60 seconds when it gives none, and a missing permission for an hour. An ended run that never had a check
gets none when its PR has a newer run: it would hide the newer run's check. GitHub itself sets a check to `stale` when
it has been open for more than 14 days.

**What it says.** Fixed text, reason codes the service knows, and the proposal link. An unknown reason is left out.

## What runs where

| Where | What |
|---|---|
| One Python process (`ddra-serve`, FastAPI + uvicorn) | Webhook endpoint, drainer, DBOS workflows and steps, agent loop, canonical tree, publisher. Holds the GitHub App key path and tokens. |
| Postgres 19 | DBOS's own tables and ours: `webhook_inbox`, `repair_runs`, `action_ledger`, `usage_records`, `audit_events` (numbered migrations in `src/ddra/storage/migrations/`, recorded in `schema_migrations`; DBOS migrates its own `dbos` schema). `evidence` keeps what verification saw (base/head/patched check results, the patch hashes, the gate findings), each row also named in the run's audit events. |
| Docker on the same host, or on a second host over mutual TLS (`DOCKER_HOST`, [REMOTE-SANDBOX.md](REMOTE-SANDBOX.md)) | Install and test containers, plus `alpine` helpers for volumes, all pinned by digest. Started through the `docker` CLI, never a shell. Files go in and out as tar streams on stdin and stdout, never as bind mounts, so both work the same. |
| GitHub | PR data, tarballs, comments, the commit (GraphQL), CI and reviews. Reached with App installation tokens. |
| Anthropic API | Model calls from the agent loop. The sandbox never calls it. |
| `ddra-live` | The same workflow for one PR, polling every 20 s instead of webhooks. Used for the scratch-repo demo. It refuses a fork PR or one not by an update bot of the repo, with the router's own check (`github/event_router.py`, `refusal`). It reads the service's repo list and per-repo settings and refuses an unlisted repo (`live/repo_gate.py`). |

## The app version pin

`src/ddra/workflows/dbos_setup.py` sets `APPLICATION_VERSION = "ddra-11"` (ddra-4: durable outage retries, the
per-call reservation step, the outcome comment, the CI settle read; ddra-5: the reservation under the daily cap, the
settle read for "no checks", the auto-merge read in the waits, the outcome edit retried; ddra-6: PR re-reads while
GitHub still computes `mergeable`, before the push and before ending `no_ci`; ddra-7: the Python per-test outcomes
and the runner check's verdict in recorded check outputs, merged with everything in ddra-6; ddra-8: the hand-over
comment step when a run ends before any proposal, and the work folder removed once, after it; ddra-9: under
`approve_first`, `expected_value_changed` and `untouched_importer` are a warning in the proposal and every other
finding blocks, under `auto` all block (later within ddra-9: `auto` applies only to runs with a per-test
outcome check, then `auto` turned off for every ecosystem); a PR closed or moved during the repair gets no proposal; a
`database_unavailable` ending; the fork and bot-author check again when a run loads the PR; an `intent_step` before
each paid call; the approval read again right before the push; the publisher's activity-log check on a retry; ddra-10:
`edge_inputs_step`, the release-notes edge-input gate, after `gates_step` and before the policy step, evidence for
the proposal's card that never changes the route under `approve_first`). DBOS uses this to decide which saved
workflows a process may resume. Bump it when a deploy changes the order or set of steps a workflow calls, so DBOS never replays an old
run's saved steps against code that calls steps in a different order.

The release-notes gate (later within ddra-9) changes what `read_file` and `search_code` return for a changelog
file, and adds no step. A run resumed after that deploy keeps its saved model turns; its later model calls see the
cleaned text.

ddra-11 ([SETTINGS.md](SETTINGS.md)): every retry of an unclear publish reads the approval again before it writes
(a `decision_step` before each later `publish_step`), which changes the step order. In the same version,
`begin_round_step` records the run's account id (the owner of the App installation), and the model step reads the caps again on every attempt and
may record `{"refused": why}` in place of a turn (the round then ends `budget`).

**What a bump does to runs in flight.** DBOS resumes only workflows saved under the running version, so the new
process does not resume runs started under the old one. The reaper ends them: at start-up and then every minute,
`resume_active` finds each non-terminal run whose workflow is `PENDING` under another version and whose old executor
slot no live process holds, cancels the workflow and ends the run `FAILED workflow_version_retired` (or
`NEEDS_HUMAN` if the ledger shows a push or an attempted push). This includes runs parked for days waiting for an
approval, CI or a review: **a version bump fails every in-flight run.** Each one's PR gets the reaper's notice: its
proposal is edited to say ddra was upgraded and the run cannot continue, or a hand-over is posted. A run that ended
`FAILED` frees its PR, but
its head already has a run, so the same head is not picked up again by a webhook or the poller; a new head (a
rebase, a push), a close and reopen, or `ddra-live <repo> <pr>` starts a fresh run. In poll mode a PR that has had a
run, active or ended, is still followed: a new head on it (Dependabot rebased it) starts a run, as in webhook mode. To avoid losing work, deploy a bump when no run is
waiting, or accept that those PRs need one of those nudges. `tests/integration/test_upgrade_version.py` covers this
path; a rolling restart where the old process is still alive leaves its runs to it.

**Executor ids.** Each process claims a slot through a Postgres session advisory lock on
`ddra-executor:<name>:<n>`, the lowest free `n`, held for the life of the process. Its DBOS executor id is
`<name>-<n>`. A second live process gets another id, so it does not recover the first one's workflows. When a
process dies, Postgres drops its lock; the restarted process waits up to 5 s for slot 0, gets the same id back, and
DBOS recovers that executor's workflows. A second `ddra-serve` on the same database is refused at start by the
instance lock (`src/ddra/app/instance_lock.py`, [OPERATIONS.md](OPERATIONS.md) "One instance per database"); the
slots still separate `ddra-live` runs from the service. A dead second process's `PENDING` workflows are recovered by the live process on its next `resume_active` pass
(`workflow_health.recover_dead_executors`), so they do not wait for a process to take that slot again.
