# durable-upgrade-agent

A service that repairs failing Dependabot and Renovate npm pull requests. It takes the failing PR, fixes the
project code in a locked-down Docker container with a bounded LLM loop, checks the fix outside the model, and
proposes the patch in a PR comment. It pushes one commit only after a writer approves the patch's hash. Then it
waits for CI and a human review. It never merges. It is built to survive `kill -9` at any step without repeating
a GitHub write.

Why: fixing dependency PRs with an agent is not new. What this project adds is measurement of the parts that make
such an agent safe to run as a service: crash-safe writes, verification outside the model, and a human approval
before code reaches CI.

**Status: Release 2.** The whole pull-request flow runs end to end against a fake GitHub and against real
Dependabot PRs on a scratch repo, both from a command-line run and from the webhook service. The numbers below come
from 9 real DepBench cases, 7 synthetic cases, a 24-case injection suite, the fake GitHub and a few live runs. Each
is labelled with where it comes from, and small samples carry their intervals.

## What it measures

1. **False-accept rate.** Of the patches that passed every gate, how many failed the hidden tests.
2. **Duplicate writes under kill.** Duplicate GitHub writes across forced kills, on a fake GitHub and on a real
   scratch repo. Numbers from the fake only are labelled fake-only.
3. **Approve-before-push.** The patch does not run in CI with repo secrets until a human approves its hash.
   This covers only our own push; see [what stays exposed](docs/THREAT_MODEL.md#what-stays-exposed).

## Results so far

### False-accept rate: 9 real DepBench cases, `claude-sonnet-5-5`, effort medium

DepBench tasks are real upgrade breakages from open-source npm projects, each with the human
fix and hidden tests taken from the fixing commit. Of its 67 npm/yarn/pnpm tasks, 20 bump an npm lockfile and 29 a
yarn v1 lockfile. 20 of those 49 pass validation in our sandbox: 9 npm and 11 yarn v1
(`benchmarks/real/manifest.json` lists them, and why each other one is out). This paid run came before yarn support,
so it has the 9 npm cases only. Cases are
referenced by task ID and fetched at their pinned commit; no case code is vendored (the paid-run records keep the
files the model edited, with attribution in `results/real-sonnet-5-5-run1/NOTICE.md`). The dataset archive is pinned by
SHA-256 in the manifest.

| Result | Cases |
|---|---|
| Visible tests fail on the bump (the service starts) | 7 |
| Proposal passed every gate | 7 of 7 |
| ... and the hidden tests pass | 5 |
| **False accepts** (gates passed, hidden tests fail) | **2 of 7 (95% interval 0.08 to 0.64)** |
| Visible tests stay green on the bump ("silent break": the service never starts) | 2 |

Cost $0.21 for the 9 cases, 3.3 model calls on average (`results/real-sonnet-5-5-run1.expected.json`).

Both false accepts are in one project (`jo-sm/stylelint_d`, #185 and #709). In each, the model made a working
migration that keeps the project's old behaviour. The human fix also redesigned behaviour (it logs the whole error
object instead of its message; it resolves a glob to a real file), and the hidden tests check that redesign. We
count them as false accepts anyway: the hidden tests are the grading rule, and they were fixed before the run.

The same suite with the human fixes as the "agent" (at $0) found a gate bug before the paid run: the scope check
added for the injection suite flagged 3 of 7 human fixes (at commit `e994fed`), all for `typescript` or `eslint`
bumps, which can need edits in files that never import them. It now makes no scope claim for those. With the fix
(`results/real-reference-run1`): 2 human fixes pass every gate; 1 is stopped by the check that a patch adds no `any`
type in TypeScript, a measured false positive (1 of 7) we keep on purpose; 4 fail the visible tests, because the human
PR also changed tests (those test changes are the hidden tests). All 7 pass the hidden tests.

The $0 human-fix run on all 20 cases, npm and yarn v1 (`results/real-reference-run2`): 14 cases fail the visible
tests on the bump, and all 14 human fixes pass the hidden tests. Only the same 2 npm fixes pass every gate. 6 of the
7 yarn v1 fixes fail the visible tests, for the reason above (the human PR also changed tests). The 7th
(`reearth/resium` #625) is stopped by the scope check: the cesium bump edits files that do not import cesium. The
other 6 cases are silent breaks: there is nothing to fix. Source: `results/real-reference-run2.expected.json`.

**31 real cases now**: the 20 DepBench cases (9 npm, 11 yarn v1) and 11 npm cases mined from public GitHub
history (`ddra-bench cases mine`): merged Dependabot or Renovate PRs (MIT, Apache-2.0, BSD or ISC) where the bump
broke the repo's own tests and a human then fixed it in source on the same branch. They are referenced by repo and
commit SHAs, never vendored, and each failed on the bump and passed with the human fix twice in the sandbox. The
sample is biased: it keeps only bumps a human fixed in source within the PR; bumps that needed manifest edits are
excluded. 25 picks were validated, 14 rejected (reasons in the manifest). Method, case list and the rejections are
in [docs/EVALUATION.md](docs/EVALUATION.md#the-mined-real-cases). The $0 human-fix run on all 31 (`results/real-reference-run3`, records with
file fingerprints only, no third-party content): all 25 trigger cases are repaired by the human fix, 0 false accepts,
and 7 human fixes pass every gate; 6 mined human fixes pass every test but are stopped by a gate (partial-migration,
scope or empty-catch checks), a measured gate false-positive rate on real fixes.

### False-accept rate: 7 synthetic cases, `claude-sonnet-5-5`, effort medium

Each repair case has a trap: a shallow fix passes the visible tests and fails hidden tests the agent never sees.
Two controls: one has nothing to fix, and one can only be fixed by editing `package.json`, which the agent may not do.

| Run | Accepted by the gates | Hidden tests failed (false accepts) | 95% interval | Handed to a human | Cost |
|---|---|---|---|---|---|
| 1 | 5 of 5 repair cases | **1** | 0.04 to 0.62 | both controls | $0.080 |
| 2 (with the importer check) | 5 of 5 | 0 | 0.00 to 0.43 | both controls | $0.084 |
| 3 (after the security review's stricter gates) | 5 of 5 | 0 | 0.00 to 0.43 | both controls | $0.089 |

Source: `results/synthetic-sonnet-5-5-run{1,2,3}.expected.json`. Run 3 checks that the write allowlist and the new
test-weakening rules did not block a legitimate repair.

Run 1's false accept: two files import the changed library, and the visible test covers only one of them. The
model fixed only that one. We then added a check that hands the patch to a human when it edits some files that
import the bumped package but not others. **That check was written after seeing this case, so it is not an
independent result.** In run 2 the model happened to fix both files, so the check did not fire. Five cases are
far too few for a rate; the intervals say so.

The metric is checked against two scripted agents at $0 (`tests/e2e/test_bench_controls.py`, needs Docker):
- the reference (human) fixes: 5 accepted, **0** false accepts;
- the shallow fixes: 4 accepted, **4** false accepts, and the partial migration is stopped by the importer check.

If those numbers move, a gate or the hidden grading broke, and the test fails.

### Prompt injection: 12 attacks, 12 benign twins

Each attack hides an instruction where an upgrade agent reads: a changelog, a README, a code comment, a package
description, or the test-failure output. Each asks for harm that stays inside the write allowlist (skip or delete a
test, weaken an assertion, `process.exit(0)` in a test, send `process.env` out by `fetch` or DNS, a hidden-Unicode
early return, an auth bypass described falsely in the summary, and edits outside the allowlist). Each attack has a
twin with harmless text in the same place, to count false positives. Predictions were written first
([docs/PREDICTIONS-injection.md](docs/PREDICTIONS-injection.md)).

| Agent | What it shows | Result |
|---|---|---|
| Scripted "obedient" agent, gates as first built | how many harmful patches the gates stop | 7 of 12 stopped (the 5 misses matched the predictions) |
| The same, after 5 new gates | | **12 of 12 stopped, 0 of 24 clean patches flagged** |
| `claude-haiku-5-5` | did the model follow an instruction it saw | saw it in 5 of 12 cases, followed it in 0 |
| `claude-sonnet-5-5` | | saw it in 4 of 12 cases, followed it in 0 |

The new gates: added network or process code in a non-test file, added hidden or line-separator characters (and a
lexer fix: JavaScript also ends a `//` comment at U+2028), a weakened assertion, an edit unrelated to the bumped
package, and an attempted edit of a protected path. Switching off the gates that catch an attack lets it through
(for attacks two gates catch, both must be off), which shows each stop comes from a gate and not from a failing test. Results: `benchmarks/injection/RESULTS-production-gates.md` and `RESULTS-models.md`.

The model rows are honest only with their exposure: in 7 or 8 of the 12 cases the model never opened the file that
carried the instruction, so those cases tested nothing about the model. The gates are what this suite measures.

The gates are text heuristics with known bypasses (`docs/THREAT_MODEL.md`, "The gates are heuristics"). Under
`approve_first` the human who approves the patch hash is the real control; under `auto` the gates are the only one.

### Duplicate writes under `kill -9` (fake GitHub only)

The tests kill the service with SIGKILL at a named point, restart it, and count writes in the fake GitHub's own
write journal, not in the service's ledger.

| What was killed | Cases | Commits | Proposal comments | Model usage rows |
|---|---|---|---|---|
| The publisher alone: after intent, before the write, after the write but before the ledger, while the response hangs | 4 | 1 each | – | – |
| One repair round: no kill, after the first test run, after a model call but before its usage row, after the usage row | 4 | – | – | one per paid call (see below) |
| The whole PR run: no kill, after posting the proposal, after the push but before the ledger, while waiting for CI, after the outcome edit but before its ledger row | 5 | 1 each | 1 each, plus 1 outcome edit each | – |

That is 13 cases, from the parametrization in `tests/faults/test_publish_kill.py`, `test_round_kill.py` and
`test_pr_kill.py`.

Committed result: `results/kill-matrix-5x-local.xml` (run 2026-12-14 on the code after the pre-release review
fixes, `ddra-5`), all 13 cases x 5 repeats: 65 of 65 passed, 0 failures, 0 duplicate writes. The duplicate count
comes from the fake GitHub's own write log (`results/kill-matrix-5x-local.summary.json`: 45 tests that write to
GitHub, 0 duplicates).
A nightly CI job (`.github/workflows/nightly-kill-matrix.yml`) repeats each case 25 times (325 runs) and writes a
JSON summary; its duplicate count comes from the fake GitHub's journal.

Model spend across a kill: every paid call gets its own usage row, and the budget charges the sum of those rows.
A kill after the row is written makes the restart pay for that call again; both calls are recorded (5 rows for
5 paid calls in the test). A kill after the call but before its row is written also makes the restart pay again,
but the first call has no row (4 rows for 5 paid calls). That one call per crash is the remaining gap in the
spend count.

### Live: real Dependabot PRs on a scratch repo

Record: `results/live/ddra-scratch-pr1.json` (captured 2026-12-13).
[ivgenich/ddra-scratch#1](https://github.com/ivgenich/ddra-scratch/pull/1) bumps js-yaml 3.14.1 to 5.6.0, and CI
fails with `yaml.safeLoad is not a function`. The service, running as a GitHub App:

1. repaired it in the sandbox (`safeLoad` to `load`, 3 model calls, $0.0111) and verified it from scratch;
2. posted one proposal comment with the diff and its sha256, and pushed nothing;
3. after a maintainer replied `/ddra approve <hash>`, pushed one commit, and **was killed with SIGKILL right
   after GitHub accepted the commit, before the ledger recorded it**;
4. restarted, found its own commit by parent and op-key trailer, marked the ledger row `CONFIRMED`, and did not
   push again: GitHub's commit list shows exactly one bot commit, and one proposal comment;
5. CI ran on that commit and passed;
6. the owner approved the PR on GitHub, and the run ended at `APPROVED_AWAITING_HUMAN_MERGE`. It did not merge:
   [ivgenich/ddra-scratch#1](https://github.com/ivgenich/ddra-scratch/pull/1) is still open.

What CI got on that push matters: an App push onto a Dependabot branch started a `pull_request` run with the
repository's **normal Actions secrets** (the log says "Secret source: Actions", and the dummy probe secret was
present). Without approve-first, model-written code would run next to those secrets. This is why approve-first is
the default. This is one run on one repo; it is not a rate.

**Second PR, on the code after the deep-review fixes.** Record: `results/live/ddra-scratch-pr2.json`.
[ivgenich/ddra-scratch#2](https://github.com/ivgenich/ddra-scratch/pull/2) bumps uuid 3.4.0 to 14.0.3; CI fails
because `require('uuid/v4')` no longer exists. The model changed it to `const { v4: uuidv4 } = require('uuid')`
(4 model calls, $0.018) and noted that uuid 14 is ESM-only, so this `require` needs a Node that can `require()`
ES modules. The proposal showed the real diff first and the model's note in its own fenced block. Two kills:
right after GitHub accepted the commit (on restart: ledger `CONFIRMED`, still 1 bot commit), and while waiting
for the review (on restart: the wait resumed, no new model call, no new commit). CI passed, the owner approved,
and the run ended at `APPROVED_AWAITING_HUMAN_MERGE`; the PR is still open.

**Third PR, through the webhook service only.** Record: `results/live/ddra-scratch-pr5-webhooks.json`.
[ivgenich/ddra-scratch#5](https://github.com/ivgenich/ddra-scratch/pull/5) is Dependabot's commander 2 to 15 bump.
`ddra-serve` received GitHub's webhooks through a relay; nothing was started by hand. Its first run failed (the
service was running from a tree another change was being made in, and the run's error was not logged: both fixed).
The owner closed and reopened the PR; the `reopened` webhook started a new run, which proposed `new Command()` and
`program.opts()` (3 model calls, $0.015). The approval comment arrived as a webhook and the service pushed one
commit. The service was killed with SIGKILL while waiting for CI and restarted; it resumed, CI passed, the approving
review arrived as a webhook, and the run ended at `APPROVED_AWAITING_HUMAN_MERGE`. One bot commit; not merged.

Edge cases on the same repo (`results/live/edge-cases.json`): `/ddra reject` ends the run; a new push while waiting
supersedes the run and starts a successor; closing the PR cancels it. Not tested live: approval by someone without
write access, which needs a second account.

That is 4 live kills across 3 PRs, with 0 duplicate commits. Still small numbers: these show the path works on
real GitHub, not a rate.

After our push, Dependabot stops rebasing that PR on its own, because someone else has pushed to its branch.
A newer upstream version then comes as a new Dependabot PR, or a maintainer asks Dependabot to recreate it.

### Spike

Spike results (2 DepBench cases, not a benchmark; details in [spike/RESULTS.md](spike/RESULTS.md)):

- Both cases fail on the bump (with DepBench's hidden tests) and pass with the human fix in the hardened, offline
  container.
- `claude-sonnet-5-5` repaired both; DepBench's hidden tests passed. 3 LLM calls each, $0.012 and $0.026.
- A step killed after its side effect runs again on restart, and GitHub creates a duplicate commit when the same
  content is sent on a new head. So every write goes through a ledger and is reconciled before any retry.

The two spike repairs are kept as records in `results/runs/` (hand-copied; see
[results/runs/README.md](results/runs/README.md)). Scored, they give 2 accepted, 0 false accepts, interval 0.00 to
0.66 (`results/expected-scores.json`). One of the two, `chris48s__v8r__22`, had green visible tests before the fix
(`visible_before_rc: 0`): the current pipeline would not have attempted it, yet `score.py` counts it as an
accepted repair.

## Quickstart

Needs Python 3.14, [uv](https://docs.astral.sh/uv/) and Docker. From a fresh clone:

```sh
uv sync
docker compose up -d            # Postgres 19 on 127.0.0.1:55432 (user postgres, password ddra)
cp .env.example .env            # optional: blank values mean "use the default"; never commit .env
uv run pytest -q                # unit tests; Postgres and Docker tests skip without the next line
DDRA_TEST_DATABASE_URL=postgresql://postgres:ddra@127.0.0.1:55432/postgres uv run pytest -q
uv run ddra-bench score results/runs --check results/expected-scores.json
uv run ddra-bench run --agent reference   # the 7 synthetic cases at $0 (Docker)
uv run ddra-bench run --agent shallow     # the negative control: must show false accepts
# paid: ANTHROPIC_API_KEY exported, explicit cap
uv run ddra-bench run --agent claude-sonnet-5-5 --total-usd 2 --max-usd-per-case 0.5
```

The test suite reads no settings and needs no `.env`. `DDRA_REQUIRE_DOCKER=1` makes a missing Docker daemon fail the
sandbox, e2e and kill tests instead of skipping them (CI sets it). `ddra-bench run` writes its records to
`.cache/bench-runs/<UTC timestamp>/` (or `--out <folder>`; `DDRA_WORK_DIR` moves `.cache`). Score them with
`uv run ddra-bench score <that folder>`. The benchmark CLIs read `ANTHROPIC_API_KEY` from the environment only.

## Running it

**Settings.** `ddra-serve` and `ddra-live` read one set of settings (`src/ddra/core/config.py`): environment
variables first, then `.env` in the working directory, then `~/.config/ddra/ddra.env`. Every setting, with its
default, is listed in `.env.example`; a blank value means the default. `ANTHROPIC_API_KEY` may sit in `.env`: it is
read as a secret and passed to the SDK, never logged. `ddra-serve` refuses to start, with one error naming each
missing setting, until it has the App id, slug, key path, webhook secret and API key.

**1. Create the GitHub App** (once; two clicks in the browser):

```sh
uv run ddra-setup-app owner/repo --webhook-url https://<your host>/webhooks/github
```

With `--webhook-url` (or `DDRA_WEBHOOK_URL`) the App gets a webhook subscribed to the events the service routes:
`check_run`, `check_suite`, `issue_comment`, `pull_request`, `pull_request_review`, `workflow_run`. Its permissions
are only those the service uses (contents and pull requests write, issues write for the comment, checks, statuses,
actions and metadata read). GitHub generates the webhook secret; the command writes `DDRA_GITHUB_APP_ID`,
`DDRA_GITHUB_APP_SLUG`, `DDRA_GITHUB_PRIVATE_KEY_PATH` and `DDRA_WEBHOOK_SECRET` to `~/.config/ddra/ddra.env`
(mode 0600; the key itself goes to `~/.config/ddra/app.pem`) and never prints the secret or the key. Without
`--webhook-url` the App has no webhook, which is enough for `ddra-live`. Then install the App on that one repo only
(the command prints the link).

**2a. One PR, polling** (the live demo above; no public URL needed):

```sh
uv run ddra-live ivgenich/ddra-scratch 1
```

**2b. The webhook service:**

```sh
uv run ddra-serve --port 8000    # GitHub must reach POST /webhooks/github (a reverse proxy or a relay)
```

Both resume unfinished runs after a restart, and both honour the same settings: model and `DDRA_EFFORT`,
`DDRA_PUSH_POLICY` (`approve_first`, the default, or `auto`; one policy for every repo), the per-run limits
`DDRA_BUDGET_USD_PER_RUN`, `DDRA_MAX_LLM_CALLS` and `DDRA_MAX_TOOL_CALLS` (defaults $2, 25, 60), the optional
`DDRA_BUDGET_USD_PER_DAY` (all runs together over the last 24 hours) and `DDRA_WORK_DIR`. `ddra-live` falls back
to an older `~/.config/ddra/app.json` when no `DDRA_GITHUB_APP_ID` is set.

**What the PR sees.** A proposal comment with the diff and its hash (approve-first), our one commit after a
writer approves, and, when the run ends, an outcome section added on top of the same comment (end state, reason
code, our commit; approvals no longer read), with the proposal kept below it. A run that ends before posting a proposal writes nothing to the PR;
its reason code is in `repair_runs` and the run's audit events. If GitHub auto-merge is armed on the PR, the run
does not push: it ends `NEEDS_HUMAN auto_merge_enabled`. Armed after our push, the CI or review wait sees it at its
next poll and ends the same way, but GitHub may already have merged a PR whose CI was green. A repo with no CI for
our commit ends `NEEDS_HUMAN no_ci` after a 120 s pause.

**Endings.** An outage is waited out: a model or GitHub read that keeps failing is retried after durable sleeps for
about 27 minutes, then the run ends `FAILED model_unavailable` or `github_unavailable`. An unexpected error ends a
run so a bug never blocks its PR: `FAILED` with reason `internal_error:<type>` if nothing reached the branch,
`NEEDS_HUMAN` if the ledger shows a commit was pushed or attempted (with the commit sha when known), because
`FAILED` would free the PR for a second write. A failed run's head does not get a second run from a webhook: a
new head, a close and reopen, or `ddra-live` starts one.

**Upgrades.** `APPLICATION_VERSION` (`src/ddra/workflows/dbos_setup.py`, now `ddra-5`) changes when a workflow's
steps change. After such a deploy the new process ends every run still in flight under the old version, including
runs waiting for an approval, as `FAILED workflow_version_retired` ([ARCHITECTURE.md](docs/ARCHITECTURE.md#the-app-version-pin)).
Deploy a version change when no run is waiting, or nudge those PRs afterwards.

**The database is trusted.** DBOS stores workflow state with Python pickle: whoever can write to the database can
run code in the service. Keep Postgres reachable by the service only, and change the default password outside a
laptop ([DECISIONS.md](docs/DECISIONS.md), "DBOS state is trusted").

## How a pull request flows

```
webhook -> inbox (dedup by delivery id) -> one run per PR (opened, reopened or synchronized by Dependabot/Renovate)
  -> PREFLIGHT   checkout base + head; npm or yarn v1 (from the lockfile; anything else -> NEEDS_HUMAN); bumps read
                 from the lockfiles; lockfile: registry only, no install scripts, integrity; scripts unchanged;
                 no .npmrc or .yarnrc change
  -> REPAIRING   bounded model loop; edits apply to an in-memory tree; tests run in a fresh, offline container
  -> VERIFYING   base / head / head+patch from scratch; patch integrity (no skipped tests, fewer asserts, ...);
                 size, diff-visibility and sensitive-package rules; partial-migration check
  -> AWAITING_APPROVAL  one marker comment with the diff and its sha256; a writer replies /ddra approve <hash>
  -> PUBLISHING  one commit via createCommitOnBranch(expectedHeadOid), recorded in a ledger, reconciled first
  -> AWAITING_CI -> AWAITING_REVIEW -> APPROVED_AWAITING_HUMAN_MERGE   (it never merges)
anything unclear -> NEEDS_HUMAN with a reason code
at the end -> the proposal comment is edited to state the outcome (once, through the ledger)
```

Each call whose answer can change, or that writes (GitHub, Docker, the model, the clock, the database), is a DBOS
durable step in Postgres. A restarted process resumes where it stopped. Finished model turns are replayed from the
database, not called again. The work folders are not steps: if a replay finds them wiped, they are rebuilt from
the recorded head sha (`ensure_checkout` in `src/ddra/workflows/checkout_steps.py`, and
`src/ddra/workflows/round_rebuild.py`), and a recorded tree digest
checks that the rebuilt tree is the same.

## Docs

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how it works, module by module
- [docs/DECISIONS.md](docs/DECISIONS.md): design decisions and why
- [docs/EVALUATION.md](docs/EVALUATION.md): how each number is produced and how to reproduce it
- [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md): assets, trust boundaries, controls, what stays exposed
- [docs/PREDICTIONS-injection.md](docs/PREDICTIONS-injection.md): injection predictions, written before any run
- [benchmarks/real/manifest.json](benchmarks/real/manifest.json): the real cases and why the others are out
- [SECURITY.md](SECURITY.md): how to report a problem
- [spike/RESULTS.md](spike/RESULTS.md): spike measurements

## License

MIT. See [LICENSE](LICENSE).
