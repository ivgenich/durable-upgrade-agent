# Shadow mode

Shadow mode runs the repair on new, real Dependabot PRs in public repositories, does not send the result to them,
and later grades it against what the repository's own people did. It never posts, pushes or opens anything there.

## Why

The real-case numbers in [EVALUATION.md](EVALUATION.md) come from 30 cases, and only 17 have hidden tests. Mining old
PRs has run dry (round 2: 2,024 PRs screened, 0 new valid cases). Shadow mode adds cases as they happen, every night.

## Why the sample is not chosen after the fact

- **Registered before any repair.** Each night a job finds new PRs and writes each one to a ledger (`results/shadow/ledger.jsonl`
  on the `shadow-results` branch) as a frozen snapshot: repository, PR, base and head commits, the failed check
  names, the package and versions, the licence. That commit is pushed before any repair starts. The repair job reads
  only cases already on that branch.
- **Append-only.** The publish step refuses a ledger that changed or dropped a published line, and refuses to
  overwrite a published patch. The code refuses a second repair of a case, a repair of an unregistered case, and a
  repair after the case was graded (`src/ddra/shadow/ledger.py`).
- **Rules fixed before results.** Discovery reads only what GitHub shows before any repair: PR state, authors,
  licence, the bot's diff, `package.json`, check results. When there are more PRs than the per-night screen cap,
  they are taken in SHA-256 order of `owner/repo#pr`, not by choice. Every pass logs how many PRs it saw and why
  each was left out (`results/shadow/passes.jsonl`).
- **Every case stays counted.** Cases the humans closed, never fixed, or fixed without test changes get a label
  and stay in the counts. Cases left unrepaired (cap reached, build failed) stay too.
- **Nothing runs again after the fix is seen.** The grade uses the patch stored at repair time.

We never post our patch to the PR, comment on it or contact its authors. The patches are public, though: each
night's repair results, with every patch that is kept, go to the public `shadow-results` branch before the case is graded. A
maintainer who found that branch could in principle see a patch before fixing their PR; nothing suggests one has,
but the grade cannot rule it out.

## Which PRs count

An open, non-draft PR by Dependabot, opened in the last 24 hours, in a public JavaScript or TypeScript repository
(not a fork, not archived) with an MIT, Apache-2.0, BSD, ISC or 0BSD licence. Only Dependabot has pushed to it
(no human fix yet). It bumps one named package (no grouped updates). Its head checks failed, and at least one
failed check is a test job by name (see below). The bump changes one npm or yarn v1 lockfile and `package.json`
files, nothing else. The `test` script looks like it runs offline. Apart from the test-job rule, these are the
miner's rules ([EVALUATION.md](EVALUATION.md#the-mined-real-cases)), applied to open PRs. At most one case per
repository: a repository that already has a case in the ledger is skipped on every later night, whatever the PR.

**When the new rules start.** The test-job rule and the repository rule below came in with commit 9041fd0, and the
lockfile host check with commit c2d37db. A pass uses them when the `code_version` it records in
`results/shadow/passes.jsonl` includes 9041fd0 (`git merge-base --is-ancestor 9041fd0 <its commit>`): from the
nightly run after the merge on. Earlier passes used the old rules. To get the commit from `code_version`, drop the
`git:` prefix and any `-dirty` suffix; what is left is `git describe` output, so take the hash after the last `-g`
(`v1.2-3-gabc1234` gives `abc1234`), or use it as is when it is a bare hash or a tag. A `-dirty` pass ran with
local changes, so its code is that commit plus edits. A pass whose `code_version` starts with `sha256:` ran without
git and cannot be placed. All 20 cases registered on 2026-12-17 (three
passes) are among them.

**Test-job rule.** Discovery reads the head's check runs before any other REST call. It keeps
a PR only when a check run that failed (failure, timed out, startup failure) has a test-like name: a word such as
test, spec, jest, vitest, unit or e2e (`src/ddra/shadow/failed_tests.py`). A PR with no failed check run is
dropped, and so is one whose failed checks have names that do not say. The drop reason is
`no failed check is a test job`. The rule misses a test job whose name is only "build" or "CI". At most 3
pages of check runs (300) are read; when GitHub says there are still more and none read is a failed test job, the
PR is dropped as `no failed check is a test job: check runs incomplete`.

Before, the rule was the miner's: a PR was dropped only when every failed check was a lint, format or typecheck
job, so unclear names and an empty list were kept. Cases registered under the old rule stay in the ledger as
registered. Of the 20 cases registered on 2026-12-17, 4 had a failed check with a test-like name.

**Repository rule.** Before, the one-per-repository rule held within one night only, so a repository could get a
second case on a later night. Now discovery skips any repository with a case in the ledger. The drop reason is
`repository already has a case in the ledger`. This is for good: a repository stays skipped even when its only case
never reached the model (install failed, host blocked, never repaired). We chose this so one repository cannot
weigh more in the sample. Two such second cases were registered on 2026-12-17; they stay in the ledger.

Python PRs are not included yet: the sandbox builds real Python cases only from DepBench, not from a live PR.

## What it never does

- It never comments on, pushes to, labels, stars or forks another person's repository, and never opens an issue
  or PR there. The GitHub App is not used.
- It reads GitHub only through public search and GET requests (GraphQL queries, never a mutation), with the
  workflow's own read-only token. It waits and retries on GitHub's rate limits, as the miner does.
- Repository code runs only inside the offline sandbox, the same one the benchmark uses, under gVisor (`runsc`).
  The repair and grade jobs install gVisor the way [LINUX.md](LINUX.md) does and set
  `DDRA_SANDBOX_RUNTIME=runsc` and `DDRA_REQUIRE_SANDBOX_RUNTIME=runsc`: if Docker has no `runsc`, the step stops
  instead of running repository code under plain `runc`. gVisor has run on a GitHub-hosted runner: run 49987789927
  printed `sandbox runtime: runsc` with `DDRA_REQUIRE_SANDBOX_RUNTIME=runsc` set. If it cannot run, the job fails
  rather than run without it.
- The API key is set only in the repair step's environment. The sandbox containers get no host environment
  variable (`src/ddra/sandbox/docker_runner.py`), so neither the key nor a GitHub token reaches repository code,
  and the grade job's sandbox step has no token at all.
- What it publishes on `shadow-results` carries a `NOTICE.md`: the patches are diffs against MIT, Apache-2.0, BSD,
  ISC or 0BSD projects, each case record names its repository and licence, and copyright stays with the authors.

## Steps

| Step | What | Cost |
| --- | --- | --- |
| Discover | `uv run ddra-bench shadow discover` (add `--dry-run` to write nothing) | $0 |
| Repair | `uv run ddra-bench shadow repair`: the benchmark's repair path on the frozen head, in the sandbox | Paid, off by default |
| Grade | `uv run ddra-bench shadow grade`: for each repaired case, later (see below) | $0 (sandbox, no model) |
| Report | `uv run ddra-bench shadow report`: `results/shadow/summary.json` and `summary.md` | $0 |

## How a case is graded

The grade step looks again at each repaired case that has no grade yet. No model is called, and the repair is not
run again: the grade uses the patch stored at repair time (`results/shadow/patches/`, checked against the
`patch_sha256` in its repair line).

- **Still open, or GitHub could not be read:** nothing is written; the next night looks again.
- **A human fixed it on the same PR, on our frozen head, and changed test files:** the case is built as a mined
  case is ([EVALUATION.md](EVALUATION.md#which-real-cases-have-hidden-tests)): the test files the human changed are
  the hidden tests. The case counts only if, in the sandbox, the frozen head fails those tests and the human fix
  passes them, twice each (the hold-out 2 rule). Then our patch plus the hidden tests decide: `correct` or
  `incorrect`. A patch that passes once and fails on the repeat is `incorrect`: the human fix passed every time on
  the same case. A repair that left no patch (it handed over, ran out of budget, failed, or kept no patch because
  it carried too much upstream text) is `incorrect` on a gradeable case, so failed repairs stay in the rate.
- **Anything else** is `not_gradeable`, with the reason kept: closed or superseded with no fix, merged as it was, a
  fix with no test change, a fix out of scope, a case not valid in the sandbox.

The grade reads GitHub in one step (the PRs' fates, into a cache) and runs the sandbox in the next, offline over
that cache, so no GitHub token is in the environment while repository tests run.

Each grade is one line in the ledger, written once, plus an evidence file under `results/shadow/grades/`. The
report counts every registered case: correct, incorrect, not gradeable (by reason), pending, could not install
(the sandbox install failed; no grade yet), lockfile host blocked (see below; no grade), and not repaired.
"Correct among gradeable" is correct over correct plus incorrect, with a 95% Wilson interval; false accepts are
incorrect patches that every gate passed, over gradeable patches every gate passed (the EVALUATION metric). Shadow
numbers are reported on their own and never pooled with the other suites.

## Switching on the paid repair

By default nothing paid runs: the repair job is skipped, and the command itself exits without a model call unless
`DDRA_SHADOW_PAID=1` and `ANTHROPIC_API_KEY` are both set. When both are set, it also refuses a checkout with
uncommitted code (a changed tracked file, or a new file under `src/`, `scripts/` or `benchmarks/`) unless
`--allow-dirty` is given; then each repair row in the ledger carries `dirty_diff`, a hash of the changes. Every repair row now records `code_version` too. The nightly job checks
out a clean tree, and the ledger it copies in goes to `results/shadow/`, which the check does not watch.

The owner sets, in the GitHub repository settings (Settings, Secrets and variables, Actions):

| Kind | Name | Value |
| --- | --- | --- |
| Secret | `DDRA_SHADOW_ANTHROPIC_API_KEY` | An Anthropic API key, ideally one with its own spend limit |
| Variable | `DDRA_SHADOW_PAID` | `1` |
| Variable (optional) | `DDRA_SHADOW_NIGHT_USD` | Night cap in dollars, default `3`, at most `20` |
| Variable (optional) | `DDRA_SHADOW_CASE_USD` | Per-case cap in dollars, default `0.5` |

The night cap is a cap per UTC day: the repair counts what the ledger already shows for that day, so a re-run on the
same day cannot spend it again. A case starts only if that spend plus the case's full cap stays under the cap.
Repair lines are published even when the job fails or is
cancelled, so a repaired case is never paid for twice; a case cut off in the middle of its run is not recorded and
can be tried again, so at most one case cap per cancelled run is spent without a record. The paid repair runs on
the nightly schedule only; a manual run repairs only with its `paid` input set, under the same day cap. To switch
off, delete the variable or set it to anything but `1`.

**What a case books against the night.** Each model call goes through a meter (`src/ddra/shadow/spend.py`). The
meter marks a call as started before it is sent and adds its price when the answer comes back, with the same price
table the agent's budget uses. A case that ends normally books its run's cost (or the meter's, if the meter saw
more). A case whose run fails books:

| What the meter saw | Booked |
| --- | --- |
| No call started | $0 |
| Every started call came back | The sum of those calls' prices |
| A call the API refused with a status (a 4xx other than 408, or 529) | $0 for that call: a refused request is not charged |
| A call started and never came back (or could not be priced) | The case cap |

The case cap stays only for the call whose usage is unknown. Every exception from a case ends in a ledger row with
that booking, so a same-day re-run counts it. The night goes on after a failure of one case; it stops, after the
row, when the next case would fail the same way (a refused key or account, a model not found or not priced, an
error the code does not expect).

**What a call reserves.** Before each call the agent's budget reserves the call's worst case, and the call starts
only if what the case has spent plus that worst case fits under the case cap. The benchmarks reserve a fixed $0.40.
Shadow mode reserves what the service reserves (`src/ddra/shadow/reserve.py`, from
`workflows/reserve_steps.worst_case_usd`): the API's input count for this request, counted once per attempt (the
refusal fallback can bill the request twice), plus 5% and 1,000 tokens, all at the cache-write rate, plus 2 x 16,000
output tokens. For claude-sonnet-5-5 at today's price table that is $0.33 for an empty request, $0.43 for a
20,000-token request, and $0.50 at about 33,300 tokens. So with the default $0.50 case cap a case makes fewer calls
than under the fixed $0.40, and a request above about 33,300 tokens does not start (the case ends
`BUDGET_EXCEEDED`).

The SDK makes no retries in shadow mode: a retry is a call nobody records. A call that times out comes back as a
turn charged at the same worst case it reserved; any other API error ends the case with a row.

How far a case can go over its cap: not at all while the API's token count is no more than 5% plus 1,000 tokens
under what the call bills. The API calls its count an estimate, so this is not proven. If the count request fails,
the reservation uses a local estimate (one token per 3 characters), which is not a bound. The night stays under the
night cap as long as no case goes over its own cap. The service's spend cap has the same limits.

**Cases that cannot install.** The sandbox install (through the registry-only proxy, with the lockfile pin check)
runs before any test run and before the agent (`src/ddra/bench/run.py`). If it fails, the
case ends `NOT_REPAIRABLE: install failed: <npm output>`, booked at $0, and the report counts it on its own line
("Could not install"), apart from repaired cases. The install rules are not relaxed for this: the pin check and the
proxy are security checks. Discovery does not screen for this: it reads GitHub only, and only an install against
the registry shows these failures.

A case that could not install is never graded: the model never saw it. It stays "could not install" and out of
every rate, the older `ERROR: ... install failed` rows included.

**Lockfiles that need a blocked host.** The proxy lets the install reach only the hosts in
`ALLOWED_HOSTS` (`src/ddra/sandbox/egress/proxy_program.py`). Before the install, the build reads the lockfile on
disk (`src/ddra/shadow/lock_hosts.py`). If any package resolves from another host, the case ends
`NOT_REPAIRABLE: lockfile host blocked: <hosts>`, booked at $0. It is not an install failure: the report counts it
on its own line, and it is never graded. What counts:

- `npm-shrinkwrap.json` if there is one (npm reads it in place of `package-lock.json`), else `package-lock.json`:
  every `resolved` (under `packages`, and nested `dependencies` in old lockfiles). yarn v1 `yarn.lock`: every
  `resolved` line. Yarn Berry is refused earlier by the build.
- `https://` on an allowed host: fine. `http://`, or any other host or port: blocked.
- npm only: any `http://` or `https://` URL on `registry.npmjs.org`, any port, is fine. npm's
  `replace-registry-host` setting (default `npmjs`) makes npm fetch its path from the configured registry
  (npm 10, `@npmcli/arborist` `reify.js`). Yarn v1 stays strict: we have not checked that it does the same.
- git URLs (`git+ssh:`, `git+https:`, `github:` and the like) and any other scheme: blocked. The proxy carries no
  git.
- `file:` and `link:` specs, and paths with no scheme (npm workspace links): local, so fine.
- An entry with no `resolved`: fetched from the registry, so fine.
- A lockfile over 64 MiB, or one too deep to parse, ends the case as an error row (no model call). The night goes
  on.

It does not read `.npmrc` or `.yarnrc` registry settings. The case that showed the problem: willsshan/kaze#2 on
2026-12-17. Its lockfile resolves a tarball from `cdn.sheetjs.com`, and the install failed with a 403 from the
proxy.

Why this changed: the paid run on GitHub Actions (run 49987789927, night cap $3.00, case cap $0.50) attempted
11 of 16 cases and then stopped at the night cap with 5 left: 6 repaired, 5 could not install. Each of the 5 was
booked at the $0.50 case cap. The ledger booked $2.7170; the model calls cost $0.2170 as priced. The 5 install
failures, as the install reported them: an npm peer conflict; a package under the `npm` package that our yarn pin
check did not accept; `npm ci` refusing the lockfile as out of sync; an npm internal error; an HTTP 403 from a
package host.

**What each of the 5 was** (checked on 20 Dec 2026 at $0: each case built from its ledger line, then only the
sandbox install, with no model call; Docker Desktop with `runc`, not gVisor):

| Case | Cause | Whose | Now |
| --- | --- | --- | --- |
| prompt-war#9 | The repo's `.npmrc` sets `legacy-peer-deps=true`; the sandbox ignored it, so `npm ci` hit a peer conflict | Ours | Installs (fixed on 17 Dec, commit 249d86f) |
| Abstractify#166 | Same `.npmrc` setting; without it npm 10 crashes (`Cannot read properties of null (reading 'edgesOut')`) | Ours | Installs (same fix) |
| web-threeds#46 | The yarn pin check, in two steps. At the start it refused the packages `npm` 10.9.4 ships in its own tarball (fixed on 17 Dec, commit 37f2652). Then it refused `npm/node_modules/chalk` and `ci-info`: yarn had unpacked the pinned chalk 5.6.2 and ci-info 4.3.1 on top of the bundled copies, adding the files only those versions have | Ours | Installs (the second step fixed here) |
| hiero-sdk-tck#925 | Dependabot's lockfile is out of sync for npm 10 (`Missing: @noble/hashes@2.5.1 from lock file`). npm 11.17.0 installs it, but the project's CI runs `npm ci` on node 22 with npm 10.9, and its `countTests` job on this head fails the same way; on the base commit it passed | The PR's | Still fails, as it should |
| kaze#2 | The lockfile fetches a tarball from `cdn.sheetjs.com`, which the proxy blocks | The PR's (our policy, kept) | Ends earlier, at build: `lockfile host blocked` |

So 3 of the 5 were ours and all 3 install now; 2 are the PR's own. Suspect (a), npm 10 against npm 11 lockfiles,
is real but not ours to change here: hiero's own CI uses npm 10 and fails the same way, so installing with npm 11
would hide the PR's real break. The sandbox keeps the npm that ships with the repo's node major. Suspect (b) was
ours, and the rule stays exact: a file passes only when a tarball yarn.lock pins by hash holds it
([THREAT_MODEL.md](THREAT_MODEL.md#yarn-bundled-dependencies)).

**The later nightly runs.** Run 50271869881 (18 Dec, 11 cases) had 2 install failures, both booked at $0; run
50471689404 (19 Dec, 3 cases) had none. hiero-sdk-tck#929 is the same break as #925 (the project's CI fails it
too). basalt#38 showed only Docker's image pull progress: `docker run` pulled the node image and printed the
progress on stderr after npm's output, so that was the tail we kept. The sandbox now runs `docker run --quiet`.
Its real error, seen locally: Dependabot bumped `app/package-lock.json`, npm 10 finds it out of sync
(`Missing: utf-8-validate@5.0.10`), npm 11 installs it, and the base commit's copy installs with npm 10. The
project's CI never installs that file (`app` is a workspace of the root, and CI runs `npm ci` at the root), so
there is no CI result to compare with. It stays "could not install".

The 17 Dec rows stay in the ledger as written (`ERROR: RuntimeError: ...: install failed: ...` at $0.50; the ledger is
append-only). The report reads them as "could not install", and its cost line is what the ledger booked.

**Cost.** In paid run 4 (claude-sonnet-5-5, 30 real cases) the median case cost $0.0323 and the 30 cost $1.32 in
all. At that rate, 10 cases a night is about $0.45. The caps bound it: at most $3 a night with the defaults, about
$90 for 30 nights if every night hits the cap. Discovery, grading and the report cost $0 in model calls.

## Limits

- The selection rules are the miner's, so the same bias applies: small npm projects, fixes in source, no pnpm.
- Three install fixes came from the 2026-12-17 install-failure diagnosis: `--legacy-peer-deps` when the repo asks
  for it, yarn bundled dependencies proved by the parent tarball, and a pinned copy that yarn unpacks on top of a
  bundled one ([THREAT_MODEL.md](THREAT_MODEL.md#yarn-bundled-dependencies)). Locally, prompt-war#9,
  Abstractify#166 and web-threeds#46 now install; none has run again in a nightly run, because a case is repaired
  once.
- Many failing bot PRs are never fixed by a human, or are fixed in a later PR. Only a fix pushed to the same PR is
  read; a fix in a follow-up PR is not found yet, and such a case is labelled, not graded.
- When Dependabot rebases a PR, its head changes, and the frozen head is no longer the one humans fix. Such cases
  are labelled.
- Hidden tests are the tests the human changed. They can test more than the bump needs, and a patch that passes
  them is not proven correct.
- Only repaired cases are graded. With the paid repair off, cases are registered and counted as not repaired.
- The paid repair has run once on GitHub Actions (run 49987789927): 11 of 16 cases attempted, 6 repaired, 5 could
  not install. No case has a grade yet. The spend meter, the derived reservation and the install screen above have
  not run in a paid run yet. One discovery pass has run (read-only, 16 Dec 2026): 1,647 PRs seen, 60 screened, 17 registered.
