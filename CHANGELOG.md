# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow the rules in
[docs/RELEASES.md](docs/RELEASES.md#release-rules). How to move from one release to the next is in
[docs/UPGRADING.md](docs/UPGRADING.md).

Numbers in this file come from the PR or the record named next to them. A line here never says more than its
source.

## [Unreleased]

Planned as 0.3.0. Workflow version `ddra-11` (was `ddra-10`): runs in flight end at the upgrade. New schema
migration `0002_isolation`. `ddra-serve` now needs a daily budget and a repo list. See
[docs/UPGRADING.md](docs/UPGRADING.md#from-v020-to-v030) before you upgrade.

Two branches may still join this release before it is tagged: admission limits and off-host backup copies. They
are not merged and not listed below. [docs/RELEASES.md](docs/RELEASES.md#v030) says what each would add.

### Added

- Per-repository settings file (`DDRA_REPO_SETTINGS`, [docs/SETTINGS.md](docs/SETTINGS.md)): an allowlist, push
  policy, daily caps per repository and per GitHub account, and approvers matched by user id. The file must be
  owned by root or a named owner, with no group or other write (#42).
- The installation id is stored per run (migration `0002_isolation`) and looked up again on each token renewal
  and after a 401 (#42).
- A metric `ddra_repo_settings_self_owned`, and an upgrade checklist in docs/OPERATIONS.md (#42).
- A service image (`deploy/image/Dockerfile`, base pinned by digest) and a compose stack with `local` and `remote`
  profiles: the service, Postgres, backups on an external volume, alert jobs, and secrets read from files
  (`*_FILE`) (#43).
- The sandbox on a second Docker host over mutual TLS (`deploy/remote-sandbox/`: certificates, daemon settings,
  a container audit script) ([docs/REMOTE-SANDBOX.md](docs/REMOTE-SANDBOX.md)) (#43).
- `ddra-alert` for Linux, and systemd timers for alerts and prune (`ddra-alert.timer`, `ddra-prune.timer`; the
  prune timer is off until you enable it) (#43).
- RUNBOOK sections for the sandbox engine being down, certificate rotation, Postgres password rotation and
  compromise (#43).
- A $0 burst-test harness (`scripts/load/`) and its results: 10 to 200 failing bot PRs at once on one Mac
  ([docs/RESULTS-burst-1.md](docs/RESULTS-burst-1.md)) (#68).
- CONTRIBUTING.md, CODE_OF_CONDUCT.md, issue templates with a security contact link, and a PR template (#69).

### Changed

- `ddra-serve` refuses to start without `DDRA_BUDGET_USD_PER_DAY`, and without a repo list (`DDRA_REPOS` or
  `DDRA_REPO_SETTINGS`), in webhook mode too. Webhook mode now serves only listed repos; before, it served every
  repo the App could see. Successor runs check the allowlist (#42).
- The daily cap is checked on every model-call attempt, so a crash loop cannot pay again unchecked. Caps are
  keyed by the GitHub account that installed the App, so a reinstall keeps its cap (#42).
- An edited or hidden `/ddra approve` no longer counts. A repo removed from the list cannot be approved (#42).
- A publish retry reads the approval again and writes only after it reads `approved`. A GitHub outage or a moved
  head only reconciles, for up to 24 h (#42).
- With `DDRA_ENV_FILES=none` (set in the Linux units and in compose) no env file is read, only the environment
  (#42).
- The service starts with the sandbox engine down. `/healthz` probes the engine off the request path. While it is
  down no new run starts; deliveries wait in the inbox (#43).
- Settings errors about the sandbox engine refuse the start and name the setting (`DOCKER_SOCKET_GID`,
  `DOCKER_CERT_PATH`) (#43).
- The README opening is simpler, with badges and four short bullets (#69).

### Fixed

- The container audit found the egress proxy by its name, which is cut short for long run ids, so it flagged
  every real run's proxy. It now finds it by the label `ddra.role=egress-proxy`, together with every earlier
  check. Found on the two-host EC2 run (#63).
- Alert text sent to `DDRA_ALERT_COMMAND` now ends with a newline, so alerts no longer run together on one line
  of a log file. Found on the two-host EC2 run (#65).
- The yarn pin check refused a pinned copy that yarn unpacks over a folder npm bundles. It now passes only when
  the copy is proved by its tarball hash and the lockfile. Found in shadow run 49987789927 (#67).
- `docker run --quiet` on every sandbox and helper run, so Docker's pull progress no longer hides the install
  error (#67).
- README, docs/README.md and docs/LINUX.md no longer say that no real repair ran on Linux; LINUX.md's "not
  tested" list is scoped to its systemd setup. A broken link in deploy/compose/README.md (#69).
- The results site build failed on the 20 Dec record, which had no `cases`; they are added (#66).

### Evidence

- The packaged stack on two AWS EC2 hosts (compose `remote` profile; a gVisor sandbox host over mutual TLS),
  20 Dec 2026: the five planned checks passed, plus one real repair with a restore from backup and a sandbox
  engine outage between approval and push. 6 model calls, $0.0258; AWS about $0.13 at list prices
  ([results/live/ec2-two-host-2026-12-20.json](results/live/ec2-two-host-2026-12-20.json)) (#64, #66).
- Burst test on one Mac at $0: up to 200 PRs at 1 check slot, nothing lost, no duplicate run or proposal. With 4
  slots, 2 of 50 runs ended `FAILED` when Docker ran out of network address pools; the repeat passed
  ([docs/RESULTS-burst-1.md](docs/RESULTS-burst-1.md)) (#68).

## [0.2.0] - 2026-12-17

Workflow version `ddra-10` (was `ddra-9`). New: numbered schema migrations (`0001_baseline`).

### Added

- `ddra-serve` takes an instance lock: one per database. `/healthz` and `/metrics` (#36).
- Numbered schema migrations and `ddra-admin migrate`. A database from before them is adopted (#37).
- `ddra-admin prune`, default retention 90 days. Audit rows, evidence rows and DBOS workflows (which hold the
  model turns) are deleted only with `--export-audit FILE`, and only after they are in the file (#37, #38, #53).
- When the drainer ends a run (a dead workflow, a version bump or a stall), the PR is told: the proposal is edited,
  or one hand-over comment is posted. Not shown live against real GitHub when it merged (#44).
- `auto` push can be put behind pristine test files and a canary (`DDRA_AUTO_RULE=pristine_canary`). Off by
  default (#25).
- A release-notes gate: it cleans what the model reads and derives edge inputs. Evidence only. Called from the
  workflow as a recorded step, which is the `ddra-10` bump (#26, #29).
- A verification evidence card in each proposal (#24).
- A live end-to-end matrix on real GitHub, pre-registered (#30, #31, #34, #46, #49), and scenario 13, an old
  approval after the owner resets the head (#52, #54).

### Changed

- Workflows stop after 20 recoveries. The Anthropic client always uses api.anthropic.com and ignores
  `ANTHROPIC_BASE_URL` (#41).
- Shadow mode books real spend and reserves each call's worst case. Install failures are never graded (#33).
- Shadow ledger lines are ASCII only, and the publish step checks every added line (#40).
- A shadow case needs a failed test job. One case per repository. A lockfile that resolves from a blocked host ends
  the case at $0 (#45).
- CI pulls Postgres from Google's Docker Hub mirror, same digest (#27).

### Fixed

- The sandbox honours `legacy-peer-deps`, and accepts yarn bundled dependencies proved by their parent's tarball
  (#48).
- The live e2e harness reads the PR's comments once when it waits for a proposal (#47).

### Evidence

- e2e matrix run 2: 10 PASS, 1 PASS-PARTIAL (as pre-registered), 1 SKIPPED (no second account), $0.03, on a Mac
  with Docker Desktop (runc) ([docs/RESULTS-e2e-matrix-2.md](docs/RESULTS-e2e-matrix-2.md)) (#50).
- Scenario 13: PASS, all 18 checks, $0
  ([docs/RESULTS-e2e-stale-approval.md](docs/RESULTS-e2e-stale-approval.md)) (#55).
- Live checks of Issues read and the activity-log check, $0 (#28).
- The 16 Dec EC2 run, recorded with what evidence remains
  ([results/live/ec2-real-app-2026-12-16.json](results/live/ec2-real-app-2026-12-16.json)) (#51). This corrects
  the 0.1.0 notes; see below.

## [0.1.0] - 2026-12-16

Tagged at workflow version `ddra-9`. No numbered migrations: each start ran `schema.sql`.

### Added

- Repair of failing Dependabot and Renovate PRs for npm, yarn v1 and Python (pip, uv). The repair runs in a
  Docker sandbox (gVisor on Linux), with an egress proxy and no secrets inside.
- Approval before push by default: nothing is pushed before a person approves the exact patch hash.
- Crash-safe DBOS workflows on Postgres, with GitHub writes reconciled after a crash.
- The Python per-test check (built before the repository took PRs, so no PR number).
- The npm per-test check for jest, vitest, mocha and node:test (#7, #8, #9, #10, #15, #21). Both per-test checks
  are evidence for the approver only.
- A Linux server setup: systemd units, root-only secret files, gVisor required (#16).
- A webhook catch-up poll for lost run-starting deliveries (commit 48cee90, before the repository took PRs). A live
  check showed a lost webhook comment recovered by it (#22).
- Shadow mode: new public Dependabot PRs registered before repair and graded later. Its paid repair is off by
  default (#23).
- A nightly kill matrix, kept on a `nightly-results` branch (#11).

### Changed

- `auto` push turned off for every ecosystem: a short pytest test file can forge the per-test check (#13).

### Fixed

- Approvals and reviews count only for the run's own proposal; an old approval no longer counts after a branch
  reset (#18).
- The webhook checks the signature before it touches the database; invalid Unicode in tool input is handled
  (#20).

### Evidence

- 25 real cases where the upgrade breaks the visible tests: 12, 11 and 11 repaired across three paid runs of one
  model, with the caveats in the README of that release.
- 58 of 58 scripted prompt-injection attacks stopped; a crash matrix; live checks against the real GitHub App.

### Correction

- The 0.1.0 release notes said the Linux setup was "tested on AWS EC2 with real repairs". The record (#51,
  [results/live/ec2-real-app-2026-12-16.json](results/live/ec2-real-app-2026-12-16.json)) shows less: four runs
  started by hand with `ddra-live`; two pushed after a same-day approval, one pushed on an approval from three
  days earlier (the bug fixed in #18). No container was checked for gVisor during those runs.

[Unreleased]: https://github.com/ivgenich/durable-upgrade-agent/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/ivgenich/durable-upgrade-agent/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/ivgenich/durable-upgrade-agent/releases/tag/v0.1.0
