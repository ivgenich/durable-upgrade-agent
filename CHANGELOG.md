# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow the rules in
[docs/RELEASES.md](docs/RELEASES.md#release-rules). How to move from one release to the next is in
[docs/UPGRADING.md](docs/UPGRADING.md).

Numbers in this file come from the PR or the record named next to them. A line here never says more than its
source.

## [Unreleased]

## [0.8.1] - 2026-12-24

### Fixed

- `ddra-live` and `ddra-serve` work on one database again. DBOS 3.9 lets one application name use a workflow version, and
  the two launched under different names: `ddra-live` stopped with a traceback next to a service, and `ddra-serve` did not
  start on a database that `ddra-live` had used first. Both now use one name. A database that an older `ddra-live` owns is
  repaired at the next start; stop that `ddra-live` before. After that, v0.8.0's `ddra-live` does not start on it, as next to any
  service. `ddra-live` now exits when it loses its executor slot, and the service goes on with a dead `ddra-live`'s run after 2
  minutes; before, it waited for the next `ddra-live`. Found on a Linux server ([record](results/linux/upgrade-2026-12-24.json)) (#134).
- `ddra-live` reads the secret files of the compose stack (`DDRA_DATABASE_URL_FILE` and the others), so it runs in the
  service's container ([RUNBOOK](docs/RUNBOOK.md#start-a-run-by-hand-with-ddra-live)) (#134).
- `ddra-serve` without `--log-file` (systemd, compose) prints its own INFO lines. Until now only warnings and errors came out (#134).

### Docs

- The upgrade from v0.7.0 to v0.8.0 and the way back ran on a Linux server, with systemd and with compose, and signed
  records were made there ([record](results/linux/upgrade-2026-12-24.json)) (#134).

## [0.8.0] - 2026-12-23

### Changed

- A new run waits while a daily cap that applies to it (all runs, its account, its repo) has no room for a whole run,
  and starts by itself when the 24-hour window has room. Before, it started, installed, tested, ended
  `NEEDS_HUMAN agent_budget` with a comment on the PR, and was never tried again. Runs of a repo or an account that has
  room are not held up by one that has not. `ddra-mac report`, `ddra-admin doctor`, the waiting alert and
  `ddra_runs_held_by_cap` on `/metrics` say how many runs a cap holds, and which cap. See
  [OPERATIONS](docs/OPERATIONS.md#load-limits) (#130).
- A run a daily cap stops part-way ends `NEEDS_HUMAN daily_cap`. `agent_budget` now means the run's own limits only.
  `ddra-admin runs retry` restarts `daily_cap` runs (#130).
- A daily cap smaller than one model call can cost is an error in the log at the start of `ddra-serve`, and a FAIL in
  `ddra-admin doctor`. Runs under it do not wait, since waiting would never end: they end `daily_cap`. A
  cap smaller than a whole run may need is a warning in both (#130).
- `ddra-serve` and `ddra-live` refuse to start when the model has no price, and name the models that have one. Before,
  each run paid for one call and then stopped as `budget`. See
  [UPGRADING](docs/UPGRADING.md#from-v070-to-v080) (#130).
- A model call the API refuses because of the key, the credit, a spend limit or the model id ends the run
  `FAILED model_refused`, at once. Before, it ended `internal_error:AuthenticationError` or a similar code, posted an
  error comment on each PR, and `ddra-admin runs retry` skipped it. Now it gets no comment, `runs retry` restarts it, and
  it does not count toward a head's 3 runs. A monthly spend cap (a 429) is no longer waited out for half an hour. A
  request the API finds wrong in itself, such as a prompt that is too long, ends as before (#130).
- `ddra-admin prune --apply` also deletes the trace files of runs older than the retention, with or without an export.
  Before, nothing deleted them. The compose `admin` job now mounts the `ddra-state` volume for that. See
  [UPGRADING](docs/UPGRADING.md#from-v070-to-v080) (#130).
- `ddra-serve` no longer answers `/docs`, `/redoc` and `/openapi.json`: they are 404 (#130).

### Added

- `DDRA_MODEL_FALLBACK` (default `true`, as before): `false` turns off the API's server-side refusal fallback, a beta in
  which another Anthropic model may answer. Then neither the beta nor the field is sent, and a call reserves one attempt
  (#130).
- `ddra-admin doctor` says whether the model has a price. With `--check-key` it also asks Anthropic, with one free token
  count, whether the API key and the model are accepted (#130).
- Two alerts, on the Mac and on Linux: one run ended `model_refused`, and the last 3 runs all ended `FAILED` with an
  outage reason or an internal error. Each says what to check. See
  [RUNBOOK](docs/RUNBOOK.md#the-alert-says-the-model-api-refused-a-call) (#130).
- `ddra-admin purge-repo OWNER/NAME`: deletes the stored data of one repository's ended runs: DBOS workflows, audit rows,
  evidence, processed deliveries and trace files. A dry run unless `--apply`. A run that has not ended, ended in the last
  24 hours or is still in use is kept whole. The rows that stop a second run or push, and the spend, stay. See
  [OPERATIONS](docs/OPERATIONS.md#delete-one-repositorys-data) (#130).
- `/metrics`: `ddra_runs_ended_by_reason_24h{reason}`, from a fixed set of reasons, and how long runs took to their
  proposal and to their end: `ddra_run_duration_seconds_24h{until,quantile}` and `ddra_run_duration_runs_24h{until}`
  (#130).
- Signed approval records, off by default. With `DDRA_ATTEST_KEY_PATH` set, `ddra-serve` signs a record of each push a person
  approved: the patch hash and each file's hash, the approver, the evidence hashes and the pushed commit (in-toto Statement
  v1 in a DSSE envelope, Ed25519). `ddra-admin attest keygen`, `sign`, `export` and `verify`; `verify` needs the public key only,
  and with `--repo-dir` also compares the commit itself. The service signs, not the approver: what a record does not prove is in
  [ATTESTATION](docs/ATTESTATION.md#what-it-does-not-prove) (#131).
- The evidence row of each check names the container image it ran in (#131).
- A vulnerability scan in CI (`.github/workflows/vulnerability-scan.yml`): pip-audit on the locked Python packages and
  Grype on the service image, weekly and on a pull request that changes either. It is not a required check (#130).

### Fixed

- GitHub's HTML "Bad request" page (HTTP 400) no longer ends a run as `github_refused`. It does not come from GitHub's API,
  which answers in JSON, so the request is tried again, as after a 5xx. Seen live on 23 Dec 2026 (#132).
- `ddra-admin prune` deleted the DBOS workflows of a run younger than the retention when an older, superseded run of the
  same PR had started it. The older run now waits for it (#130).

## [0.7.0] - 2026-12-23

### Security

- The model no longer sees secrets it could read before. `.env`, private keys, key stores and credential files of the
  repository are refused by `read_file` and left out of `search_code`. In all other text sent to the model, and in the
  test output ddra records, secrets of a known form are replaced by `[secret removed by ddra]`: private key blocks,
  tokens with a known prefix, JSON web tokens, npm registry credentials, random-looking passwords in URLs, and the
  values found in the repository's own secret files. It does not catch everything; THREAT_MODEL T36 says what is left
  (#127).

### Changed

- `ddra-serve` and `ddra-live` refuse to start when a `DDRA_*` name is unknown, in the environment or in a settings
  file, and name the closest known one. Before, a misspelled setting was ignored without a word, so a wrong
  `DDRA_REQUIRE_SANDBOX_RUNTIME` left the weaker sandbox in place. `DDRA_ENV_FILES` with a value other than `none` is
  refused too. See [UPGRADING](docs/UPGRADING.md#from-v061-to-v070) (#126).

### Added

- [docs/DATA.md](docs/DATA.md): what data goes to Anthropic and GitHub, what stays on the host, for how long, and how to
  delete it (#128).
- The audit trail says who approved a push: the `PUBLISHING` row holds the approver's login and GitHub user id, the id
  of the approving comment and the hash of the patch. Before, only the comment on GitHub told it, and a comment can be
  deleted (#126).

## [0.6.1] - 2026-12-23

### Fixed

- A run that waited for approval was ended at the 22nd start of the service: `FAILED`,
  `workflow_max_recovery_attempts_exceeded`. Every start counts once for each run in flight, and a run can wait 7 days.
  A run now survives 200 starts in its at most about 22 days. Its repair round, which pays for the model calls, keeps the limit of 20. Tried: a run
  with 21 starts counted was restarted once more, and its approval was pushed (#124).
- The service in a container did not stop when asked. After `docker stop` it closed its port and stayed, still shown
  as healthy, until Docker killed it. Measured on a Mac with a run waiting for approval: the published v0.6.0 image was
  killed after the 200 s it was given, exit code 137; the image built from this change left in 0.3 s, exit code 0, and
  the run was still waiting after it. A service outside a container was not affected (#124).
- Two database messages pointed the wrong way. A space in the password said that a `%` must be written `%25`; it now
  says the space must be written `%20`. A host name that cannot be resolved now also says to check that the Postgres
  container is running: in the compose stack a stopped Postgres looks like that (#124).
- Docs: `down -v` leaves the `ddra-exports` volume unless `--profile admin` is added; the `put` helper of the compose
  guide works on a Mac too; the way back from v0.6.0 makes both containers again; `DDRA_WEBHOOK_CATCH_UP_S` is in the
  compose settings example; the decisions table no longer says that a run past the limit gets no comment (#124).

### Changed

- When a repair round passes its limit of 20 restarts, the run itself ends `FAILED` with
  `workflow_max_recovery_attempts_exceeded` and posts the hand-over comment. Before, the run's workflow passed the same
  limit at the same start or earlier, and the drainer ended it (#124).
- The command behind `ddra-serve` is now `ddra.app.serve:cli`. It leaves the process as soon as the service has
  returned, without waiting for worker threads. `uv sync` installs it, as every upgrade does (#124).

## [0.6.0] - 2026-12-23

### Security

- `ddra-serve`, `ddra-admin` and `ddra-live` could print the database password, or a part of it, when
  `DDRA_DATABASE_URL` was malformed, for example with a `%` in the password that is not written `%25`. They no longer do.
  Run with a made-up password: `ddra-serve` and `ddra-live` of every release from v0.1.0 to v0.5.0 printed it, and
  `ddra-admin migrate` from v0.2.0 on (#120).
- `ddra-mac backup` printed the database URL, password included, when the password held one of a few rare characters
  that Python's URL parser refuses, such as U+2100. It now says that the URL cannot be read (#123).

### Added

- `--version` on every command, and `ddra_build_info{version=...}` in `/metrics` (#120).
- Failed GitHub requests and failed model calls are counted in `/metrics` by kind (`ddra_github_errors_total`,
  `ddra_model_errors_total`), with the age of the last contact with GitHub (`ddra_github_last_contact_age_seconds`,
  also in the `/healthz` body). `ddra-alert` sends an alert when that age is over `DDRA_ALERT_GITHUB_H` hours (default
  2). An idle service reads one listed repo after 15 minutes without contact. `/healthz` stays 200 (#120).
- Compose: the service container has a memory limit (8 GB, `DDRA_SERVICE_MEMORY`) and a process limit (1024,
  `DDRA_SERVICE_PIDS`), and the logs of the service and of Postgres rotate, always with Docker's `json-file`
  driver (#120).
- Reason codes for endings that a repo or the setup causes, each with its next step on the PR where a comment is
  posted: `checkout_refused`, `github_refused`, `repo_moved` and `sandbox_failed` instead of `internal_error:<type>`, and
  `too_many_comments`. The state stays `FAILED` for the four, and `ddra-admin runs retry` does not restart them. No
  migration; still workflow version `ddra-11` (#119).
- Tests for eight safety rules that worked but that no test guarded: an approval is the whole comment and names the start
  of the hash, a closed PR cannot be approved, a refused permission lookup is no write access, a refused or handed-over
  commit is final, and a retried push reads the approval again with the last command winning (#119).

### Changed

- `ddra-alert` has one more alert, on by default: no contact with GitHub for over 2 hours (#120).
- Development tools: mypy 2.5.0 and ruff 0.17.8, and langgraph 1.3.5 in its optional group. What the service installs
  has the same versions as v0.5.0 (#115).

### Fixed

- The PR is read again right before every write of the commit, retries included: a PR that closed, or whose author is no
  longer an update bot of the repo, gets no commit. Under a recorded `auto` a retry did not read it (#119).
- A PR branch deleted during the push ends the run `pr_closed`, or goes on as pushed when the activity log shows our
  commit had landed. It ended `internal_error_during_publish` (#119).
- A PR with 5,000 comments or more cannot be approved: the newest ones are not read, and one may be a reject. The run
  ends `too_many_comments` (#119).
- A model's `read_file` or `edit_file` path that uses a file as a folder, or has a name over the file system's limit, is a
  tool error, not the end of the run. File errors shown to the model name the path it gave, never the host's path
  (#119).
- One repo file with a name the path policy refuses no longer makes every `search_code` call fail: it is skipped, and the
  answer says how many files were (#119).
- A Python file with a bare carriage return the tokenizer cannot read is refused as `python_unreadable`, in the base or
  the patched version. It ended the run with an internal error, or was compared as raw text (#119).
- Corrections to v0.5.0's release notes as published. The three paid runs cost $2.6099, not $2.6100. The
  "eleven dependency updates" were eleven Dependabot PRs with nine different updates (three PRs were for Postgres). The
  live runs of the status check used DBOS 3.7.0, not the release's 3.9.0, and scenario 09 (CI fails after our push) ran
  from a tree with local changes in two test-tool files. Scenario 09 passed again after the release on clean code and
  DBOS 3.9.0, with a scripted model, $0 (`results/live/e2e-matrix-20261222T192224Z.json`) (#118).
  Scenarios 09 and 10 (the service killed and restarted) then passed in one run on clean code after #120
  (`results/live/e2e-matrix-20261222T212932Z.json`) (#121).
- The headline names where the wrong patches come from: 6 of the 8 are from one repository, and with the repository as
  the unit the interval is 0.00 to 0.68. The results page gives no false-accept interval for a run that has cases without
  hidden tests (#118).
- Docs: the settings `ddra-serve` requires, the variables no list named (a test now checks this), Python 3.14 as a supported
  version, and what to do in the v0.5.0 upgrade when the database user does not own DBOS's tables.
  `ddra-bench ablate --check` says that it does not check `today-gates.json` (#118).
- A status check that GitHub refused to let us close 5 times stayed open for good. Closing it is now tried again every
  hour, up to 7 days after the run's last state change. The check of an ended run that v0.5.0 already gave up on stays
  as it is (#120).
- The status check looks for a proposal once per run state, not every 15 seconds, on a run that has none (#120).
- `ddra_gate_findings_total` also counts a transition whose transaction was open for more than 10 minutes, up to a
  day (#120).
- The reaper cleans the run folders under the configured `DDRA_WORK_DIR` also when only an env file sets it. It
  refuses a run id that names no folder of its own, and follows no link (#120).
- A wake that fails no longer stops the rest of the inbox pass. It is logged, and the delivery is tried again after a
  minute, up to 5 tries in all. Such a retry only wakes; it never starts a run (#120).
- A bad or missing setting, a database that refuses the login and a GitHub that does not answer end `ddra-serve`,
  `ddra-live`, `ddra-admin` and `ddra-mac` with one line that names the setting, not a traceback. Exit codes are the
  same (#120).
- A failed `pg_dump` in `ddra-mac backup` is one line too, not a traceback (#123).
- The service image's Dockerfile has no `# syntax=` line any more. It was the one input not pinned by digest (#120).

## [0.5.0] - 2026-12-22

### Added

- Three paid Sonnet runs, predicted beforehand, $2.6099 in all: with a larger budget 3 cases finished, 2 right and 1 accepted but wrong;
  Sonnet 5.6 on the 30 npm cases gave 15 right patches (Sonnet 5.5: 14) at a higher cost, with no clear difference; both
  real Python cases were repaired. 4 of the 13 predictions failed
  ([EVALUATION.md](docs/EVALUATION.md#three-sonnet-runs-for-v050)). The headline does not change (#100, #113).
- Prices for `claude-sonnet-5-6` in a new price file, `anthropic-2026-12-22.json`; the old file stays for older records.
  The default model is still Sonnet 5.5. `ddra-bench run` refuses a model with no price before it calls it; until now it
  paid for one call and then stopped with no record (#100).
- The run's state as a check on its PR, with a link to the proposal comment (ROADMAP idea 15). Off by default:
  `DDRA_STATUS_CHECK=true` turns it on, and the App then needs the permission `checks: write`
  (`ddra-setup-app --status-check`, or by hand). The check is open while the run goes on and `neutral` at every
  ending; it is never green and approves nothing. Without the permission the runs go on, with one warning in the log
  and a line in `ddra-admin doctor` ([OPERATIONS.md](docs/OPERATIONS.md#the-status-check)). The check is left out
  of the CI reading by App id and name, and its webhooks wake no run. Not for a repo without CI where automerge runs: a
  `neutral` check can count as passing there. No migration; still workflow version `ddra-11`. Shown on a
  real PR with a real App on 22 Dec 2026, with a scripted model, on DBOS 3.7.0 ([RELEASES.md](docs/RELEASES.md); #95, #96).
- CI upgrades a database that the last release made with its own code (`tests/upgrade`, ROADMAP idea 17). It checks
  that every seeded row keeps its values; that no table, column, index or constraint of ddra's is dropped or
  redefined unless the test lists it; that the migration leaves DBOS's tables alone; that a run waiting for approval
  and one waiting for CI go on after the upgrade, or end with a notice when the workflow version changed; and that
  the release's own backup, restored, is the way back. It also covers v0.3.0 to v0.4.0, the refusal of
  `0004_repo_case` included. This is an upgrade in CI with a fake GitHub, a fake sandbox and a scripted model, not on
  a real host. No change to the service (#91).
- `extra_update_bots`, per repo in the operator's settings file: update bots taken besides Dependabot and Renovate
  (idea 6). Entries must end in `[bot]`; a bad entry, or the service's own App, stops the start. Nothing changes
  without it. A bot taken off the list gets no new run, and its waiting proposals can no longer be approved;
  the author is checked again right before the push
  ([SETTINGS.md](docs/SETTINGS.md#update-bots)). Tested against Postgres and a fake GitHub; no real PR by a listed bot
  has been run yet (#92).
- `ddra-admin doctor` names the open PRs by other bots that the service ignores because of their author (#92).
- The proposal says when a patch edits only files that look like tests, by folder or name, above the patch hash
  (`patch_edits_only_tests`). It is a note for the approver, not a finding: it blocks under no policy and is in no
  benchmark count, because a correct patch can do this too (eslint-config-love 2178). Still workflow version `ddra-11`
  (#93).
- The README and `docs/EVALUATION.md` show the 8 wrong patches of the headline by kind, next to it: 7 annotated as a
  valid fix that keeps the old behaviour and 1 as an incorrect patch. It is a reading of the cases, not a second
  measurement, with its limits beside it. The headline stays 8 of 25 (#93).
- The benchmark's real Python case tschm/pyhrp 279 (`real/python`), and the miner that found it
  (`ddra-bench cases mine --ecosystem python`). The search was written down before it ran
  ([PLAN-python-cases.md](docs/PLAN-python-cases.md)): 18,493 merged bot PRs, 31 run in the sandbox, 1 valid. Its hidden
  tests add no check to the visible ones. The human fix passes at $0. 28 PRs were
  dropped only for a Poetry lock. `cases validate --platform linux/amd64` runs mined cases on an emulated image. No
  change to what the service does ([EVALUATION.md](docs/EVALUATION.md#python-projects-uv-pip); #98).
- A second real Python case, inverse/cert-host-scraper 334. It is in-sample: it became valid because the service now
  writes a project's own name and version (see Changed), after it was seen to fail without them. 1 of the 8 picks that
  failed for a project that is not installed became valid ([EVALUATION.md](docs/EVALUATION.md#python-projects-uv-pip))
  (#99).
- The proposal says when a patch edits a file in a test folder that is not a test itself, such as a helper or a setup
  file (`patch_edits_test_helper`, npm only). It is a note for the approver, not a finding: it blocks under no policy
  and is in no benchmark count. Still workflow version `ddra-11` (#97).
- `DDRA_METRICS_HOSTS`: exact Host names that may read `/metrics` besides the loopback names, for a Prometheus server
  in another container or on another host (idea 16). No wildcards; a bad entry stops the start. `/healthz` stays on the
  loopback names. Blank by default: nothing changes
  ([OPERATIONS.md](docs/OPERATIONS.md#scrape-metrics-from-another-host-or-container)) (#94).
- `ddra_gate_findings_total{code,outcome}` in `/metrics`: the runs each gate finding stopped (`blocked`) or was shown
  on (`warned`, `note`). A fixed set of labels, with an unknown code as `other`. No migration; still workflow version
  `ddra-11` (#94).
- `ddra-bench write-rule` counts, at $0, which files the npm write rule refuses on the 30 real cases, with the chain of
  files that leads from the runner config to each. It refuses part of the human fix on 5 cases. No rule changed; the
  options are in [EVALUATION.md](docs/EVALUATION.md#what-the-npm-write-rule-blocks) (#97).
- CI builds the service image on every pull request and on main and starts it (`image-smoke`,
  `scripts/image_smoke.sh`): the image's version, files and commands, every migration on an empty Postgres, then the
  service live, and still live after 5 s, with a read-only root and no capabilities. amd64 only; no GitHub or model
  call. The required check `check` needs it (#102).
- Upgrade and rollback steps for compose with the published image
  ([UPGRADING.md](docs/UPGRADING.md#with-the-published-image-compose)). Not run on a host yet (#102).

### Changed

- Dependencies: DBOS 3.7.0 to 3.9.0, anthropic 2.20.0 to 2.23.0, FastAPI 0.168.0 to 0.168.3, uvicorn 0.56.0 to 0.58.0;
  the image builds with uv 0.14.0 and a newer Python 3.14.11 base; a newer build of Postgres 19 in every place that
  pins it. Dependabot now groups its weekly PRs, DBOS excepted (#114).
- A `v*` tag builds no image unless it is the version in `pyproject.toml`, its release notes exist and are no draft, and
  the tagged commit is a commit of main itself, not a pull request's head, on which `check` succeeded
  (`scripts/release_preflight.py`). The GitHub release now comes after the
  signed image, not before it ([RELEASES.md](docs/RELEASES.md#release-checklist)). Not run on a real tag before
  this release (#102).
- "Rolling back" in UPGRADING.md is now for any release. The steps from v0.3.0 to v0.2.0 have their own section
  (#102).
- Python projects find their own name and version through `importlib.metadata` during the tests. The service still
  never installs the project; it writes a folder with only those two values after the install, from
  `pyproject.toml`, and runs no build or repository code for it. A dynamic version shows as `0.0.0+ddra.unknown`. No entry
  points are written and an installed package of the same name is never replaced. Projects that uv would not install
  are unchanged. If only this write fails, the run ends `metadata_write_failed`. Still workflow version `ddra-11`
  ([OPERATIONS.md](docs/OPERATIONS.md#python-projects-what-the-tests-see), [THREAT_MODEL.md](docs/THREAT_MODEL.md) P18; #99).
- `/healthz` and `/metrics` refuse a request with two Host headers, or a malformed one such as `[::1]x`. Before, only
  the leading Host was read, and the text after `]` was dropped (#94).
- A PR's author must have GitHub's user type `Bot` as well as an update bot's login, on every path that starts a run.
  GitHub sends the type with every PR, and Dependabot and Renovate have it (#92).
- A successor run is no longer made for a PR the service would refuse (its author or a fork); before, such a run was
  made and ended `NEEDS_HUMAN` when it loaded the PR (#92).
- CI runs the test suite in nine parallel shards instead of one job; lint, types and the checks of the committed
  results have a job of their own. No test was dropped: `scripts/ci_shards.py` fails CI when the shards together do
  not run each collected test once, and `scripts/ci_skips.py` fails it when a test is skipped for a reason CI does
  not expect. The required check is still named `check`; it passes only when every job it needs succeeded. A new push
  to a pull request cancels that pull request's older run; runs on main are never cancelled (#90, #101).
- CI installs the newest uv that the pinned `setup-uv` action has a checksum for, not the newest uv of the day, so uv
  changes only in a PR that updates the action. A test fails when the Postgres digests in the compose files and the
  workflows differ, and each CI shard prints its 25 slowest tests (#101).
- The `expected_value_changed` gate also reports an existing assertion whose tested side and literal expected value
  both changed, in npm and Python tests. It also flags some correct edits, such as one assertion split in two.
  Before, a patch could hide a changed expected value by also changing the tested side: run C's accepted algolia 305
  patch did (`docs/EVALUATION.md`, "The wider expected-value rule"). Under the default `approve_first` it stays a
  warning above the patch hash. The headline figure, 8 of 25, is the gates as they ran at v0.3.0 and does not
  change. Still workflow version `ddra-11` (#93).

### Fixed

- RUNBOOK, restoring a compose backup: the steps left the service on a database named `ddra_restored`, while the nightly
  backup job always dumps the one named `ddra`. Backups after such a restore saved the old data. The steps now rename
  the databases, and say what to do after a restore made the old way. Documentation only (#102).
- One long value in a test file no longer stalls the `expected_value_changed` gate. A 40 KB number, name or object
  literal in an npm assertion took the gate 15 seconds or more, and twice the size took about four times as long, so a
  hostile or generated test file could hold up every run of the service. The gate now reads such a file in well under a
  second. v0.4.0 has this fault. What the gate finds does not change (#93).
- A very deeply nested expression in a Python test ends the run `python_unreadable`, for a person to read, instead of
  `internal_error:RecursionError`. Nothing was pushed before either (#93).
- A long run of blanks after a `<` in a tool result no longer slows the escaping of untrusted text (40,000 blanks took
  about 5 seconds) (#93).
- The reader that finds the files an npm test-runner config names takes linear time. Before, a line of escaped quotes
  with no closing quote took 25.42 s of CPU at 80 KB, 80 KB of blank lines took 6.79 s, and a config with many
  unclosed arrays was slow in the same way; a file may have 1 MB. The new reader takes 0.105 s, 0.188 s and 0.059 s
  for such files at 1 MB. It finds the same strings (see Security for the files it did not look for). Checked
  against the old reader on 64,584 different files of the benchmark repos, 2,300,000 random and generated texts and
  every short text of seven chosen characters. v0.4.0 has this fault (#97).

### Security

- The agent could edit some files that run before the tests. In v0.1.0 to v0.4.0 the search for the files an npm test
  config loads missed a `.js` import of a `.ts` file, a folder with an index file, paths joined from parts or put after
  `__dirname`, a path after an apostrophe in a comment or after a template with `${...}`, a jest `rootDir` or vitest
  `root` in another folder, and unquoted YAML values. It also missed the configs of packages in a monorepo, a shared
  base config, setup files named only by a script (`mocha -r`, `jest --setupFiles`, `node --import`) or by
  `test/mocha.opts`, and `require('..')`. A changed setup file could make a failing test pass. The integrity rules ran on
  it and found nothing, and the runner guard said intact; only `out_of_scope_edit` could stop some of these edits, and
  only outside a test folder. This was shown with real runners on today's code, not on the old versions. All of these
  forms are protected now, and so is every file a name could mean. On the 30 real cases the configs block 76 more code
  files than in v0.4.0, on 4 cases, and no other human fix is refused. The search is best effort: the approver, who
  reads the diff, is the last control. What is still not seen is in [THREAT_MODEL.md](docs/THREAT_MODEL.md), "Config
  files". Still workflow version `ddra-11`: a run in flight that edited such a file ends with a person or `FAILED`,
  unless its checks are already recorded; then it goes on to approval as before (#97).
- That search has a limit on the text it reads (15 MB) and on the names it tries (3,000,000), next to the 2,000 files.
  It also stops at a config, `package.json` or setup file over 1 MB, which it did not read before, and at a
  `package.json` nested more than 200 levels deep. At a limit every JS or TS file is refused. The message to the agent
  says which limit it was, and so does the hand-over comment on the PR. Trees with the same files share one search. An ordinary monorepo no longer reaches a limit because of its root
  folders (#97).
- The canonical tree refuses an edit by the agent to a file that is not in the base tree. The `edit_file` tool already
  could not create one (#97).

## [0.4.0] - 2026-12-22

Still workflow version `ddra-11`: runs in flight resume after the upgrade. New schema migration `0004_repo_case`;
stop the service before it runs. It refuses, and changes nothing, if a pull request already has two active runs
whose repo names differ only by case. One change in behaviour: runs an outage ended `FAILED` no longer count toward
the limit of 3 runs per head (see Fixed). See [docs/UPGRADING.md](docs/UPGRADING.md#from-v030-to-v040) before you
upgrade.

### Added

- `ddra-admin runs retry` gives the PRs of runs an outage ended a new run (#79, idea 14). It lists `FAILED` runs
  that ended with `github_unavailable`, `model_unavailable`, `docker_unavailable`, `database_unavailable`,
  `service_unavailable` or `workflow_version_retired` in the last 24 hours (`--since`, `--repo`, `--run`), and with
  `--yes` makes a new waiting run for each PR's current head. It skips what the service would refuse: a repo not on
  the list, a closed or merged PR, a PR that is not an update bot's, a head ddra pushed, a PR with a newer run, a
  head that had 3 runs, and a daily cap with no room for one more model call. It starts no workflow: `ddra-serve`
  admits the run in its turn, under its own approvers, push policy and caps. A crash loop is retried only with
  `--include-crashed`, with a warning. Running it twice makes no second run
  ([RUNBOOK.md](docs/RUNBOOK.md#restart-the-runs-an-outage-ended-ddra-admin-runs-retry)). Its Linux and compose
  forms have not been run on a host yet.
- `ddra-admin doctor owner/repo` says why a repo gets no run (#80, idea 13). One line per check, OK, WARN or FAIL,
  with what to do: the App installed on the repo, its permissions and events, the allowlist, the lockfile kind,
  the push policy and approvers, per-run limits and daily caps with 24-hour spend, waiting and parked runs, open
  bump PRs. Exit 0 if the repo would get runs, 1 if not; `--json`. It is read-only: GitHub GETs with a token
  scoped to the repo, and a read-only database session. A test fails when the service gains a refusal reason with
  no doctor line ([OPERATIONS.md](docs/OPERATIONS.md#why-does-a-repo-get-no-run)).
- Migration `0004_repo_case` adds two indexes to `audit_events`: one by run, kind and id, one for events with no
  run. The run's audit reads (the waiting-runs report and alert, the admission pass, the successor reaper, the
  drainer's notice) and `ddra-admin prune`'s count of run-less events no longer scan the whole table. On a test
  database with 1,000,000 audit rows, the waiting-runs query went from 84 ms to 0.7 ms (#81).
- `ddra-admin migrate` names the migration when it stops: a migration that refuses its data, or a deadlock with
  another session, prints one line that says nothing of it was applied, instead of a traceback (#81).
- `CITATION.cff`, so the work can be cited by version (#84, idea 4). It names the release and its date, the
  repository and the license, and validates with `uvx cffconvert --validate`. A unit test checks that its version
  and license match `pyproject.toml`. No DOI: a Zenodo DOI per release is the owner's switch.
- A CI job, `upgrade-notes`, for pull requests (#84, idea 17). It fails when a PR adds a migration, changes
  `APPLICATION_VERSION`, or removes, renames, newly requires or changes the default of a setting, and the lines the
  PR adds to `docs/UPGRADING.md` do not name each change. The label `no-upgrade-note` or a commit line
  `Upgrade-Note: none (reason)` skips it ([RELEASES.md](docs/RELEASES.md#upgrade-notes-in-ci)).
- A workflow, `image.yml`, that runs on `v*` tags only (idea 5). It builds the service image for linux/amd64 and
  linux/arm64, pushes it to `ghcr.io/ivgenich/durable-upgrade-agent` and signs the digest with keyless cosign. The
  image index carries a BuildKit provenance attestation and an SBOM. How to verify it before use:
  [deploy/compose/README.md](deploy/compose/README.md#the-published-image).

### Changed

- The README's rows for wrong patches, correct human fixes stopped and cost per repair now come from clean reruns at
  tag v0.3.0: every record says `code_version` `git:v0.3.0` (#83, idea 1;
  [EVALUATION.md](docs/EVALUATION.md#the-clean-rerun-at-v030)). New records: the human-fix run on all 30 real cases
  ($0), and three claude-sonnet-5-5 runs (A and B on the 17 cases with hidden tests, C on all 30), $2.5238 in all.
  Wrong among accepted on the 17 cases with hidden tests: 8 of 25 (95% interval 0.05 to 0.65), no different, within
  wide intervals, from the 10 of 30 of runs 2 to 4. Correct human fixes stopped: 14 of 25, 3 of them refused by the
  write policy before any gate. Cost per accepted repair: $0.0982 (run C, 14 of 30 cases). The gates are v0.3.0's,
  tuned on these cases, so the figures are in-sample. The old runs stay committed as history. The results page has a
  new "Clean reruns at v0.3.0" section. Wording fixes to these rows and EVALUATION.md (#85): the tuned rule stopped
  the algolia 305 patches of runs A and B only as a warning under `approve_first`, and not run C's.
- The 8 false accepts of the clean v0.3.0 runs are annotated in `results/false-accepts.json` (#84): stylelint_d 185
  and 709 in runs A, B and C, and 29ki 3418 and react-element-to-jsx-string 305 in run C. The results page now gives
  each one's kind instead of "not annotated yet". The 29ki record keeps hashes only; its patched files match run 3's
  false accept, so it takes run 3's entry.
- CI's "Score committed runs" step also re-scores the four clean v0.3.0 result folders. The site build already
  checked them.

### Fixed

- Runs an outage ended `FAILED` (`github_unavailable`, `model_unavailable`, `docker_unavailable`,
  `database_unavailable`, `service_unavailable`, `workflow_version_retired`) no longer count toward the limit of 3
  runs per head (#86). Before, the original run and two outage retries used up the head: `runs retry` and a
  person's reopen were both refused. Every other ending still counts, a crash loop included. Run ids do not change.
  For operators: a head can now get more than 3 runs when outages end some of them. A `model_unavailable` run may
  have spent money; the daily caps still bound it.
- One active run per pull request now holds when the repo's owner changes only the case of its name
  (`Acme/Widget` to `acme/widget`) (#81). Before, a webhook in the new spelling could start a second run while the
  run under the old spelling was still active, and a head a person had rejected could run again. The one-active-run
  index and every run lookup by repo now ignore case, `runs retry` included. Run ids keep the spelling they were
  made with. The migration stops, and changes nothing, if a pull request already has two active runs that differ
  only by case.
- A renamed or transferred repo no longer stops polling for every repo (#82). GitHub answers the old name with 301,
  and the poller read that answer as the list of open PRs, then failed the whole pass. Now the GitHub client never
  takes a 3xx for an answer and never follows it: the error names the repo and says to update `DDRA_REPOS` or
  repos.toml. The poller skips that repo with a warning each pass and polls the others. Any other error on one repo
  skips only that repo; only a lost database connection fails the pass. `ddra-admin doctor` gives the same fix on
  its `installed` and `repo_access` lines. Not shown live: an App-token request on a renamed repo.
- The stuck-run check (`ddra-mac report`, `ddra-mac alert`, `ddra-alert check`) no longer reads all of
  `dbos.operation_outputs` once per active run (#82). It now finds a run's repair rounds through the child links
  DBOS records on the run's own steps, and reads every step through DBOS's primary key. It finds the same stuck runs.
  On a test database with 200,000 runs and 2,000,000 step rows, it went from 1,958 ms to 0.3 ms with 5 active runs,
  13,491 ms to 1.4 ms with 20, and 44,626 ms to 4.0 ms with 60. Before, the alert pass's 25 s statement limit could
  report a busy database as a database timeout.
- Ending a run after an unexpected error now locks the run's row before it reads the state and the action ledger
  (#86). Before, a publish that moved to `PUBLISHING` and recorded its commit intent at the same moment could still
  see the run end `FAILED`, which frees the PR for a new run. Now the ending waits and hands over to a person. No
  workflow step is added or moved.
- The `upgrade-notes` CI job now fails a PR that edits, deletes or renames a migration file from the last release
  (the newest `v*` tag) (#86). Before, such a change passed with "nothing in this change needs one", and every
  deployed database would then refuse to start. A note does not make it pass; the label `no-upgrade-note` or an
  `Upgrade-Note: none (reason)` commit line does.
- `ddra-admin doctor` now fails its `caps` line when a daily cap has less room than one model call reserves
  (#86). Before, it failed only when a cap was used up to the cent. With a $5 cap and $4.80 spent it said
  runs were possible, and the service refused the call.
- `ddra-admin doctor` no longer reports every listed approver as "no such GitHub user" when the App is not
  installed on the repo (#86). The `approvers` line now says "not checked: no installation", as the permissions
  line does. A 404 on the way to the user read is now an error, not a missing user.
- `ddra-admin runs retry` prints a clear line, not a traceback, when the database has a migration this code does
  not know, a changed migration or a foreign table (#86). It exits 1, as `migrate` and `prune` do.
- `ddra-admin runs retry` prints each line as it goes (#86). Each new run is committed when it is made, so a
  database error part-way now still shows the runs already made. The `--include-crashed` warning comes before any
  run is made.
- `ddra-admin runs retry` no longer starts a run when the PR's head moved back to a head that already had a run
  (for example one a person rejected, then the branch was force-pushed back to it) (#86). Retrying the failed run's
  own head still works.

## [0.3.0] - 2026-12-20

Workflow version `ddra-11` (was `ddra-10`): runs in flight end at the upgrade. New schema migrations
`0002_isolation` and `0003_admission`. `ddra-serve` now needs a daily budget and a repo list, and `ddra-live` needs
a repo list too. See [docs/UPGRADING.md](docs/UPGRADING.md#from-v020-to-v030) before you upgrade.

### Added

- Per-repository settings file (`DDRA_REPO_SETTINGS`, [docs/SETTINGS.md](docs/SETTINGS.md)): an allowlist, push
  policy, daily caps per repository and per GitHub account, and approvers matched by user id. The file must be
  owned by root or a named owner, with no group or other write (#42).
- The id of the GitHub account that installed the App is stored on each run when its repair begins (migration
  `0002_isolation`). The installation id is looked up again on each token renewal and after a 401 (#42).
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
- Admission limits ([docs/OPERATIONS.md](docs/OPERATIONS.md#load-limits)). At most `DDRA_MAX_ACTIVE_RUNS` runs
  from the inbox start work at once (default 5 per check slot); the rest wait and start in arrival order. A
  successor run and a `ddra-live` run start at once, past the limit. At most `DDRA_MAX_CONCURRENT_INSTALLS`
  installs at once (default 4), each with its own Docker network. Migration `0003_admission` adds
  `repair_runs.waiting`; the workflow version stays `ddra-11`. New gauges `ddra_runs_waiting`,
  `ddra_install_slots` and `ddra_install_slots_in_use` (#70).
- Off-host backup copies, off unless `DDRA_BACKUP_COPY_TO` is set. After each backup the dump is encrypted with
  AES-256-GCM under a key file, copied to S3-compatible storage (a small built-in client) or through
  `DDRA_BACKUP_COPY_COMMAND`, read back and compared by size and SHA-256, and recorded in `offhost-copy.json`. A
  new command, `ddra-offhost` (`copy`, `fetch`, `open`). An alert when a configured copy is missing or older than
  36 hours; `/healthz` and `/metrics` show the copy's state. A compose `backup-copy` job, and an optional
  `/etc/ddra/backup-copy.env` for the Linux backup unit (#71).
- `--allow-dirty` on the paid benchmark paths: it runs on uncommitted code, prints a banner and
  stamps `dirty_diff` (a hash of the changes) into each record. Shadow ledger rows also record `code_version`
  (#73).
- An alert for a run that has waited to start for more than `DDRA_ALERT_WAITING_H` hours (default 6). Runs
  parked because their repo left the allowlist are not counted; `ddra-mac report` lists them apart. Admission
  writes the audit events `waiting_unlisted` and `waiting_listed` when a run's state changes (#75).
- A `settings:invalid` alert when a service setting does not validate, sent through the working channel (#75).
- A `db:timeout` alert when the database takes the connection but does not answer within the alert pass's
  limits, and an alert when the alert state file cannot be written (#78).
- An `offhost:unreadable` alert and a gauge, `ddra_backup_offhost_record_unreadable`, for an off-host copy record
  that is there but cannot be read (#78).
- A RUNBOOK form for restoring an off-host copy on Linux (`systemd-run` as `ddra`, with
  `/etc/ddra/backup-copy.env`); checked in a systemd container with a stub tool only
  ([docs/RUNBOOK.md](docs/RUNBOOK.md#restore-from-an-off-host-copy)) (#74).
- The off-host e2e tests now run in CI, against a pinned S3-compatible server; before, they always skipped
  there (#74).
- A README row, "Correct human fixes the gates stop", next to the wrong-patches row and generated from the
  committed data: 18 of 25 stopped with the gates at `c26c97d-dirty`; today's static gates stop 4 of 25,
  in-sample (#73).

### Changed

- `ddra-serve` refuses to start without `DDRA_BUDGET_USD_PER_DAY`, and without a repo list (`DDRA_REPOS` or
  `DDRA_REPO_SETTINGS`), in webhook mode too. Webhook mode now serves only listed repos; before, it served every
  repo the App could see. Successor runs check the allowlist (#42).
- The daily cap is checked on every model-call attempt, so a crash loop cannot pay again unchecked. Caps are
  keyed by the GitHub account that installed the App, so a reinstall keeps its cap (#42).
- An edited or hidden `/ddra approve` no longer counts. A repo removed from the list cannot be approved (#42).
- A publish retry reads the approval again and writes only after it reads `approved`. A GitHub outage or a moved
  head only reconciles, for up to 24 h (#42).
- With `DDRA_ENV_FILES=none` (set in the Linux units and in compose) no env file is read, only the environment (#42).
- The service starts with the sandbox engine down. `/healthz` probes the engine off the request path. While it is
  down no new run starts; deliveries wait in the inbox (#43).
- Settings errors about the sandbox engine refuse the start and name the setting (`DOCKER_SOCKET_GID`,
  `DOCKER_CERT_PATH`) (#43).
- The README opening is simpler, with badges and four short bullets (#69).
- On Linux, `ddra-alert` records an alert in its sent log only after its send worked, per channel, so a failing
  channel no longer makes the other repeat, and a pass stopped mid-send loses nothing. Each send has 10 s; a pass
  stops sending at 90 s and leaves the rest for the next pass (#75).
- The alert command no longer gets ddra's own settings (`DDRA_*`, the secret names and their `_FILE` forms); the
  rest of the environment passes through (#75).
- `DDRA_ENV_FILES=none` is now set in the `ddra-alert` and `ddra-prune` units too (#75). The v0.3.0 Linux units
  no longer read `/var/lib/ddra/.env` or `/var/lib/ddra/.config/ddra/ddra.env`; move settings from those files
  into `/etc/ddra/` (#42, #75).
- Paid runs refuse uncommitted code: `ddra-bench run` and `ddra-bench injection` with a `claude-*` agent,
  `ddra-bench shadow repair` when paid, and the live e2e matrix with a real-model scenario. A changed tracked file
  counts, and so does an untracked file under `src/`, `scripts/` or `benchmarks/`. The check runs before any
  model call. `ddra-serve` and `ddra-live` are not checked: they write no benchmark record (#73).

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
- When Docker has no free network address pool, a run waits and retries, as when Docker is down, instead of
  ending `FAILED` at once. It ends `FAILED docker_unavailable` after about half an hour. Found by the burst test
  (#70).
- A bad `DDRA_ALERT_COMMAND`, webhook URL or heartbeat URL muted alerts for 6 hours and then reported healthy. It
  now stops the pass with one line that names the setting, and exit 1; the value is never printed (#75).
- A mistyped `DDRA_BACKUP_MAX_AGE_H` falls back to the default with a warning, and one failing check no longer
  stops the others. The setting is now documented (#75).
- `ddra-live` takes a waiting run out of the queue before it starts it, so the active-run count is right (#74).
- `ddra-offhost open` no longer deletes its input when the input sits in `--out` under a leftover's name. A failed
  `fetch` says "download", not "read-back" (#74).
- Docs: the command hook's size check runs after the tool ends; the EC2 record names its code (`bf4559d`); the
  compose "Not tested" list names the backup-copy job; LINUX.md links UPGRADING.md (#74).
- A repo listed in another case than GitHub's (`Acme/Widget` for `acme/widget`) was never served: poll mode and
  `ddra-live` called every PR a fork. The fork check now compares repo ids. Polls, the webhook catch-up,
  `ddra-live` and the inbox use GitHub's spelling, so a webhook and a poll in different spellings make one run.
  `DDRA_REPOS` drops a repeat in another case (#77).
- A request answered 401, as after an App reinstall, is sent once more with a fresh token, instead of ending the
  run `internal_error` (#77).
- A superseded run no longer starts a successor while the sandbox engine is down. The reaper makes it once the
  engine answers, if that is within 24 hours (#77).
- SETTINGS.md: a stop between the approval re-read and the push replays "approved" (#77).
- When the alert state file cannot be written (a full disk), every due alert is still sent, then one alert that
  says so; the pass exits 1 and sends no dead-man ping. On the Mac an alert is recorded only after it is shown
  (#78).
- A hung database can no longer hang the alert pass. `ddra-alert check` and `ddra-mac alert` allow 10 s to
  connect, 10 s per lock wait, 25 s per query and 30 s in all. Past the lock, query or total limit they send
  `db:timeout`; a connect that fails sends the database-down alert as before (#78).
- A malformed alert state file is read as empty, with a warning. A bad `DDRA_HEALTHZ_URL` is one failed /healthz
  check; the other alerts still go out (#78).
- An unreadable off-host copy record raised no alert: it read as "not configured". Now it gives
  `offhost:unreadable`. Copies that drop out of the settings give a warning that names the record's path (#78).
- The uncommitted-code guard names an installed copy (under `site-packages` or `dist-packages`) by its content
  hash, instead of checking whatever repository encloses it (#78).
- `cryptography` is declared as a dependency; it was imported but came in only through another package. The
  resolved version is unchanged (#78).
- Docs: SECURITY.md (publish retries read the approval again), THREAT_MODEL.md (the active-run limit and what
  does not wait), the compose README (`--locked`, `ddra-offhost`, `backup-copy` runs as root) (#78).

### Security

- `ddra-live` reads the repo settings. Before, it built its runtime with none, so a run started with it skipped
  the allowlist, the per-repo and per-account caps, the repo's approver list and its push policy. Now it reads
  `DDRA_REPO_SETTINGS` or `DDRA_REPOS` as `ddra-serve` does, refuses a repo that is not listed before it calls
  GitHub or the model, and does not start with neither set, or with both
  ([docs/RUNBOOK.md](docs/RUNBOOK.md#start-a-run-by-hand-with-ddra-live)) (#72).
- An off-host copy is checked before anything is written: `ddra-offhost fetch` and `open` refuse a copy that was
  changed, cut, swapped or renamed, and `ddra-mac restore` refuses an encrypted file. Restoring a tampered dump
  would run code, since it holds DBOS state ([docs/THREAT_MODEL.md](docs/THREAT_MODEL.md), T33) (#71).

### Evidence

- The packaged stack on two AWS EC2 hosts (compose `remote` profile; a gVisor sandbox host over mutual TLS),
  20 Dec 2026: the five planned checks passed, plus one real repair with a restore from backup and a sandbox
  engine outage between approval and push. 6 model calls, $0.0258; AWS about $0.13 at list prices
  ([results/live/ec2-two-host-2026-12-20.json](results/live/ec2-two-host-2026-12-20.json)) (#64, #66).
- Burst test on one Mac at $0: up to 200 PRs at 1 check slot, nothing lost, no duplicate run or proposal. With 4
  slots, 2 of 50 runs ended `FAILED` when Docker ran out of network address pools; the repeat passed
  ([docs/RESULTS-burst-1.md](docs/RESULTS-burst-1.md)) (#68).
- The same 50-PR burst with the admission limits, one run each at 1 and 4 slots: 50 of 50 ended as expected in
  both. At 1 slot the earliest proposal came after 28 s (126 and 138 s before), at about the same throughput. At 4
  slots every proposal came within 155 s (212 and 260 s before)
  ([docs/RESULTS-burst-1.md](docs/RESULTS-burst-1.md#after-the-limits-20-dec-2026)) (#70).
- Off-host copies at $0 on one Mac: a real `pg_dump` sent to a local S3-compatible server and through the command
  hook with `cp`, read back, opened and restored into a new database; a replaced copy was refused. Not tested
  against a real cloud bucket (#71).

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

[Unreleased]: https://github.com/ivgenich/durable-upgrade-agent/compare/v0.8.1...HEAD
[0.8.1]: https://github.com/ivgenich/durable-upgrade-agent/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/ivgenich/durable-upgrade-agent/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/ivgenich/durable-upgrade-agent/compare/v0.6.1...v0.7.0
[0.6.1]: https://github.com/ivgenich/durable-upgrade-agent/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/ivgenich/durable-upgrade-agent/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/ivgenich/durable-upgrade-agent/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/ivgenich/durable-upgrade-agent/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/ivgenich/durable-upgrade-agent/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/ivgenich/durable-upgrade-agent/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/ivgenich/durable-upgrade-agent/releases/tag/v0.1.0
