# Spike results (Step 0)

Stack under test: Python 3.14.10, dbos 3.7.0, anthropic 2.20.0, psycopg 3.3.10, SQLAlchemy 2.1.10, Postgres 19.0 (docker `postgres:19`), Docker Desktop 29.9.3 arm64, macOS M1 Pro.

## A. DBOS kill/recover — PASS (2026-12-13)

`uv run python -m spike.dbos_kill harness` (thread count: `... threads`) — external ledger file, real SIGKILL, fresh process restart.

| Kill point | Finished steps re-run? | Interrupted step re-run? | recv deadline after restart |
|---|---|---|---|
| between step 1 and 2 (after checkpoint) | no (step_one ×1) | n/a | 20.0 s from first start (timeout 20 s) |
| inside step 2 (side effect done, no checkpoint) | no | **yes, step_two ×2** (at-least-once, as documented) | 20.0 s |
| during `recv_async` (5 s into a 20 s wait) | no | n/a | **20.0 s from the original start** — deadline survives |

- Workflow body code outside steps does re-execute on replay (our `recv_start` log line appeared twice) — only steps are memoized. Rule: no side effects outside steps.
- `recv_async` does not pin a thread per waiting workflow: 30 concurrent waiters = 8 → 15 threads (pool).
- DBOS 3.7.0 works on Postgres 19.0 (not stated in DBOS docs; observed).
- Harmless warning on restart: "Workflow already exists in queue: _dbos_internal_queue" when re-calling start with the same ID.

Consequence for the design: confirmed. Every GitHub write needs the ledger + reconcile, because an interrupted step does run twice.
The service later used synchronous `DBOS.recv`, not `recv_async` (see `docs/DECISIONS.md`, row "Waiting"), so the
thread count above does not apply to it.

## B. Real DepBench npm cases in the hardened sandbox, offline, arm64 — PASS (2026-12-13)

`uv run python -m spike.sandbox harvard-lil__js-wacz__41 chris48s__v8r__22`

| Task | Bump | Install (`npm ci --ignore-scripts`) | Bumped head + hidden tests | + human fix |
|---|---|---|---|---|
| chris48s__v8r__22 | js-yaml 3.14.0 → 4.0.0 | ok, 10 s (163 s first time: image pull) | **fails** (rc 3) | **passes** (0.7 s) |
| harvard-lil__js-wacz__41 | glob 8.1.0 → 10.3.3 | ok, 6 s | **fails** (rc 1) | **passes** (2.2 s) |

Hardening probe inside the test container (`--network none`): uid 10001, CapEff 0, NoNewPrivs 1,
read-only root, repo parent writable, outbound HTTPS and DNS blocked (EAI_AGAIN), 0 secret-like env vars,
in-container `timeout` kills a hung command (rc 124).

Findings that change the design:
- **Mount the volume one level above the repo** (`/sandbox`, repo at `/sandbox/repo`). js-wacz's test writes
  `../tmp.wacz`; with the repo at the volume root that path hit the read-only root and the test hung
  ("cancelledByParent"). Real repos write outside their folder.
- **The human fix never edits package.json or the lockfile in any of DepBench's 67 npm/yarn/pnpm tasks**
  (the solution manifest patch equals the bump patch in 67/67). Our "agent may not edit manifests" rule costs no cases.
- Package-manager split of the 67: 29 npm lockfile, 30 yarn, 8 pnpm. Release 1 is npm-only → 29 candidates
  - Corrected in Release 2: 29 counted repos that *have* an npm lockfile. Only 20 tasks have a bump that changes it
    (9 more change package.json only). The real corpus is built from those 20; see `benchmarks/real/manifest.json`.
  ("68 npm" from the planners was wrong).
- `--ignore-scripts` did not break either case (js-wacz has one package with an install script, `nice-napi`, unused by the tests).
- DepBench images are old Node (12–24, bullseye). We use the task's pinned image; images are ~1 GB each on first pull.

## C. Real-model repair — PASS (2026-12-13)

`uv run python -m spike.repair <task> --max-usd 2` — `claude-sonnet-5-5`, effort `medium`, hand-written loop,
5 strict tools, server-side refusal fallback on, prompt caching on. Graded outside the agent with DepBench's hidden tests.

| Task | Visible tests before | Agent edits | Visible after | Hidden tests | LLM calls | Tool calls | Cost |
|---|---|---|---|---|---|---|---|
| chris48s__v8r__22 | **pass** (bump not caught by CI) | `src/cli.js`: `safeLoad` → `load` (= human fix) | pass | **pass** | 3 | 3 | $0.012 |
| harvard-lil__js-wacz__41 | fail | `index.js`, `index.test.js`: `glob.sync` → `globSync` | pass | **pass** | 3 | 6 | $0.026 |

Total paid spend in the spike: **$0.079** (incl. one run lost to a grading bug, $0.041).

Findings that change the design / plan:
- **Cost is ~10–30x below the planners' estimate** ($0.01–0.04 per repair vs $0.3–0.9). Prompt caching works
  from call 2 (cache reads grow every call). The $50 cap allows many repeats; small cases are cheap, big ones need measuring.
- **Corpus filter needed: "visible tests fail on the bump".** In v8r the bump breaks real behaviour but the repo's own
  tests stay green, so a real Dependabot PR would have had green CI and our service would never trigger. Keep such
  cases as a separate "silent break" set (interesting for the README), not in the trigger corpus.
- **Agents fix test files too** (js-wacz test imported `glob`). Grading rule: files the hidden tests replace are
  taken from the hidden patch; the agent's source change is graded against the human's tests.
- **Container paths leak into the agent's input** (test output says `/sandbox/repo/...`); the agent then calls tools
  with absolute paths. Tools now map `/sandbox/repo/` to repo-relative; any other absolute path is still refused.
- Thinking blocks replayed verbatim; no refusals; no `max_tokens` stops.

## D. Live GitHub — PASS (2026-12-13)

Scratch repo `ivgenich/ddra-scratch` (public): YAML loader on js-yaml 3, CI with a "privilege probe" step
(prints event, actor, triggering_actor, and only present/absent for `DDRA_PROBE_SECRET`).

| Run | Triggered by | Probe secret |
|---|---|---|
| Dependabot PR #1 (js-yaml 3.14.1 → 5.6.0), first run, before the secret existed | dependabot[bot] | absent (not yet set) |
| Same run, re-run by the repo owner after setting the secret (Actions + Dependabot stores) | ivgenich | **present** |

Findings:
- Dependabot opened a real failing PR within a minute of the push (`yaml.safeLoad is not a function`): our live test case.
- **A human "Re-run" of a Dependabot PR's CI runs with secrets.** So a person clicking re-run on a PR that
  carries an agent commit exposes secrets too, not only the agent's push. Goes into THREAT_MODEL.md.
- `@dependabot recreate` got no reaction in 10 minutes. A fresh Dependabot-triggered run with the secret set was
  not observed in the spike.
- Retry and stale-head responses: measured in D.1 below.
- What a commit made by our GitHub App triggers, and with which secrets: measured later with the service itself
  (`ddra-live`), not spike code. The App's push started a `pull_request` run with "Secret source: Actions", and
  the probe secret was present. Record: `results/live/ddra-scratch-pr1.json` (field `ci_on_our_commit`).

### D.1 `createCommitOnBranch` semantics (user token, throwaway branch; same API the App will call)

`uv run python -m spike.github ivgenich/ddra-scratch` — raw responses saved to `out/github_fixtures/`.

| Request | GitHub's answer |
|---|---|
| Commit, correct `expectedHeadOid` | HTTP 200, new commit, **signed and verified**, committer `GitHub` |
| **Identical request again (a retry)** | **HTTP 200** with `errors[0].type = STALE_DATA`, `data.createCommitOnBranch = null` — no second commit |
| `expectedHeadOid` that does not exist | HTTP 200, error "No commit exists with specified expectedHeadOid" |
| Same file contents again, on the new head | **Succeeds and creates an empty duplicate commit** |
| Reconcile: commits on branch with parent = old head and trailer `Ddra-Op: <key>` | found the first commit |

Findings that change the design:
- **Errors come back as HTTP 200.** The publisher must read `errors[].type`; a status-code check would record a
  failed write as success. `STALE_DATA` is the "someone moved the branch / we already wrote" signal.
- **Retrying with a fresh head would duplicate.** GitHub does not dedupe identical content. So the ledger rule
  "after any unclear answer, reconcile first (parent + op-key trailer), never re-read the head and resend" is
  mandatory, not a nicety. The kill matrix in `tests/faults/` tests this on a fake GitHub.
- Signed commits come for free; commit SHA is not predictable before the call, so reconcile by trailer, not SHA.
