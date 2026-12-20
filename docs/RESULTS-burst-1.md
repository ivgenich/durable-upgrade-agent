# Burst test 1: many failing bot PRs at once (20 Dec 2026)

ROADMAP gap: "Load has never been measured; one check at a time by default". This page has the numbers from
one Mac. The harness is `scripts/load/` (its README says how to run it).

Where the numbers come from:

- The tables and counts: `results/load/2026-12-20-burst-*.json` (the `summary` of each run).
- The error text of the two failed runs, and which install failed: the service log of that run, kept on the test
  machine only (`.cache/load/20261220T065702Z-50pr-real-4slots/service.log`: the run errors at lines 264 and 370, the
  "fully subnetted" text in the tracebacks at lines 368 and 442). Their state,
  reason and the states they reached are in that run's JSON under `runs_not_as_expected`.
- The per-run raw data (every send, run and sample) is in `raw.json` next to each service log, also not
  committed.
- Two outside facts, from GitHub's docs: a webhook delivery must get its answer within 10 seconds
  ([best practices for webhooks](https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks)),
  and an App installation gets at least 5,000 REST requests an hour, more for larger installations, up to 12,500
  (15,000 on Enterprise Cloud)
  ([REST API rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)).

## Short answer

- Nothing broke at 1 check slot. 10, 50 and 200 PRs all ended as one PR alone does. Each PR got one run and one
  proposal comment. Nothing was pushed. Every delivery was stored once, including 5 redeliveries per burst.
- The check slot sets the pace: about 9 to 10 proposals a minute with the real sandbox. In the 50-PR runs at
  1 slot it was busy 98 to 99% of the drain (the 10-PR run 65%: deliveries came slower than the slot worked).
- The stub's 24 a minute is set by its own settings: 5 checks of 0.5 s per PR is 2.5 slot-seconds, so at most 24
  PRs a minute. It measured 23.7 and 23.8 (slot busy 99% and 100%). So the service adds little around the slot;
  this is not a measure of the service's own throughput.
- All runs start at once and share the slot, so they finish together. With 50 PRs the earliest proposal came
  after 126 to 138 seconds and the median after 257 to 282 seconds. With 10 PRs every proposal came within 24
  seconds. This is the main reason for an admission limit.
- Installs do not take a check slot. Each install makes a Docker network and an egress proxy. With 4 slots, one
  run of 50 PRs ran out of Docker network address space. Two runs ended `FAILED` with
  `internal_error:EgressError` and were not retried.
- The service process itself stayed small. RSS was 167 to 201 MiB before the burst and 189 to 203 MiB at peak,
  up to 200 PRs. The sampled Postgres peak was 9 to 18 connections; this count includes one connection of the
  harness's own wait loop, so the service's own peak was up to 1 lower (the harness now leaves it out).

## Setup

- Machine: MacBook Pro (MacBookPro18,1), Apple M1 Pro, 10 cores, 16 GiB RAM, macOS 27.2.1.
- Docker Desktop 4.100.0 (Docker 29.9.3); the Docker VM had 10 CPUs and 13.6 GiB. Postgres 19.0 in the
  `ddra-spike-pg` container (the repo's compose Postgres works the same). Python 3.14.10.
- The service: the real app factory, DBOS engine, uvicorn and Postgres, in webhook mode, as `ddra-serve` runs it.
  GitHub is the fake from `tests/fakes` over HTTP; the model is scripted. $0, no GitHub writes.
- The fake has no GitHub App auth. The installation lookup, token mints, the account record and the per-account
  daily cap were not exercised, and the App-auth calls (one token per repo, renewed as it expires) are not in the
  API counts below.
- The case: the `rename_api` fixture from `tests/e2e/test_pr_flow.py`. The PR's tests fail, and the scripted fix
  is one edit.
- The burst: one signed `pull_request` `opened` delivery per PR, spread evenly over 60 seconds, round-robin over
  the repos. Then 5 deliveries sent again with the same delivery id. The repeats go out after every original was
  answered, so they test the inbox's duplicate check, not a race between two copies in flight.
- "real": the Docker sandbox. "stub": no Docker; each check holds the slot for 0.5 s and each install sleeps
  0.5 s without a slot. Stub numbers measure the service around the sandbox, not sandbox work.
- Settings: wait poll 15 min, webhook catch-up 15 min (both defaults). A fresh database per run.
- Two clocks. Send times are the host's clock (the harness). Inbox, run and state times are Postgres `now()`,
  inside the Docker VM. The stage times mix the two. Their offset was not measured. No stage came out negative
  (the shortest, stored in the inbox, was 0.6 ms), so the offset is small next to the times that matter
  here, which are in seconds.
- The expected end state is `AWAITING_APPROVAL`: the proposal is posted and the run waits for `/ddra approve`.
  No human approved anything, so the push path was not part of this test.

## Numbers

Times are seconds from each PR's own delivery. "p50/max" is the median and the slowest PR.

| Run | PRs / repos | Sandbox | Slots | Drain (s) | Proposals per min | Proposal p50 / max (s) | Earliest proposal (s) | Slot wait per run p50 (s) | Slot busy | Ended as expected |
|---|---|---|---|---|---|---|---|---|---|---|
| 10pr-real | 10 / 10 | real | 1 | 80 | 7.5 | 20 / 24 | 19 | 1.5 | 65% | 10 of 10 |
| 50pr-real | 50 / 10 | real | 1 | 338 | 8.9 | 282 / 291 | 126 | 254 | 99% | 50 of 50 |
| 50pr-real-b | 50 / 10 | real | 1 | 315 | 9.5 | 257 / 263 | 138 | 232 | 98% | 50 of 50 |
| 50pr-real-4slots | 50 / 10 | real | 4 | 253 | 11.4 | 197 / 212 | 76 | 95 | 3.8 of 4 | 48 of 50 |
| 50pr-real-4slots-b | 50 / 10 | real | 4 | 302 | 10.0 | 245 / 260 | 65 | 133 | 3.8 of 4 | 50 of 50 |
| 50pr-stub | 50 / 10 | stub | 1 | 127 | 23.7 | 68 / 76 | 7 | 63 | 99% | 50 of 50 |
| 200pr-stub | 200 / 20 | stub | 1 | 504 | 23.8 | 424 / 454 | 50 | 418 | 100% | 200 of 200 |

Drain: from the earliest delivery to the last proposal. Deliveries alone take 60 seconds.

How many proposals were posted by a given time after delivery (`summary.proposals_by`):

| Run | by 60 s | by 120 s | by 180 s | by 240 s | by 300 s |
|---|---|---|---|---|---|
| 10pr-real | 10 | 10 | 10 | 10 | 10 |
| 50pr-real | 0 | 0 | 2 | 5 | 50 |
| 50pr-real-b | 0 | 0 | 3 | 10 | 50 |
| 50pr-real-4slots | 0 | 2 | 12 | 48 | 48 (2 failed) |
| 50pr-real-4slots-b | 0 | 4 | 9 | 15 | 50 |
| 50pr-stub | 17 | 50 | 50 | 50 | 50 |
| 200pr-stub | 1 | 3 | 6 | 9 | 19 (all 200 by 480 s) |

Intake and resources:

| Run | Stored in inbox p50 / max (s) | Workflow started p50 / max (s) | Webhook answer p50 / max (s) | Service RSS before / peak / after (MiB) | Child processes RSS peak (MiB) | Threads peak | Postgres connections peak / after | PENDING workflows peak | ddra Docker networks / containers peak |
|---|---|---|---|---|---|---|---|---|---|
| 10pr-real | 0.011 / 0.125 | 0.046 / 0.145 | 0.021 / 0.128 | 178 / 199 / 79 | 88 | not sampled | 9 / 7 | 12 | not sampled |
| 50pr-real | 0.027 / 0.125 | 0.162 / 1.263 | 0.046 / 0.269 | 200 / 201 / 66 | 333 | not sampled | 12 / 9 | 95 | not sampled |
| 50pr-real-b | 0.051 / 0.176 | 0.203 / 1.175 | 0.071 / 0.227 | 167 / 198 / 76 | 278 | not sampled | 12 / 9 | 95 | 6 / 8 |
| 50pr-real-4slots | 0.067 / 0.830 | 0.412 / 7.429 | 0.104 / 1.079 | 201 / 203 / 68 | 979 | not sampled | 18 / 14 | 86 | not sampled |
| 50pr-real-4slots-b | 0.053 / 0.209 | 0.330 / 7.437 | 0.092 / 0.301 | 198 / 198 / 67 | 766 | 118 | 16 / 12 | 84 | 21 / 20 |
| 50pr-stub | 0.008 / 0.013 | 0.030 / 0.049 | 0.011 / 0.020 | 200 / 201 / 78 | 0 | 64 | 9 / 8 | 71 | (no Docker) |
| 200pr-stub | 0.008 / 0.154 | 0.043 / 2.148 | 0.014 / 0.440 | 168 / 189 / 73 | 0 | 214 | 15 / 12 | 372 | (no Docker) |

- "After" RSS is the median over the 60 seconds after the drain. It fell to 66 to 79 MiB in every run. The service
  was idle then, with every run waiting for approval. Why macOS reports less once idle was not looked into.
- Child processes are the `docker` CLI calls the service starts; they are host memory outside the service. The
  Docker VM's own memory was not measured.
- Docker networks and containers were added to the sampler after the 50pr-real-4slots run, and threads after
  that, so the earlier runs do not have them. Samples are one a second, so a short peak between two samples is
  missed.
- The Postgres peaks include one harness connection (the wait loop that watches for the drain). The "after"
  column does not: that loop has closed by then. Later runs of the harness leave it out.

GitHub API calls (the fake's journal). The same for every PR that reached its proposal:

| Route | Calls per PR |
|---|---|
| GET pull request | 3 |
| GET tarball | 2 |
| GET comments | 2 |
| GET contents (`.github/workflows`; 404, the fake repos have none) | 1 |
| POST comment (the proposal) | 1 |
| GET pulls list (catch-up at start) | 1 per repo |

- 50 PRs: 460 calls. Peak 10 to 24 a second and 190 to 258 a minute.
- 50pr-real-4slots: 454 calls. The two failed runs stopped early (4 fewer PR reads and 2 fewer comment lists), but
  there were still 50 comments with 48 proposals. So each failed PR got one other comment, most likely the
  hand-over that names the failure. This harness version did not keep the comment bodies, so that is not
  verified; later runs record each odd run's comment markers (`runs_not_as_expected`).
- 200 PRs: 1,820 calls. Peak 43 a second and 803 a minute.
- No call failed and none was rate limited (the fake does not limit unless told to).
- The calls made while runs wait for approval (every 15 min) were not measured: the window after the drain was 60
  seconds.

DBOS: one `pr_run` and one `repair_round` workflow per PR; 43 recorded steps per PR (2,150 for 50 PRs, 8,600 for
200). After the drain every `pr_run` is PENDING, waiting for approval. Every `pr_run` workflow shows `recovery_attempts` 1,
the failed ones too (from `raw.json`; DBOS counts the start as 1), so no `pr_run` was recovered. The `repair_round`
workflows' value was not recorded.

The service log had no warning or error in any run but 50pr-real-4slots.

## What broke or looked wrong

1. **Docker ran out of network address space (50pr-real-4slots).** Two runs ended `FAILED`, reason
   `internal_error:EgressError`. The log says: `docker network create failed (rc 1): Error response from daemon:
   all predefined address pools have been fully subnetted`. One run failed in its repair round's install, the
   other in the verify install of `base` (from the service log; see "Where the numbers come from"). Each
   install creates its own internal network and egress proxy (`sandbox/egress_proxy.py`
   `session`), and installs take no check slot (`sandbox/checks.py`: only `_plain_check` and `_guarded_check`
   hold `check_limits.slot()`). So `DDRA_MAX_CONCURRENT_CHECKS` does not bound them. The rerun with the same
   settings (50pr-real-4slots-b) passed, with a sampled peak of 21 ddra networks. At 1 slot the peak was 6. A
   guess, not checked: whether it fails depends on timing and on what else holds Docker networks on the host.
2. **The failure is final.** `EgressError` is not a transient error for the run (`durable_retry.sandbox` retries
   only `DockerUnavailableError`). The PR's run ended `FAILED`; a person has to start it again.
3. **No run finishes early.** All admitted runs move through the slot in turn, so a burst of 50 gives no proposal
   for about 2 minutes and most of them at the end. With 200 (stub), 9 proposals in 4 minutes, then all 200 within 8.
4. **4 slots did not help much on this Mac.** Throughput went from 8.9 and 9.5 to 10.0 and 11.4 proposals a minute. Each
   check got slower: the median hold went from 1.1 or 1.2 s to 3.6 or 3.9 s. Workflow start got slower too (max
   7.4 s against 1.3 s), and the `docker` CLI processes used 766 to 979 MiB against 278 to 333 MiB.
5. **Each run waiting for approval keeps one Docker volume** (its deps volume; 50 after a 50-PR burst, from
   `docker_leftovers_after_stop`). This case installs almost nothing, but a real project's `node_modules` is
   large. The harness removes its own after the stop.
6. **Small harness notes.** The service exits with code -15 after SIGTERM: uvicorn sends the signal on to itself
   after a clean shutdown. In an early trial run the repos did not exist when the service started, and the
   start-up catch-up logged a 404 per repo; the harness now creates the repos before the service starts.

## Recommended admission limits

Written before any limit was built. Items 1 and 2 are now built; see "After the limits" for the runs with them.
The rest are not built.

1. **Limit active runs, and keep the rest in the inbox in arrival order.** A starting point to test: about 5
   active runs per check slot on this Mac. The 5 comes from the 10-PR run, where about 10 runs shared one slot
   and every proposal still came within 24 seconds; half that leaves room. No admission limit was run here, so
   the effect is a prediction: throughput should stay about the same (it is set by the slot), while the earliest
   PRs get their proposal in about 20 to 30 seconds instead of all after 4 to 5 minutes. It also bounds workflow
   threads (64 at 50 PRs, 214 at 200 with the stub), PENDING workflows and Docker work in flight. The inbox
   already holds deliveries durably, so a queued PR loses nothing.
2. **Bound installs too.** Either installs take a check slot, or they get their own limit. Keep the number of
   egress sessions well under the Docker network pool (on this Mac 21 at once was fine and an unknown higher
   number was not). Treat `all predefined address pools have been fully subnetted` as a reason to wait and
   retry, not to end the run.
3. **Keep `DDRA_MAX_CONCURRENT_CHECKS` at 1 or 2 on a Mac.** 4 slots added little and made each check slower.
   A larger Linux sandbox host may differ; measure there before raising it.
4. **Per-repo or per-account fairness if one repo can send 50 PRs.** In these runs PRs were spread evenly over
   10 repos; a single noisy repo would take every slot. (Not measured.)
5. **No limit is needed at the webhook endpoint for these sizes.** It stored each delivery in 8 to 70 ms (max
   0.83 s) while the service was busy. GitHub waits 10 s (see "Where the numbers come from").
6. **GitHub API: no limit needed for one installation at these sizes.** About 9 calls per PR up to the proposal.
   A 200-PR burst used 1,820 calls, about a third of 5,000, the lowest hourly limit an installation gets. The
   App-auth calls and the polling of waiting runs were not counted; measure them before running many hundreds of
   waiting runs.

## After the limits (20 Dec 2026)

Items 1 and 2 above are now built (OPERATIONS.md, "Load limits"): at most `DDRA_MAX_ACTIVE_RUNS` runs do work
at once (default 5 per check slot), the rest wait in arrival order, and at most `DDRA_MAX_CONCURRENT_INSTALLS`
installs (default 4) hold a Docker network. A used-up network pool is now waited out, not a final `FAILED`.
The same harness ran the same 50-PR case again on the same Mac, once at 1 slot and once at 4, with the defaults
(5 and 20 active runs, 4 installs). The numbers are from `results/load/2026-12-20-burst-50pr-real-limits.json` and
`results/load/2026-12-20-burst-50pr-real-4slots-limits.json`. One run each, so the spread between runs is not known;
the "before" rows show how much two runs with the same settings differed.

| Run | Slots / active runs | Drain (s) | Proposals per min | Earliest proposal (s) | Proposal p50 / max (s) | Waiting to start p50 / max (s) | Slot wait per run p50 (s) | Ended as expected |
|---|---|---|---|---|---|---|---|---|
| 50pr-real (before) | 1 / no limit | 338 | 8.9 | 126 | 282 / 291 | 0.16 / 1.3 | 254 | 50 of 50 |
| 50pr-real-b (before) | 1 / no limit | 315 | 9.5 | 138 | 257 / 263 | 0.20 / 1.2 | 232 | 50 of 50 |
| 50pr-real-limits | 1 / 5 | 327 | 9.2 | 28 | 147 / 267 | 117 / 241 | 6.2 | 50 of 50 |
| 50pr-real-4slots (before) | 4 / no limit | 253 | 11.4 | 76 | 197 / 212 | 0.41 / 7.4 | 95 | 48 of 50 |
| 50pr-real-4slots-b (before) | 4 / no limit | 302 | 10.0 | 65 | 245 / 260 | 0.33 / 7.4 | 133 | 50 of 50 |
| 50pr-real-4slots-limits | 4 / 20 | 212 | 14.1 | 53 | 130 / 155 | 50 / 117 | 0.0 | 50 of 50 |

"Waiting to start" is the harness's `workflow_started_s`: from the delivery to the workflow's start. With the limit
it holds the time a run waits for its turn.

| Run | by 60 s | by 120 s | by 180 s | by 240 s | by 300 s |
|---|---|---|---|---|---|
| 50pr-real-limits | 7 | 19 | 30 | 42 | 50 |
| 50pr-real-4slots-limits | 3 | 23 | 50 | 50 | 50 |

| Run | Check hold p50 (s) | Slot busy | `docker` CLI RSS peak (MiB) | PENDING workflows peak | Threads peak | ddra Docker networks / containers peak |
|---|---|---|---|---|---|---|
| 50pr-real-b (before) | 1.09 | 98% | 278 | 95 | not sampled | 6 / 8 |
| 50pr-real-limits | 1.16 | 93% | 145 | 53 | 70 | 4 / 8 |
| 50pr-real-4slots-b (before) | 3.88 | 3.8 of 4 | 766 | 84 | 118 | 21 / 20 |
| 50pr-real-4slots-limits | 1.98 | 2.5 of 4 | 345 | 56 | 81 | 4 / 10 |

What changed:

- **At 1 slot the earliest PRs get their proposal early, at about the same throughput.** The earliest proposal
  came after 28 s (126 and 138 s before), 7 by 60 s (0 before), and half by 147 s (257 and 282 s before). The
  drain (327 s) and the rate (9.2 a minute) are inside the range of the two runs before (315 to 338 s, 8.9 to
  9.5). The slowest PR waited about as long as before (267 s against 263 and 291 s): the total work is the same.
- **At 4 slots every proposal came within 155 s** (212 and 260 s before) and the drain was 212 s (253 and 302 s).
  14.1 proposals a minute against 10.0 and 11.4. Each check held its slot for less time (median 1.98 s, against
  3.55 and 3.88 s), most likely because fewer runs did Docker work at once. That is a guess; the Docker VM was not
  measured.
- **At 4 slots the slots were not full** (2.5 of 4 busy on average, no wait for a slot). Something else bounded
  the pace. The install limit (4) is one candidate: the network peak was 4, the limit. This was not tested
  (no run with another install limit). The earliest proposal came later than at 1 slot (53 s against 28 s): 20
  runs started at once and shared the Mac.
- **Installs stayed well under the network pool.** The peak was 4 ddra networks in both runs (6 and 21 before).
  No run failed in either. Neither run ran out of networks, so the new wait on a used-up pool was not reached
  here; it is tested in unit tests only (`tests/unit/test_install_limits.py`).
- **Less in flight.** PENDING workflows peaked at 53 and 56 (84 to 95 in the four runs before). Threads peaked
  at 70 and 81 (118 in 50pr-real-4slots-b, the only run before that sampled them with real Docker). The `docker`
  CLI processes peaked at 145 MiB at 1 slot (278 and 333 MiB in 50pr-real-b and 50pr-real) and 345 MiB at 4 slots
  (766 and 979 MiB in 50pr-real-4slots-b and 50pr-real-4slots). The service's own RSS was the same (197 MiB peak).
- **Every PR ended as before**: one run, one proposal, nothing pushed, every delivery stored once. The service
  log had no warning or error in either run.

Recommendation 3 above (keep 1 or 2 slots on a Mac) was written for runs with no limit. With the limits, 4 slots
gave the best numbers here. One run is not enough to change the default; it stays 1.

## Not measured

- The approval, push, CI and review path under load (no human approved anything).
- A real project's install (the case installs nothing from the registry) and its disk use.
- Linux, gVisor, or the two-host setup.
- The Docker VM's memory and CPU.
- Calls and database load from runs waiting for approval over hours.
- GitHub App auth (token mints, installation lookup, the per-account cap).
- The limits with a pool that does run out: the wait on a used-up Docker network pool was not reached in a burst.
- The limits with a single noisy repo (all 50 PRs from one repo), and other values of the two limits.
