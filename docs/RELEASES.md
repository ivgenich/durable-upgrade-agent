# Release plan

What each coming release holds, what 1.0 means, and the rules every release follows. The detail behind each item
(its problem, acceptance criteria and failed state) is in [ROADMAP.md](ROADMAP.md). What changed in past releases
is in [CHANGELOG.md](../CHANGELOG.md); how to move between them is in [UPGRADING.md](UPGRADING.md).

No release has a date. A release ships when its items are merged, its checks pass, and its notes can cite a
record for every claim.

| Release | Theme | State |
|---|---|---|
| v0.1.0 | Repair, approval before push, crash-safe writes | Out, 16 Dec 2026 |
| v0.2.0 | Operations basics, fixes from an outside review, e2e on real GitHub | Out, 17 Dec 2026 |
| [v0.3.0](#v030) | Packaged deployment, isolation between repositories, load limits, off-host backups, tested on two hosts | Out, 20 Dec 2026 |
| [v0.4.0](#v040-trust-the-numbers-and-try-it) | Trust the numbers and try it | Out, 22 Dec 2026 |
| [v0.5.0](#v050-measure-the-claim) | Measure the claim | Out, 22 Dec 2026 |
| [v0.6.0](#v060-fixes-from-a-review-of-the-whole-project) | Fixes from a review of the whole project | Out, 23 Dec 2026 |
| [v0.6.1](#v061-restarts-and-a-clean-stop) | Restarts and a clean stop | Out, 23 Dec 2026 |
| [v0.7.0](#v070-secrets-kept-from-the-model) | Secrets kept from the model | Out, 23 Dec 2026 |
| [v0.8.0](#v080-outages-budgets-and-a-signed-approval-record) | Outages, budgets and a signed approval record | Out, 23 Dec 2026 |
| [v0.8.1](#v081-ddra-live-beside-the-service) | `ddra-live` beside the service | Out, 24 Dec 2026 |
| [Later](#later-or-research) | Research items | Not planned |
| [Ongoing](#ongoing-not-tied-to-a-release) | Open items from the ROADMAP that ship when ready | Open |

## v0.3.0

Out, 20 Dec 2026. It holds every item below. Notes:
[release-notes/v0.3.0.md](release-notes/v0.3.0.md).

- Step 4, packaged deployment (#43): a service image, a compose stack (`local` and `remote` profiles, Postgres,
  backups, alert jobs, secrets from files), the sandbox on a second Docker host over mutual TLS, `ddra-alert` and
  prune timers for Linux, a start with the sandbox engine down.
- Step 5, isolation between repositories (#42), workflow version `ddra-11`, migration `0002_isolation`: a
  per-repo settings file, per-account daily caps, an allowlist in every mode, a cap check on every model-call
  attempt, edited approvals never count. `ddra-serve` needs a daily budget and a repo list.
- The two-host EC2 run, 20 Dec 2026: five planned checks passed, plus one real repair with a restore and an
  engine outage (#64, #66;
  [results/live/ec2-two-host-2026-12-20.json](../results/live/ec2-two-host-2026-12-20.json)).
- Fixes it found: the audit finds the egress proxy by a role label (#63); alert text ends with a newline (#65).
- Shadow install fixes: a yarn pinned copy over npm's bundled folder, quiet image pulls (#67).
- Burst test, 10 to 200 failing bot PRs at once at $0 on one Mac (#68,
  [RESULTS-burst-1.md](RESULTS-burst-1.md)).
- README opening, badges and community files (#69). Roadmap updates (#61, #62).
- Admission limits, from the burst test (#70). At most `DDRA_MAX_ACTIVE_RUNS` runs from the inbox start work at
  once (default 5 per check slot; the rest wait in arrival order). A successor run and a `ddra-live` run start at
  once, past the limit ([OPERATIONS.md](OPERATIONS.md#load-limits), "What does not wait"). At most
  `DDRA_MAX_CONCURRENT_INSTALLS` installs at once (default 4), and a wait and retry when Docker has no free
  network, as for Docker being down. Migration `0003_admission`; still `ddra-11`, so runs in flight resume. New
  gauges in `/metrics`.
- Off-host backup copies (#71). Off unless `DDRA_BACKUP_COPY_TO` is set. After each backup the dump is encrypted
  with AES-256-GCM under a key file, copied to S3-compatible storage (a small built-in client) or through a copy
  command, read back and compared by size and SHA-256, and recorded. An alert when a configured copy is missing or
  older than 36 hours. A new command, `ddra-offhost` (`copy`, `fetch`, `open`). Tested against a local
  S3-compatible server and with `cp` as the hook; not against a real cloud bucket.
- `ddra-live` reads the repo settings (#72), a security fix. Before, it built its runtime with no repo settings,
  so it skipped the allowlist, the per-repo and per-account caps, the repo's approver list and its push policy.
  Now it reads `DDRA_REPO_SETTINGS` or `DDRA_REPOS` as the service does, refuses a repo that is not listed, and
  does not start with neither set, or with both ([RUNBOOK.md](RUNBOOK.md#start-a-run-by-hand-with-ddra-live)).
- Paid runs refuse uncommitted code (#73, idea 2). `ddra-bench run` and `ddra-bench injection` with a `claude-*`
  agent, `ddra-bench shadow repair` when paid, and the live e2e matrix with a real-model scenario stop before any
  model call on a tree with uncommitted changes. Untracked files under `src/`, `scripts/` and `benchmarks/` count.
  `--allow-dirty` runs anyway, prints a banner and stamps `dirty_diff` into each record. `ddra-serve` and
  `ddra-live` are not checked: they write no benchmark record.
- The README row "Correct human fixes the gates stop" next to the wrong-patches row, generated from the committed
  data (#73, idea 3).
- Fixes from the pre-release review (#74). A Linux form for restoring an off-host copy in the RUNBOOK; the
  off-host e2e tests run in CI; `ddra-offhost open` keeps its input; `ddra-live` takes a waiting run out of the
  queue before it starts it, so the active-run count is right.
- Alert fixes from the same review (#75). A bad alert channel setting stops the pass with exit 1 instead of
  muting alerts for 6 hours. An alert is recorded only after its send works, per channel. 10 s per send, 90 s
  per pass. The alert command no longer gets `DDRA_*` or the secrets. New: an alert for a run waiting over
  `DDRA_ALERT_WAITING_H` (default 6), with parked runs (repo off the allowlist) reported apart, and a
  `settings:invalid` alert.
- Fixes from a third-party review (#77). A repo listed in another case than GitHub's is served (the fork check
  compares repo ids); a 401 is retried once with a fresh token; no successor run starts while the sandbox engine
  is down.
- Alert fixes from the same review (#78). Alerts still go out when the state file cannot be written; the alert
  passes have time limits on the database and send `db:timeout`; an unreadable off-host record gives
  `offhost:unreadable` and a new gauge; installed copies are named by content hash; `cryptography` is declared.

## v0.4.0: trust the numbers and try it

Out, 22 Dec 2026. It holds every item below. The upgrade test of idea 17 moved to v0.5.0. The signed image is built
only from the tag. Notes: [release-notes/v0.4.0.md](release-notes/v0.4.0.md). Ideas 2 and 3 are done in v0.3.0
(#73). Idea 7 was to start its recruiting during v0.4.0; that did not happen, and it moved to
[Later](#later-or-research).

Two goals. A reader can trust that the headline numbers came from code in git. A newcomer can install a signed
build and find out quickly what is wrong with their setup.

- **Rerun the headline numbers from a clean tagged commit (idea 1). Done.** The human-fix run and three
  claude-sonnet-5-5 runs ran from tag v0.3.0, for $2.5238 in all; every record says `code_version` `git:v0.3.0`.
  The README's rows for wrong patches, correct human fixes stopped and cost per repair now cite these runs
  ([EVALUATION.md](EVALUATION.md#the-clean-rerun-at-v030)). The old runs stay committed as history. Not built:
  the manual CI workflow from the ROADMAP's idea 1; this rerun ran on the author's machine. The 8 false accepts
  of these runs are annotated in `results/false-accepts.json`, so the per-case page gives each one's kind.
- **CITATION.cff (idea 4). Done (#84).** [CITATION.cff](../CITATION.cff) names release 0.4.0 (21 Dec 2026), the
  repository and the license; it validates with `uvx cffconvert --validate`, and a unit test checks that its version
  and license match `pyproject.toml`. No DOI yet: a Zenodo DOI per release is the owner's switch to turn on.
- **A signed image on GHCR with provenance (idea 5). Done (#87).**
  [image.yml](../.github/workflows/image.yml) runs on `v*` tags only. It builds `deploy/image/Dockerfile` for
  linux/amd64 and linux/arm64, pushes it to `ghcr.io/ivgenich/durable-upgrade-agent` (tags `0.4.0` and
  `sha-<commit>`, no `latest`), and signs the digest with keyless cosign. BuildKit adds a provenance attestation
  and an SBOM to the image index. How to verify it: [deploy/compose/README.md](../deploy/compose/README.md#the-published-image).
  It ran on the v0.4.0 tag on 22 Dec 2026, and the package is public: an anonymous pull works. The GitHub release
  was public at 07:14:54 UTC and the image run ended at 07:17:12, so for about two minutes the release named an image
  that was not built and signed yet. From now on the release comes last ([Release checklist](#release-checklist)). Not done: a GitHub
  artifact attestation, so `gh attestation verify` does not apply; the check is `cosign verify`.
- **`ddra-admin doctor owner/repo` (idea 13). Done (#80, #86).** A read-only command that says why a repo gets no
  run: installed on the repo, the installation's permissions, on the allowlist, lockfile kind supported, push
  policy and approvers in effect, caps and waiting runs. Each refusal reason the service has maps to one doctor
  line, and a test fails on a new reason without one. Host checks (settings, database, sandbox engine, TLS expiry)
  stay where they are: the start-up refusals, `/healthz` and `ddra-alert`
  ([OPERATIONS.md](OPERATIONS.md#why-does-a-repo-get-no-run)).
- **`ddra-admin runs retry` (idea 14). Done (#79, #86).** After an outage the RUNBOOK restarted each failed PR by
  hand with `ddra-live`. `runs retry` gives the PRs of runs an outage ended a new waiting run, under the service's
  own settings: a repo taken off the list gets no retry, a capped account stays capped, only listed approvers
  count. Runs an outage ended no longer count toward the 3 runs per head (#86). Its Linux and compose forms have
  not been run on a host yet ([RUNBOOK.md](RUNBOOK.md#restart-the-runs-an-outage-ended-ddra-admin-runs-retry)).
- **An index on `audit_events.run_id`. Done (#81).** Migration `0004_repo_case` adds an index by run, kind and id,
  and one for events with no run. On a test database with 1,000,000 audit rows the waiting-runs query went from
  84 ms to 0.7 ms. No workflow version change.
- **One run per PR, whatever the repo's case. Done (#81).** Migration `0004_repo_case` makes the one-run-per-PR
  index compare `lower(repo)`, and every run lookup by repo ignores case. The migration refuses, and changes
  nothing, if a PR already has two active runs that differ only by case; the service must be stopped while it
  runs ([UPGRADING.md](UPGRADING.md#from-v030-to-v040)). Not shown live: a case-only rename on GitHub.
- **The poller and a renamed repo. Done (#82).** GitHub's 301 for a renamed repo was checked with anonymous reads
  of real renamed repos: the poller took the answer for the PR list and failed the pass for every repo. Now the
  client never follows a redirect, and the poller skips that one repo with a line that says to update the repo
  list. Not shown live: an App-token request on a renamed repo.
- **A faster stuck-run check. Done (#82).** `report.stuck_runs` no longer scans `dbos.operation_outputs` once per
  active run. On a test database with 200,000 runs and 2,000,000 step rows, 60 active runs went from 44,626 ms to
  4.0 ms. Not measured on a real service database.
- **Upgrade notes as a release rule (idea 17). Done for the CI check.** Every release ships with a section in
  [UPGRADING.md](UPGRADING.md) (see [Release rules](#release-rules)). v0.3.0 followed this rule by hand. Now the
  `upgrade-notes` CI job fails a PR that adds a migration, changes the workflow version or changes a setting
  operators must act on, unless the lines it adds to UPGRADING.md name each change
  ([Upgrade notes in CI](#upgrade-notes-in-ci)). The other half of the ROADMAP's idea 17, a CI test that upgrades a
  database made by the last release, came after v0.4.0 (see v0.5.0).

## v0.5.0: measure the claim

Out, 22 Dec 2026. It holds every item below. What is still open is said in each item.
Notes: [release-notes/v0.5.0.md](release-notes/v0.5.0.md).

The README claims a person catches what the gates miss. This release was planned to measure that. It does not: the blind
test needs developers to take part, none are recruited yet, and it moved to [Later](#later-or-research). What the release
does measure is the model side: larger budgets, a second model, and real Python cases.

- **What the wrong patches are, and the gate one of them passed. Done (#93).** Three parts. The
  `expected_value_changed` gate also reports an assertion whose tested side and literal expected value both changed
  (run C's algolia 305). The proposal says when a patch edits only files that look like tests; that note never
  blocks. The README shows the 8 wrong patches of the headline by kind, as a reading of the cases and not a second
  measurement ([EVALUATION.md](EVALUATION.md#the-wider-expected-value-rule)). The headline stays 8 of 25. The gate change is
  in-sample: only new cases can show whether it helps.
- **Read npm runner configs in linear time. Done (#97).** The search for quoted paths in runner configs was
  quadratic on some inputs: 25.42 s of CPU at 80 KB, and a file may have 1 MB. It is now a small scanner
  (`src/ddra/ecosystems/npm/config_strings.py`) that takes 0.105 s for such a file at 1 MB. The step that drops
  folder options had the same fault on unclosed arrays, and is fixed too. The scanner finds the same strings as the
  old search, with no difference on the texts compared. Meeting the slow case needed an odd file already in the
  repository, since PRs from forks and other authors are refused.
- **A pre-registered rerun of budget-stopped cases with the production cap. Done on 3 of the 6 (run L; #100, #113).** All 3
  finished: 2 are right, 1 was accepted and is wrong. Only 1 spent more than the old limit allowed
  ([EVALUATION.md](EVALUATION.md#three-sonnet-runs-for-v050)). In
  runs A to C the agent stopped on its budget on 6 cases: decap-cms 5178, resium 609, resium 625, crowdin 700,
  rust-test-executor 25 and tldr 161. Service runs have a cap of $2 (`budget_usd_per_run`). Write the predictions
  before the run (written, for 3 of the 6 cases, with the reason: [PREDICTIONS-sonnet-v050.md](PREDICTIONS-sonnet-v050.md)).
  No gain is promised: decap-cms 5178 also carries `expected_value_changed`, so finishing it does not
  make it accepted when every finding blocks.
- **Count which files the npm write rule blocks on the real cases, before any change to it. Counted (#97);
  the owner decides.** The rule refuses part of the human fix on 5 of 30 cases: matrix-js-sdk 4052, resium 609 and 625, and two
  silent breaks, promptfoo 8808 and simorgh 9275. In runs A to C it refused a write of the model on matrix-js-sdk 4052
  (every run) and resium 625 (run C). None of the options below is built. The count, the reasons and eight options with their risk:
  [EVALUATION.md](EVALUATION.md#what-the-npm-write-rule-blocks).
- **Protect more of the files an npm test config loads. Done (#97).** The search missed setup files in
  ordinary layouts: a package's own config in a monorepo, a shared base config, files named only by a script,
  `require('..')`, and the forms listed in [THREAT_MODEL.md](THREAT_MODEL.md), "Config files". It is best effort, so the
  proposal also says when a patch edits a file in a test folder that is not a test.
- **CI and the release order. Done (#90, #101, #102).** Nine parallel test shards; the service image is built and started
  on every pull request ([The image in CI](#the-image-in-ci)); a tag is checked before its image is built, and the GitHub
  release comes after the signed image ([Release checklist](#release-checklist)).
- **Dependencies. Done (#114).** Eleven Dependabot PRs, nine different updates, DBOS 3.9.0 among
  them, tested together ([CHANGELOG.md](../CHANGELOG.md)).
- **Model comparison, case by case (idea 8). Done for Sonnet 5.6 beside 5.5, one run (run M; #100, #113).** No clear difference in
  repairs; Sonnet 5.6 cost more ([EVALUATION.md](EVALUATION.md#three-sonnet-runs-for-v050)). Run more than one model on the same cases and report each case,
  not only totals, with intervals. Paid; the owner approved Sonnet 5.6 beside Sonnet 5.5 on 22 Dec 2026, predictions
  in [PREDICTIONS-sonnet-v050.md](PREDICTIONS-sonnet-v050.md).
- **Real Python cases; Poetry (idea 12). Mined: 1 valid case, and 1 more after a change (#98, #99).** None of DepBench's 10 `pip`
  tasks is a valid case. A search written down beforehand read 18,493 merged bot PRs; 31 reached the sandbox and 1 was
  valid, graded by its visible tests in effect ([EVALUATION.md](EVALUATION.md#python-projects-uv-pip)). The human fix
  passes on it at $0. The service now writes a project's own name and version for `importlib.metadata`, without
  installing it; that made a second case valid (cert-host-scraper 334, in-sample). 28 PRs were dropped only for a
  Poetry lock, which is refused today (`lockfile_unsupported`, [DECISIONS.md](DECISIONS.md)). The paid run repaired both cases (run P). Open: the
  decision on Poetry.
- **Repos name their own update bots (idea 6). Done (#92); not shown live.** `extra_update_bots` in the operator's
  settings file adds bots to Dependabot and Renovate per repo ([SETTINGS.md](SETTINGS.md#update-bots)). GitHub's user
  type must be `Bot` as well as the login matching. Open: a run on a real PR by a listed bot.
- **A GitHub Check (idea 15). Done (#95, #96).** With `DDRA_STATUS_CHECK=true` the run's state is a check on the
  PR that links to the proposal comment. Off by default, because it needs the App permission `checks: write`. It is
  `neutral` at every ending and never green ([ARCHITECTURE.md](ARCHITECTURE.md#the-status-check)). Run live on 22 Dec 2026
  on a scratch PR with a real App and a scripted model, $0: scenarios 09 (CI fails after our push) and 10 (the service
  is killed twice). Each run had one check per commit; it followed the run's state and ended `neutral` when CI
  failed. Evidence: `results/live/status-check-20261222.jsonl` (what GitHub showed) and the runs
  `e2e-matrix-20261222T105453Z` (09 and 10) and `e2e-matrix-20261222T120758Z` (10 again).
  Scenario 10 failed in the earlier one: the test tool's service did not know its App's id, read our own open
  check as CI and waited for it. The tool is fixed and the rerun passed; `ddra-serve` and `ddra-live` always set the
  id. The passing run of scenario 09 came from a tree with local changes in two files of the test tool
  (`scripts/live_e2e/env.py` and `preflight.py`, the same changes as in commit `51a8c39`), and both runs used DBOS 3.7.0,
  while the release ships 3.9.0. Scenario 09 was run again after the release, on clean code (`git:v0.5.0-3-g9eba395`) and
  DBOS 3.9.0, with a scripted model, $0: PASS (`results/live/e2e-matrix-20261222T192224Z.json`). Both
  scenarios then passed in one run on clean code after #120 (`git:v0.5.0-38-g87590c2`, DBOS 3.9.0, scripted model, $0:
  `results/live/e2e-matrix-20261222T212932Z.json`). Not seen live: the check at the states after green CI, and beside an automerge tool.
- **Prometheus scrape and per-gate counters (idea 16). Done (#94).** `DDRA_METRICS_HOSTS` lists extra exact
  Host names that may read `/metrics`; a bad entry stops the start, and nothing changes without it.
  `ddra_gate_findings_total` counts the runs each gate finding code stopped or was shown on
  ([OPERATIONS.md](OPERATIONS.md#gate-findings)). Shown with a real Prometheus server and a stub workflow engine; not
  shown on a deployed service or with the compose file itself.
- **An upgrade test from the last release (idea 17). Done (#91).** CI upgrades a database that the last release made with
  its own code, and v0.3.0 to v0.4.0 with the refusal of `0004_repo_case`
  ([The upgrade test in CI](#the-upgrade-test-in-ci)). No upgrade has been run on a real host yet.

## v0.6.0: fixes from a review of the whole project

Out, 23 Dec 2026. Mostly fixes. The number is a minor one because of the new optional setting, the new metrics and
`--version` ([What the version number means](#what-the-version-number-means)). Still `ddra-11`, no migration. Notes:
[release-notes/v0.6.0.md](release-notes/v0.6.0.md).

- **No database password in an error. Done (#120, #123).** `ddra-serve`, `ddra-admin` and `ddra-live` could print it when
  the database URL was malformed, and `ddra-mac backup` for a few rare characters.
- **Safety rules that no test guarded now have tests, and runs end with a clear reason. Done (#119).** The PR is read
  again right before every write. A branch deleted during the push ends the run as closed, not as an internal error. A PR
  with 5,000 comments or more, and endings that the repo or the setup causes, have their own reason codes.
- **The operator sees more. Done (#120).** Errors of GitHub and of the model in `/metrics`, an alert when the service
  has no contact with GitHub, one-line errors, limits in the compose file, and an hourly retry of a status check that
  GitHub refused to let us close.
- **Corrections to v0.5.0's claims. Done (#118, #121).** The numbers, the evidence for the status check, and where the
  wrong patches of the headline come from.

Tested against a fake GitHub only: the contact alert, a revoked App, a branch deleted during the push, and the hourly
retry. Scenarios 09 and 10 ran on real GitHub with the service code of #120 (`git:v0.5.0-38-g87590c2`, scripted model, $0:
`results/live/e2e-matrix-20261222T212932Z.json`).

## v0.6.1: restarts and a clean stop

Out, 23 Dec 2026. Fixes only, found by installing and upgrading the published v0.6.0 image by hand. Still `ddra-11`, no
migration, no setting. Notes: [release-notes/v0.6.1.md](release-notes/v0.6.1.md).

- **A waiting run survives restarts. Done (#124).** A run was ended at the 22nd start of the service, also while it only
  waited for an approval. A run now survives 200 starts; its repair round, which pays for model calls, keeps 20.
- **The service in a container stops when asked. Done (#124).** It stayed until Docker killed it.
- **Two database messages and several doc mistakes. Done (#124).**

Tested with a fake GitHub and a scripted model only. The container stop was measured on a Mac with Docker Desktop.

## v0.7.0: secrets kept from the model

Out, 23 Dec 2026. The model cannot read a repository's secret files, and secrets of a known form are masked in the text
it gets (#127). An unknown `DDRA_*` setting stops the start, and the audit trail says who approved a push (#126). A page
on what data goes where (#128). Still `ddra-11`, no migration, no setting to add. Notes:
[release-notes/v0.7.0.md](release-notes/v0.7.0.md).

## v0.8.0: outages, budgets and a signed approval record

Out, 23 Dec 2026. A call the model API refuses for the key, the credit or the model ends the run at once, can be retried and
sends an alert; new runs wait while a daily cap is full; a model with no price stops the start; `purge-repo` deletes one
repository's data; metrics say why runs end and how long they take; a vulnerability scan in CI (#130). A signed record of
each approved push, off by default (idea 9, #131, #132). Still `ddra-11`, no migration, no setting to add. Notes:
[release-notes/v0.8.0.md](release-notes/v0.8.0.md).

## v0.8.1: `ddra-live` beside the service

Out, 24 Dec 2026. Fixes only, from running v0.8.0 on a Linux server: `ddra-live` and `ddra-serve` share a database again,
`ddra-live` reads the secret files of the compose stack, and the service prints its own INFO lines (#134). Still `ddra-11`, no
migration, no setting to add. Notes: [release-notes/v0.8.1.md](release-notes/v0.8.1.md).

## Later or research

Not planned for a release. Each is assessed on its own before any work starts.

- **A blind test of the human approver (idea 7).** Moved here from v0.5.0 on 22 Dec 2026. Show approvers a mix of right
  and wrong patches, graded by hidden tests, without the grade. Count how many wrong ones they approve and how many
  right ones they reject. It starts when developers have agreed to take part; the predictions are written before it. Its
  patches come from idea 1's clean-tag records (done), not the `-dirty` runs. Until then nobody has measured how well a
  person tells these patches apart.

- **Bring your own agent (idea 10).** Let another repair agent propose the patch, with the same gates, sandbox
  and approval.
- **`ddra-verify`, report-only (idea 11).** The gates as a standalone check on any dependency PR, with no model
  and no push.
- **Monorepos and pnpm (idea 18).** Count how many failing bot PRs are in monorepos or use pnpm, and build
  only if the count says it is worth it.

## Ongoing, not tied to a release

Open items from [ROADMAP.md](ROADMAP.md) that ship in whichever release is next when they are ready:

- 0a: hold-out cases for the changed gates, with predictions committed before the run.
- 0b: the rest of the live checks (a lost `opened` or `synchronize`).
- Items 1 and 2: the open parts of the evidence card and the release-notes edge-input gate.
- Step 5: fairness between installations for the check slot, and e2e scenario 06 (needs a second account).
- Step 6: a measured repair rate from shadow mode (weeks to months of nightly runs).
- Step 7: `auto` back on, behind the evidence and the owner's decision.
- Runs that finish across an upgrade (1.0 criterion 4).
- Step 4: the host-install timers (`deploy/linux/systemd` backup and prune) on a real host.
- Later: the dependency risk gate, the public injection benchmark, behavioural differential testing.

## What 1.0 means

1.0 means another operator can run it and trust what the docs say about it. It is reached when all of these
hold, each shown by a record in the repository. There is no date.

1. **A stated repair rate with its interval.** From shadow mode on real bot PRs nobody prepared for it, graded
   against the human fixes: at least 50 graded cases ([ROADMAP.md](ROADMAP.md), step 6). No rate is stated
   before then.
2. **A real PR repaired that was not prepared for it**, approved and pushed, on a repository outside the
   author's own, with its maintainer's consent.
3. **4 weeks of continuous uptime on a real host** in the setup others would use (compose, a separate sandbox
   host, gVisor), with the alert and backup timers running there. Today: one run on two EC2 hosts, 20 Dec 2026.
4. **Upgrades without lost runs.** Runs in flight finish across an upgrade that changes the workflow version,
   instead of ending with a notice ([ROADMAP.md](ROADMAP.md), "Runs that finish across an upgrade"). Shown on a
   real host.
5. **Backups and alerts off the host they watch**: off-host copies and the dead-man ping, both run on a real host,
   and a restore from an off-host copy.
6. **Load limits measured on Linux.** The burst test (or its successor) on a Linux host, with admission limits
   on.
7. **Outside users.** At least one operator other than the author installs it from the docs alone and reports
   back. Their questions become doc fixes.
8. **Headline numbers from clean commits** (v0.4.0, idea 1, done: the README's model and human-fix rows come from
   runs at tag v0.3.0; the guard against uncommitted code, idea 2, is in v0.3.0).

Not 1.0 criteria: `auto` push (it stays off unless the evidence of ROADMAP step 7 and the owner's decision turn
it on), per-tenant API keys and sandbox hosts, a Bedrock or Vertex option, and private registries. They matter
only if the service is offered to many tenants.

## Release rules

### What the version number means

Before 1.0: minor means breaking changes and new features; patch means fixes only. After 1.0, breaking changes
move up to major.

| Change | Before 1.0 | After 1.0 |
|---|---|---|
| A new workflow version (`APPLICATION_VERSION`) | minor | major while runs in flight end at the upgrade; minor once they survive it |
| A new schema migration (no way back but a restore) | minor | minor, or major if it removes data |
| A setting becomes required, or a default changes what the service does | minor | major |
| A new optional setting whose default keeps today's behaviour | minor | minor |
| A new command or metric | minor | minor |
| A fix with no migration, no workflow version and no settings change | patch | patch |
| Docs and records only | no release needed | no release needed |

### Every release has

- **Upgrade notes:** a section in [UPGRADING.md](UPGRADING.md) with the workflow version, migrations, settings to
  add, deploy changes, and steps for Mac and Linux.
- **A changelog entry** in [CHANGELOG.md](../CHANGELOG.md), with the PR number on each line.
- **Green tests:** CI green on the commit that is tagged, and the e2e tests that release touches run as its PRs
  say. That includes the `upgrade` shard: an upgrade from the last release
  ([The upgrade test in CI](#the-upgrade-test-in-ci)).
- **Notes that never claim more than the records.** Each claim cites a PR, a results file or a doc. What was not
  shown live is said. A claim found wrong later is corrected in the next release's notes, as v0.2.0 corrected
  v0.1.0.

### Upgrade notes in CI

The `upgrade-notes` job in `.github/workflows/ci.yml` runs `scripts/upgrade_notes.py` on each pull request. It
compares the PR's head with its merge base. A PR needs a note when it:

- adds a migration file under `src/ddra/storage/migrations/`; the note names the file, such as `0004_repo_case`;
- changes `APPLICATION_VERSION` in `src/ddra/workflows/dbos_setup.py`; the note names the new version;
- in `src/ddra/core/config.py`, removes or renames a setting (or one of its environment names), adds a setting with
  no default, changes a setting's default, or adds a name to `missing_for_service`; the note names the environment
  variable, such as `DDRA_BUDGET_USD_PER_DAY`.

The note counts only if the PR's added lines in `docs/UPGRADING.md` name each of these. A name already in the file
does not count. A new optional setting with a default needs no note.

A PR that edits, deletes or renames a migration file that is in the last release fails, note or not. The last
release is the newest `v*` tag reachable from the merge base. `src/ddra/storage/migrate.py` refuses to start a
database that applied the old file, so the change belongs in a new migration. Only the label or the commit line
below lets it pass.

Known blind spots: a setting made required by a validator, a `missing_for_service` name that comes from a helper or a
constant, and settings moved out of `src/ddra/core/config.py`. For released migrations: only `.sql` files are
checked; a release tag not named `v*`, or not reachable from the merge base, is not seen; with no such tag (a clone
without tags) nothing counts as released, and the job says so ("no release tag found"). An edit to a migration
that is merged but not yet released passes, yet any database that already ran main (a dev database, a live test
service) then refuses to start. A change in how `migrate.py` reads or hashes the files is not checked.

When no operator needs a note (for example, a change to a migration that was never released), use one of:

- the PR label `no-upgrade-note`. The job reads the labels when it runs, so re-run the job after adding it;
- a line `Upgrade-Note: none (reason)` in a commit message of the PR. The reason must not be empty.

Run it locally: `uv run python -m scripts.upgrade_notes --base origin/main --head HEAD`. The script is part of the
PR, so a PR can change it; review changes to it like any other.

### The upgrade test in CI

The `upgrade` shard in `.github/workflows/ci.yml` runs `tests/upgrade`. It takes the last release's files from its
tag, installs them with that release's own `uv.lock`, and lets that code migrate and fill an empty database
(`tests/upgrade/from_last_release/seed.py`; no SQL dump): one run finished by the release's real workflow, one run
waiting for approval, one that has pushed and waits for CI, a run waiting for a place, two ended runs, the ledger,
usage, audit and evidence rows, deliveries (one failed, one dead), and DBOS's own workflow rows. Then the code of
the pull request upgrades it. The test checks that:

- `ddra-admin migrate` works, and every row that was there keeps its values;
- nothing of ddra's tables (a column's type, an index, a constraint) is dropped or redefined, except what
  `DROPPED` in `tests/upgrade/test_upgrade.py` lists; the layout is the same as in a fresh database; the migration
  leaves the layout of DBOS's tables alone;
- when `APPLICATION_VERSION` is unchanged, the run waiting for approval goes on and pushes once, and the run waiting
  for CI goes on and pushes nothing more. When it changed, both end with one notice each: `workflow_version_retired`
  for the one that had not pushed, `internal_error_after_push` for the one that had. The second case also runs with
  a made-up version;
- the last release refuses the upgraded database if a migration was added, and its own backup, restored, works with
  it again.

The same steps run for v0.3.0 to v0.4.0, both from their tags, plus the refusal of `0004_repo_case` on two active
runs of one pull request and the retry after one has ended. v0.3.0 never changes, so its scripts in
`tests/upgrade/from_v0_3_0/` are frozen; only `from_last_release/` follows the releases.

The last release is the highest `vX.Y.Z` tag that HEAD descends from, a tag on HEAD itself left out. So on the
release pull request it is the release before. Missing tags or a shallow clone fail the test; they never skip it.

When it fails:

- a migration that removes or rewrites data on purpose: say so in UPGRADING.md, and change the test to expect it;
- a migration that drops or redefines a column, an index or a constraint on purpose: list it in `DROPPED`;
- right after a release, a table the release added has no rows, or a function that `from_last_release/seed.py` or
  `backup.py` calls has changed: update that folder in the next pull request (step 9 of the checklist below).

What it does not show: an upgrade on a real host, the steps in UPGRADING.md, `launchd`, `systemd` or compose, new
settings, a run stopped at any other point (during the repair, or waiting for the review), DBOS's own migration when
its version changes, a large or old database, real GitHub, the real sandbox, or a release tagged on a branch that
was never merged.

Run it locally: `git fetch --tags`, then `uv run pytest tests/upgrade` with `DDRA_TEST_DATABASE_URL` set.

### The image in CI

The `image-smoke` job in `.github/workflows/ci.yml` runs on every pull request and on main. It builds
`deploy/image/Dockerfile` for amd64 and runs `scripts/image_smoke.sh`: the version in the image is the one in
`pyproject.toml`; the image holds every file of `src/ddra`; its commands and the docker CLI start;
`ddra-admin migrate` applies every migration of the checkout to an empty Postgres; the service, started by the image's own command
with a read-only root and no capabilities, goes live, stays live for 5 s and answers another container. The network is
internal and the App key is a throwaway, so nothing reaches GitHub or a model. Run it locally:
`docker build -f deploy/image/Dockerfile -t ddra:smoke . && scripts/image_smoke.sh ddra:smoke`.

What it does not show: the arm64 image, the image a tag publishes (that one is built again), the compose file, a
sandbox engine, or an upgrade of a database with data.

### What GitHub enforces

Turned on by the owner on 22 Dec 2026:

- **Required checks have no bypass, admins included.** A pull request with a red or missing required check cannot be
  merged by anyone. Fix it or re-run it. Auto-merge is on: `gh pr merge --auto` merges once the checks pass.
- **Releases are immutable**, from the next one on. Publishing a release locks its tag and its assets. The title and
  the notes can still be edited. If a release is deleted, its tag name cannot be used again. So a mistake in the code
  of a published release is fixed by the next patch version, never by moving the tag.

That is why the release comes last: until it exists, a wrong tag can still be taken back.

### Release checklist

1. Every PR planned for the release is merged or moved to the next one. Update the table at the top of this file.
2. One PR, "Release X.Y.Z":
   - `version` in `pyproject.toml`, and the project's version in `uv.lock` (`uv lock` updates it).
   - `version` and `date-released` in `CITATION.cff`, then `uvx cffconvert --validate -i CITATION.cff`.
   - CHANGELOG.md: rename `[Unreleased]` to `[X.Y.Z] - YYYY-MM-DD`, start a new empty `[Unreleased]`, and update
     the compare links at the bottom.
   - UPGRADING.md: the section for this release, checked against `src/ddra/storage/migrations/`,
     `APPLICATION_VERSION` in `src/ddra/workflows/dbos_setup.py`, and `git log -p vPREV..HEAD --
     src/ddra/core/config.py`.
   - The release notes in `docs/release-notes/vX.Y.Z.md`, each claim checked against its PR or record. Remove
     the draft HTML comment at the top.
   - ROADMAP.md "In progress".
3. CI green on that PR, then merge (auto-merge may do it; nobody can merge past a red required check). The log
   of its `upgrade` shard ends with the releases it installed: check that the release before this one is named as the last release.
4. Wait until `check` is green on the merge commit itself, on main. Then tag that commit:
   `git tag -a vX.Y.Z -m vX.Y.Z <merge commit> && git push origin vX.Y.Z`. Do not create the release yet.
5. Watch the image run: `gh run list --workflow image.yml --limit 1`, then `gh run watch <run id> --exit-status`. Its
   `Preflight` job stops before anything is built unless the tag is the version in `pyproject.toml`,
   `docs/release-notes/vX.Y.Z.md` exists with no `<!--` in it, and the tagged commit is a commit of main itself (the
   merge commit, not the head of the pull request) on which `check` succeeded. If the run fails:
   [When the image run fails](#when-the-image-run-fails).
6. Verify the signature of the pushed digest with the `cosign verify` command in
   [deploy/compose/README.md](../deploy/compose/README.md#the-published-image), with X.Y.Z in place of 0.8.1.
7. Publish the release, last of all, from a checkout of the tag:
   `gh release create vX.Y.Z --verify-tag --title vX.Y.Z --notes-file docs/release-notes/vX.Y.Z.md`. `--verify-tag`
   stops if the tag is not on GitHub, instead of making one. From here on the tag is locked.
8. Read the release page once more, and check that its links open. The notes can still be edited.
9. The next pull request updates the upgrade test, before other work: from the tag on, the last release is the new
   one. Fill any table it added in `tests/upgrade/from_last_release/seed.py`, follow its changed functions there, and
   empty the `("last", "tree")` entry of `DROPPED`. Leave `from_v0_3_0/` as it is.

### When the image run fails

No release exists yet, so nothing is locked. Read the failed job's log, then:

- **The preflight failed because `check` was still running, or GitHub did not answer.** The tag is fine. Wait for
  `check`, then re-run: `gh run rerun <run id> --failed`.
- **`check` failed on the tagged commit.** If the cause was outside the code (a registry that did not answer), re-run
  CI on that commit until `check` is green, then re-run the image run. If it was the code, treat the tag as wrong.
- **The tag is wrong**: it is not the version in `pyproject.toml`, the notes are missing or a draft, or it is on the
  wrong commit. A re-run cannot help, because it reads the same commit. The preflight stopped before the build, so
  no image has this version. Delete the tag: `git push --delete origin vX.Y.Z && git tag -d vX.Y.Z`. Fix it in a pull
  request, then start again at step 4 with the new merge commit. Do not leave the wrong tag: the upgrade test takes the
  highest `v*` tag as the last release.
- **The build or the push failed.** Re-run the failed job. It builds and pushes again under the same tag.
- **The image was pushed but not signed.** Re-run the failed job: it pushes and signs a new digest. The unsigned one
  stays in the registry without a version tag. Its digest is in the log of the failed attempt; delete the package
  version with that digest.
- **An image was signed, and then the tag turns out wrong.** Do not move the tag. Signatures name the tag, so two
  different images would both pass `cosign verify` for one version. Publish no release for it, and make the next patch
  version. The wrong tag stays, so until the next tag the upgrade test takes it as the last release, if main descends
  from it.

This order of steps ran on a real tag with v0.5.0, on 22 Dec 2026: the preflight passed, the image was built and signed,
`cosign verify` passed on its digest, and only then the release was published. None of the failures above has happened on
a real tag yet.
