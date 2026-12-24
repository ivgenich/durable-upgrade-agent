# Upgrading

How to move a running install from one release to the next. Each section lists what changes, what you must set
before the restart, and the steps for a Mac (launchd) and a Linux server (systemd). For compose with the released
image, see [With the published image](#with-the-published-image-compose). The release plan and its rules are in
[RELEASES.md](RELEASES.md); the list of changes is in [CHANGELOG.md](../CHANGELOG.md).

Two things hold for every upgrade:

- **Take a backup before.** Restoring it is the only way back. A release with numbered migrations refuses a
  database that a newer release migrated ([OPERATIONS.md](OPERATIONS.md#upgrade)). See [Rolling back](#rolling-back).
- **A new workflow version ends runs in flight.** When `APPLICATION_VERSION` in
  `src/ddra/workflows/dbos_setup.py` changes, the new process ends every run still in flight under the old version
  as `FAILED workflow_version_retired`, including runs waiting for your approval. A run that had already pushed ends
  `NEEDS_HUMAN internal_error_after_push` instead: its commit stays on the PR. Approve or reject what is
  waiting before you upgrade, or accept the loss and nudge those PRs after.

The order is the same each time: look at what is in flight, let it finish, stop the service, back up, change the
settings, get the new code, migrate if needed, start, check. A backup taken while the service is stopped holds
everything up to the stop.

Releases go one step at a time: v0.1.0 to v0.2.0, then v0.2.0 to v0.3.0, then v0.3.0 to v0.4.0, then v0.4.0 to
v0.5.0, then v0.5.0 to v0.6.0, then v0.6.0 to v0.6.1, then v0.6.1 to v0.7.0, then v0.7.0 to v0.8.0, then v0.8.0 to v0.8.1. Skipping a step is not tested. CI tests the step from the last release to the code in the pull request, and v0.3.0 to v0.4.0
([RELEASES.md](RELEASES.md#the-upgrade-test-in-ci)). For example, a jump from v0.1.0 straight to v0.3.0 applies
three migrations (`0001_baseline` adoption, `0002_isolation`, `0003_admission`) and goes from `ddra-9` to `ddra-11`
at one start.

## Summary

| From → to | Workflow version | Schema migrations | Settings you must add | Deploy changes |
|---|---|---|---|---|
| v0.1.0 → v0.2.0 | `ddra-9` → `ddra-10` | `0001_baseline` (adopts the old schema) | none | none |
| v0.2.0 → v0.3.0 | `ddra-10` → `ddra-11` | `0002_isolation`, `0003_admission` | `DDRA_BUDGET_USD_PER_DAY`; in webhook mode, and for `ddra-live`, also a repo list (`DDRA_REPOS` or `DDRA_REPO_SETTINGS`) | new Linux units and `/etc/ddra/alert.env`; compose stack, remote sandbox and off-host copies are new and optional |
| v0.3.0 → v0.4.0 | `ddra-11`, unchanged | `0004_repo_case` | none | none |
| v0.4.0 → v0.5.0 | `ddra-11`, unchanged | none; DBOS changes its own tables at the start | none | a newer build of Postgres 19 in the compose files |
| v0.5.0 → v0.6.0 | `ddra-11`, unchanged | none | none | compose: a memory and a process limit for the service, and log rotation |
| v0.6.0 → v0.6.1 | `ddra-11`, unchanged | none | none | none |
| v0.6.1 → v0.7.0 | `ddra-11`, unchanged | none | none to add; a misspelled `DDRA_*` name must go | none |
| v0.7.0 → v0.8.0 | `ddra-11`, unchanged | none | none to add; `DDRA_MODEL` must be a model with a price | compose: the `admin` job mounts `ddra-state`; a mount for an optional key |
| v0.8.0 → v0.8.1 | `ddra-11`, unchanged | none | none | none |

## From v0.1.0 to v0.2.0

### What changes

- **Workflow version `ddra-9` → `ddra-10`** (#29: the release-notes gate became a recorded step). Every run in
  flight ends at the restart. v0.2.0 also brings the drainer's notice (#44): each such PR gets its proposal
  edited, or one hand-over comment, saying the run ended, that nothing was pushed, and that a new commit or a close
  and reopen starts a new run. This bump is covered by `tests/integration/test_upgrade_version.py`
  (`ddra-9` → `ddra-10`). It was not shown against real GitHub when v0.2.0 shipped.
- **Schema migrations start here** (#37). v0.1.0 has no `schema_migrations` table; it ran `schema.sql` at each
  start. At its start v0.2.0 adopts that database: it builds `0001_baseline.sql` in a scratch schema, compares it
  with your tables, and records the baseline as applied. A table changed by hand stops the start with "cannot be
  adopted" and a list of differences ([OPERATIONS.md](OPERATIONS.md#schema-migrations)). Adoption needs a
  database user with `CREATE` on the database and on schema `public` (the owner is fine).
- **One `ddra-serve` per database** (#36). A second one on the same database refuses to start. `/healthz` and
  `/metrics` are new.
- **`ANTHROPIC_BASE_URL` is ignored** (#41). The client always uses api.anthropic.com. If you set it, remove it.
- **New command `ddra-admin`** with `migrate` and `prune` (#37, #38, #53). Nothing runs it for you in v0.2.0.
- **New setting, optional:** `DDRA_AUTO_RULE` (default `off`; #25). Leave it unset.

### Mac

1. See what is in flight: `uv run ddra-mac report`. Approve or reject what waits, and wait until `runs in flight`
   is `none`, or accept that those runs end.
2. Stop the service: `launchctl bootout gui/$(id -u)/com.ddra.serve`. The alert agent may report it down meanwhile.
3. Back up: `uv run ddra-mac backup`.
4. Get the release: `git fetch --tags && git checkout v0.2.0 && uv sync`.
5. Migrate: the start does it. If `DDRA_DATABASE_URL` names a user that cannot create tables, run
   `uv run ddra-admin migrate` once as the database owner before you start.
6. Start: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ddra.serve.plist`.
7. Check: `uv run ddra-mac status`. The heartbeat should be under a minute old and show `ddra-10`.
   `curl -s http://127.0.0.1:8000/healthz` gives 200.

The launchd templates did not change in this release, so `ddra-mac install` is not needed.

### Linux

1. See what is in flight: `sudo systemctl start ddra-report.service && journalctl -u ddra-report -n 50`. Approve
   or reject what waits, or accept that those runs end.
2. Stop the service: `sudo systemctl stop ddra-serve`.
3. Back up: `sudo systemctl start ddra-backup.service`, then check `journalctl -u ddra-backup -n 20`.
4. Get the release:

   ```sh
   cd /opt/ddra && sudo git fetch --tags && sudo git checkout v0.2.0
   sudo env UV_PYTHON_INSTALL_DIR=/opt/ddra-python uv sync --locked --no-dev
   ```

5. Migrate: the start does it, if the user in `/etc/ddra/db.env` can create tables. Otherwise run
   `ddra-admin migrate` as the owner, in the `systemd-run` form of
   [LINUX.md](LINUX.md#database-upkeep-ddra-admin).
6. Start: `sudo systemctl start ddra-serve`.
7. Check: `curl -s http://127.0.0.1:8000/healthz` gives 200, and `journalctl -u ddra-serve -n 50` shows no
   adoption error.

The systemd units did not change in this release.

## From v0.2.0 to v0.3.0

### What changes

- **Workflow version `ddra-10` → `ddra-11`** (#42: isolation between repositories). Every run in flight ends at the
  restart, with the drainer's notice on each PR (#44). The bump is covered by
  `test_new_version_retires_the_run_and_frees_the_pr[ddra-10-ddra-11]`.
- **Migrations `0002_isolation`** (#42) **and `0003_admission`** (#70). `0002_isolation` adds the installing
  account's id to each run; `0003_admission` adds `repair_runs.waiting`. Both run by themselves at the restart. A
  database user that has only `SELECT`, `INSERT`, `UPDATE` and `DELETE` cannot apply them: start once as the
  owner, or run `ddra-admin migrate` as the owner.
- **`ddra-serve` refuses to start without these** (#42):
  - `DDRA_BUDGET_USD_PER_DAY`: a daily cap over all runs. There is no default amount. New for every mode.
  - A repo list: `DDRA_REPOS` (comma list of `owner/name`), or `DDRA_REPO_SETTINGS` (a TOML file,
    [SETTINGS.md](SETTINGS.md)). Poll mode already needed `DDRA_REPOS` in v0.2.0; webhook mode needs a list now.
    Set one, not both: with both set it refuses too. A repo not listed is ignored.
- **Webhook mode serves only listed repos.** Before, it served every repo the App could see.
- **Approvals:** an edited or hidden `/ddra approve` no longer counts; post a new one. If you list approvers in the
  settings file, each is `{ login = "...", id = ... }`, with the numeric user id
  (`gh api users/<login> --jq .id`).
- **Per-account budgets** are `[accounts.<id>]`, keyed by the id of the user or organization that installed the
  App, not the installation id. A reinstall keeps the same cap.
- **The settings file's owner** must be root, or the user named in `DDRA_REPO_SETTINGS_OWNER`, with no group or
  other write on the file and its folders. The service's own user is refused, unless
  `DDRA_REPO_SETTINGS_SELF_OWNED=true`, the override for one Mac ([SETTINGS.md](SETTINGS.md)).
- **`ddra-live` reads the repo settings** (#72). In v0.2.0 it read none. Now it needs `DDRA_REPOS` or
  `DDRA_REPO_SETTINGS`, as the service does, and refuses a repo that is not listed. With neither set, or with both, it
  does not start. A listed repo's approvers, push policy and caps apply, and so do the account's cap and
  `DDRA_BUDGET_USD_PER_DAY`. Runs from v0.2.0 are retired at the upgrade anyway (`ddra-10` → `ddra-11`). If you used
  `ddra-live` without a list, see the Mac step 9 or Linux step 10 below, and
  [RUNBOOK.md](RUNBOOK.md#start-a-run-by-hand-with-ddra-live). The compose stack has no ready `ddra-live` command yet.
- **Paid benchmark runs refuse uncommitted code** (#73). `ddra-bench run` and `ddra-bench injection` with a
  `claude-*` agent, `ddra-bench shadow repair` when paid, and the live e2e matrix with a real-model scenario stop
  before any model call if the checkout has a changed tracked file, or an untracked file under `src/`, `scripts/`
  or `benchmarks/`. Commit or remove the change, or pass `--allow-dirty` (it prints a banner and stamps
  `dirty_diff` in the records). `ddra-serve` and `ddra-live` are not checked.
- **Load limits** (#70). New optional settings `DDRA_MAX_ACTIVE_RUNS` (default 5 per check slot) and
  `DDRA_MAX_CONCURRENT_INSTALLS` (default 4). New runs from the inbox may wait before they start; successor runs
  and `ddra-live` runs do not wait. When Docker has
  no free network, a run now waits and retries instead of failing at once
  ([OPERATIONS.md](OPERATIONS.md#load-limits)).
- **Off-host backup copies** (#71). Off unless you set `DDRA_BACKUP_COPY_TO`; nothing changes until you do. They
  need a key file (`DDRA_BACKUP_COPY_KEY_FILE`, 64 hex characters, mode 0600); keep a second copy of the key off
  the host. A new command, `ddra-offhost`, comes with `uv sync`. On Linux the settings go in the optional
  `/etc/ddra/backup-copy.env`, read by the new `ddra-backup.service` (step 5 copies in the new unit; the example
  is `deploy/linux/env/backup-copy.env.example`). The compose job needs
  Docker Compose 2.24 or later.
- **Alerts** (#75). On Linux, the `ddra-alert` sent log now keeps one entry per channel, so each alert still active is
  sent once more after the upgrade. The Mac alert agent (`ddra-mac alert`) keeps one entry per alert, as before. A bad
  `DDRA_ALERT_COMMAND`, webhook URL or heartbeat URL now stops the alert pass with exit 1, where before it muted
  alerts for 6 hours: run the alert test of [LINUX.md](LINUX.md#alerts) after the upgrade. The alert command no longer
  gets `DDRA_*` or ddra's secrets in its environment; if your command read one of them, give it its own setting. New
  optional settings: `DDRA_ALERT_WAITING_H` (default 6), an alert for a run waiting that long to start;
  `DDRA_BACKUP_MAX_AGE_H` (default 30) is now documented, and a bad value falls back with a warning.
- **Alert time limits and a new gauge** (#78). The alert passes (`ddra-alert check`, `ddra-mac alert`) give the
  database 10 s to connect, 10 s per lock wait, 25 s per query and 30 s in all. Past the lock, query or total
  limit they send `db:timeout`.
  `ddra-mac report`, `status` and `notify` keep only the connect limit, so they can still wait on a hung
  database. New alerts `offhost:unreadable` and one for an alert state file that cannot be written. New gauge
  `ddra_backup_offhost_record_unreadable`: add it to your scrape rules if you alert from `/metrics`.
- **Repo name case** (#77). A repo listed in another case than GitHub's (`Acme/Widget` for `acme/widget`) is now
  served. In poll mode, open bump PRs that were refused as forks before the upgrade get a run only on a new head,
  or by hand with `ddra-live`: the poller gives a head the same delivery id each time, and a processed delivery
  is kept for 14 days.
- **`DDRA_ENV_FILES=none`** stops the service from reading `.env` and `~/.config/ddra/ddra.env`. Every Linux unit
  (`ddra-serve`, `ddra-backup`, `ddra-report`, `ddra-alert`, `ddra-prune`) and compose set it. Unset, both files
  are read as before. The v0.2.0 units did not set it and ran in `/var/lib/ddra`, so they read
  `/var/lib/ddra/.env` and `/var/lib/ddra/.config/ddra/ddra.env`; the v0.3.0 units read neither (Linux step 4).
  On Linux, a ddra tool you run by hand as the `ddra` user needs it too
  ([LINUX.md](LINUX.md#database-upkeep-ddra-admin)).
- **New on Linux** (#43): `ddra-alert.timer` (alerts every 5 minutes) and `ddra-prune.timer` (off until you enable
  it). `ddra-alert.service` reads `/etc/ddra/alert.env`, which must exist.
- **New and optional** (#43): the compose stack ([deploy/compose/README.md](../deploy/compose/README.md)) and the
  sandbox on a second Docker host over mutual TLS ([REMOTE-SANDBOX.md](REMOTE-SANDBOX.md)). They are new installs.
  Moving a running Mac or systemd install onto compose is not described or tested; restore a backup into the
  compose Postgres if you try it ([RUNBOOK.md](RUNBOOK.md#restore-from-backup)).

The full checklist for `ddra-11` is in [OPERATIONS.md](OPERATIONS.md#upgrade). This upgrade has not been run on a
real host yet. `test_upgrade_version.py` covers the version bump; `test_migrate_upgrade.py` applies the migrations
from the schema before numbered migrations, not from a database v0.2.0 made.

### Mac

1. See what is in flight: `uv run ddra-mac report`. Approve or reject what waits, and wait until `runs in flight`
   is `none`, or accept that those runs end.
2. Stop the service: `launchctl bootout gui/$(id -u)/com.ddra.serve`.
3. Back up: `uv run ddra-mac backup`.
4. Settings. In `~/.config/ddra/ddra.env`, add what is not already set:

   ```sh
   DDRA_BUDGET_USD_PER_DAY=2        # your number; this one is only an example
   DDRA_REPOS=owner/repo1,owner/repo2
   ```

   Or, for per-repo settings, write the TOML file from [SETTINGS.md](SETTINGS.md) and set
   `DDRA_REPO_SETTINGS=/path/to/repos.toml` (with `DDRA_REPO_SETTINGS_SELF_OWNED=true` if you own it), and
   remove `DDRA_REPOS`.
5. Get the release: `git fetch --tags && git checkout v0.3.0 && uv sync`.
6. Migrate: the start does it. If `DDRA_DATABASE_URL` names a user that cannot alter tables, run
   `uv run ddra-admin migrate` once as the database owner.
7. Start: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ddra.serve.plist`. If it does not come
   up, its log names the missing setting.
8. Check: `uv run ddra-mac status` shows `ddra-11` and a fresh heartbeat. Each PR whose run was ended has the
   notice.
9. `ddra-live` reads the same `~/.config/ddra/ddra.env`, so the list from step 4 covers it. Never give it a list
   of its own on the command line ([RUNBOOK.md](RUNBOOK.md#start-a-run-by-hand-with-ddra-live)).

The launchd templates did not change in this release, so `ddra-mac install` is not needed.

### Linux (systemd)

1. See what is in flight: `sudo systemctl start ddra-report.service && journalctl -u ddra-report -n 50`. Approve
   or reject what waits, or accept that those runs end.
2. Stop the service: `sudo systemctl stop ddra-serve`.
3. Back up: `sudo systemctl start ddra-backup.service`, then check `journalctl -u ddra-backup -n 20`.
4. Settings. Add `DDRA_BUDGET_USD_PER_DAY`, and `DDRA_REPOS` if it is not already set (or `DDRA_REPO_SETTINGS`
   with a root-owned file), to `/etc/ddra/ddra.env`. If `/var/lib/ddra/.config/ddra/ddra.env` or
   `/var/lib/ddra/.env` exists, move its settings into `/etc/ddra/ddra.env` (secrets into `secrets.env`) and
   delete it: the v0.3.0 units no longer read either file. Create the alert settings from the v0.3.0 example (the
   checkout below has not happened yet), then set `DDRA_ALERT_WEBHOOK_URL` or `DDRA_ALERT_COMMAND` (one is
   required, or every pass exits 1), and optionally `DDRA_ALERT_HEARTBEAT_URL` ([LINUX.md](LINUX.md#alerts)):

   ```sh
   cd /opt/ddra && sudo git fetch --tags
   sudo git -C /opt/ddra show v0.3.0:deploy/compose/env/alert.env.example | sudo install -m 0600 /dev/stdin /etc/ddra/alert.env
   ```

5. Get the release and the new units. The `cp` overwrites the units in `/etc/systemd/system`: if you edited
   them there, save your changes before, and keep them in drop-ins (`sudo systemctl edit <unit>`) from now on.

   ```sh
   cd /opt/ddra && sudo git checkout v0.3.0
   sudo env UV_PYTHON_INSTALL_DIR=/opt/ddra-python uv sync --locked --no-dev
   sudo cp deploy/linux/systemd/* /etc/systemd/system/ && sudo systemctl daemon-reload
   sudo systemd-analyze verify /etc/systemd/system/ddra-*.service /etc/systemd/system/ddra-*.timer
   ```

6. Migrate: the start does it, if the user in `/etc/ddra/db.env` can alter tables. Otherwise run
   `ddra-admin migrate` as the owner, in the `systemd-run` form of
   [LINUX.md](LINUX.md#database-upkeep-ddra-admin).
7. Start: `sudo systemctl start ddra-serve && sudo systemctl enable --now ddra-alert.timer`.
8. Check: `curl -s http://127.0.0.1:8000/healthz` gives 200, `journalctl -u ddra-serve -n 50` shows no settings
   error, and `sudo systemctl start ddra-report.service && journalctl -u ddra-report -n 20` shows `ddra-11` in its
   heartbeat line. Then test the alert channel with the `ddra-alert test` command in [LINUX.md](LINUX.md#alerts).
9. Optional: after one dry run of `ddra-admin prune` ([LINUX.md](LINUX.md#database-upkeep-ddra-admin)),
   `sudo systemctl enable --now ddra-prune.timer`.
10. If you start runs by hand: a `ddra-live` run from a shell does not see `/etc/ddra/*.env`, so it finds no list
    and does not start. Run it with the unit's settings, user and key, with the `systemd-run` command in
    [RUNBOOK.md](RUNBOOK.md#start-a-run-by-hand-with-ddra-live). That command was checked only in containers, with
    a stub in place of `ddra-live`.

Not shown on a real Linux host yet: the timers of this setup, and this upgrade itself. The two-host EC2 run used
the compose stack, not these units ([LINUX.md](LINUX.md)).

## From v0.3.0 to v0.4.0

### What changes

- **No new workflow version.** It stays `ddra-11`, so runs in flight resume after the restart.
- **Migration `0004_repo_case`.** GitHub names are not case-sensitive. Before, a repo whose owner changed only
  the case of its name (`Acme/Widget` to `acme/widget`) could get a second active run on one pull request, and a
  head a person had rejected could run again. The migration replaces the one-active-run index with one that
  ignores case. The code's run lookups by repo ignore case too. Run ids do not change: a run in flight keeps its
  id. The migration also adds two indexes to `audit_events`, so the audit reads by run no longer scan the table.
- **How long it takes.** It builds three indexes. The time grows with the size of `audit_events`; `repair_runs`
  has one row per run and is small. On a test database (Postgres 19 in Docker on a Mac) with 1,000,000 audit rows
  and 20,050 runs it took 1.7 s. To see your size: `SELECT count(*) FROM audit_events;`.
- **What it locks.** It runs in one transaction, so the indexes cannot be built `CONCURRENTLY`. It holds
  `repair_runs` locked against reads and writes until it ends, and writes to `audit_events` wait while its
  indexes are built. Run it with the service stopped, as the steps below do. If another session holds a lock on
  either table for 10 s, the migration stops and changes nothing.
- **It can refuse.** If a pull request already has two active runs whose repo names differ only by case, the new
  index cannot be built. The migration then stops with `migration 0004_repo_case stopped: pull requests with more
  than one active run, ...`, names the repo, the PR and the run ids, and changes nothing. The database stays at
  `0003`, so v0.3.0 still runs on it. Start v0.3.0 again, let one of those runs end (approve or reject what it
  waits for), then upgrade again. You can look before you upgrade:

  ```sql
  SELECT lower(repo), pr_number, array_agg(run_id) FROM repair_runs
  WHERE NOT terminal GROUP BY 1, 2 HAVING count(*) > 1;
  ```

  No rows means the migration will not refuse.
- **It needs the table owner.** Building an index needs the owner of the table. A database user with only
  `SELECT`, `INSERT`, `UPDATE` and `DELETE` cannot apply it: run `ddra-admin migrate` once as the owner.
- **Runs an outage ended no longer count toward the limit of 3 runs per head.** A run that ended `FAILED` with
  `github_unavailable`, `model_unavailable`, `docker_unavailable`, `database_unavailable`, `service_unavailable` or
  `workflow_version_retired` is not counted (#86). Before, the original run and two outage retries used up the
  head, and a person's reopen was refused. So a head can now get more than 3 runs when outages end some of them.
  Every other ending still counts, a crash loop included. A `model_unavailable` run may have spent money; the daily
  caps still bound it. Nothing to set.
- **Two new commands, nothing to set.** `ddra-admin runs retry` gives the PRs of runs an outage ended a new run
  ([RUNBOOK.md](RUNBOOK.md#restart-the-runs-an-outage-ended-ddra-admin-runs-retry)). `ddra-admin doctor owner/repo`
  says why a repo gets no run ([OPERATIONS.md](OPERATIONS.md#why-does-a-repo-get-no-run)).

`tests/integration/test_migrate_repo_case.py` applies the migration on a database at `0003` with rows, and checks
the refusal. In CI, `tests/upgrade` takes a database made by v0.3.0's own code through this upgrade with v0.4.0's
code: every row is kept, a run waiting for approval goes on and pushes once, a run waiting for CI goes on, the
refusal changes nothing and the retry works after one of the two runs has ended, and a v0.3.0 backup, restored,
works with v0.3.0 again. That uses a fake GitHub, a fake sandbox and a scripted model. This upgrade has not been run
on a real host yet, and CI does not run the Mac, Linux or compose steps below.

### Mac

1. Look for runs the migration would refuse. Use your `DDRA_DATABASE_URL` from `~/.config/ddra/ddra.env` in place
   of the URL below:

   ```sh
   psql "postgresql://<you>@127.0.0.1:5432/ddra" -c "SELECT lower(repo), pr_number, array_agg(run_id)
     FROM repair_runs WHERE NOT terminal GROUP BY 1, 2 HAVING count(*) > 1;"
   ```

   No rows: go on. A row: approve or reject what one of those runs waits for, wait until it ends, and run the query
   again.
2. Stop the service: `launchctl bootout gui/$(id -u)/com.ddra.serve`.
3. Back up: `uv run ddra-mac backup`.
4. Get the release: `git fetch --tags && git checkout v0.4.0 && uv sync`.
5. Migrate: `uv run ddra-admin migrate`. It lists the applied versions; the last line is `0004_repo_case`. If
   `DDRA_DATABASE_URL` names a user that cannot alter tables, run `uv run ddra-admin --database-url <owner's URL>
   migrate`. The start in step 6 would also migrate, but by hand you see a refusal at once.
   If it stops with `migration 0004_repo_case stopped: pull requests with more than one active run`, nothing
   changed and the database is still at `0003`. Go back: `git checkout v0.3.0 && uv sync`, then start the service
   as in step 6. Let one of the runs it names end, then start again at step 1.
6. Start: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ddra.serve.plist`.
7. Check: `uv run ddra-mac status` shows `ddra-11` and a fresh heartbeat.

### Linux (systemd)

1. Look for runs the migration would refuse. With the local Postgres container:

   ```sh
   sudo docker exec ddra-postgres psql -U ddra -d ddra -c "SELECT lower(repo), pr_number, array_agg(run_id)
     FROM repair_runs WHERE NOT terminal GROUP BY 1, 2 HAVING count(*) > 1;"
   ```

   On RDS, run the same query with `psql` and the URL in `/etc/ddra/db.env`. No rows: go on. A row: approve or
   reject what one of those runs waits for, wait until it ends, and run the query again.
2. Stop the service: `sudo systemctl stop ddra-serve`.
3. Back up: `sudo systemctl start ddra-backup.service`, then check `journalctl -u ddra-backup -n 20`.
4. Get the release:

   ```sh
   cd /opt/ddra && sudo git fetch --tags && sudo git checkout v0.4.0
   sudo env UV_PYTHON_INSTALL_DIR=/opt/ddra-python uv sync --locked --no-dev
   ```

5. Migrate: `ddra-admin migrate`, in the `systemd-run` form of
   [LINUX.md](LINUX.md#database-upkeep-ddra-admin), as a user that owns the tables. The last line it lists is
   `0004_repo_case`.
   If it stops with `migration 0004_repo_case stopped: pull requests with more than one active run`, nothing
   changed and the database is still at `0003`. Go back:

   ```sh
   cd /opt/ddra && sudo git checkout v0.3.0
   sudo env UV_PYTHON_INSTALL_DIR=/opt/ddra-python uv sync --locked --no-dev
   sudo systemctl start ddra-serve
   ```

   Let one of the runs it names end, then start again at step 1.
6. Start: `sudo systemctl start ddra-serve`.
7. Check: `curl -s http://127.0.0.1:8000/healthz` gives 200, and `journalctl -u ddra-serve -n 50` shows no error.

**Compose** (not run on a host): with `$c` as in [deploy/compose/README.md](../deploy/compose/README.md), run the
step 1 check query with `$c exec -T postgres psql -U ddra -d ddra -c "..."`, take a backup
(`$c run --rm --no-deps backup`), check out v0.4.0 and rebuild the image (`sudo docker build -f deploy/image/Dockerfile -t ddra:local .`), then `$c stop ddra-remote`,
`$c run --rm --no-deps admin ddra-admin migrate` and `$c up -d --wait`. With the local profile, stop `ddra-local`
instead. On the same refusal, check out v0.3.0, rebuild, and start again.

With the image CI publishes instead of a build: [With the published image](#with-the-published-image-compose).

Going back to v0.3.0 after the migration needs the backup: v0.3.0 refuses a database at `0004`. See
[Rolling back](#rolling-back).

## From v0.4.0 to v0.5.0

Runs in flight go on: the workflow version is still `ddra-11`. No ddra migration and no setting you must add. This
upgrade has not been run on a real host; what was tried is under DBOS below.

### What changes

- **New optional settings**, both off by default: `DDRA_STATUS_CHECK`, a check on the PR, which needs the App permission
  `checks: write` ([OPERATIONS.md](OPERATIONS.md#the-status-check)); and `DDRA_METRICS_HOSTS`, for a Prometheus server on
  another host or container ([OPERATIONS.md](OPERATIONS.md#scrape-metrics-from-another-host-or-container)).
- **More npm test setup files are protected.** A run in flight that has already edited such a file ends with a person or
  `FAILED`, unless its checks are recorded; then it goes on to approval as before.
- **New optional key in the settings file: `extra_update_bots`**, per repo ([SETTINGS.md](SETTINGS.md#update-bots)).
  Nothing to set: without it the service takes Dependabot and Renovate, as before. No new environment variable, no
  migration, and the workflow version stays `ddra-11`.
- **Python projects see their own name and version.** After the install the service writes them for
  `importlib.metadata` ([OPERATIONS.md](OPERATIONS.md#python-projects-what-the-tests-see)). A project whose tests ended
  `base_already_red` for this reason may now get a proposal. A project whose tests expect not to find itself may now
  fail on the base branch. The same goes for a project with a dynamic version and a fallback
  (`except PackageNotFoundError: ...`): it now gets the marker `0.0.0+ddra.unknown` instead of its fallback, and if its
  code cannot use that as a version, the run ends with a person. No setting, no migration, and the workflow version
  stays `ddra-11`.
- **Python runs in progress during that upgrade** may have some checks without the metadata and later ones with it:
  - Base checked without it, the patch with it: a test that then stops passing sends the run to a person.
  - The PR's head checked without it, the patch with it: a head that failed only because the metadata was missing can
    make a patch that was not needed look like a repair. With the default settings it is a
    proposal that a person must approve, and it is never pushed by itself.
- **DBOS 3.7.0 to 3.9.0.** DBOS changes its own tables at the service's start: it adds columns, a table and
  indexes. This is not one of ddra's migrations. The database user must own the `dbos` tables, as in the setups described
  here. Runs in progress go on.
  - **If your database user does not own them,** the start stops with `must be owner of table workflow_status`. With the
    service stopped, run DBOS's own migration once from the new code, as the owner:
    `uv run dbos migrate --sys-db-url <the owner's URL> --app-role <your service's user>`. `--app-role` gives
    your user its rights on the tables, the new one included. Then start the service. The URL is on the command line,
    so other users of the host can see it in `ps` while it runs. Tried on a scratch database on 22 December 2026 with a
    one-step DBOS workflow, not with the service.
  - **Start the new service once before `ddra-admin prune`.** Until then prune stops with `column
    workflow_status.object_name does not exist` and deletes nothing. If you use a prune timer, stop it during the upgrade.
  - Tried on 22 December 2026 with a fake GitHub and a scripted model, not on a host: runs of v0.4.0 that waited for
    approval or CI finished on the new version after a kill, and v0.4.0 finished them on a database that DBOS 3.9.0 had
    already changed.
- **A newer build of Postgres 19** in the compose files. The major version is the same, so the data stays. The database
  container is made again at the next `up`.
- **Stricter or new behaviour**, with nothing to set:
  - `/healthz` and `/metrics` answer 403 to a request with two Host headers or a malformed one. Check a proxy or a probe
    of your own.
  - A PR's author must have GitHub's user type `Bot`, not only the right login. Dependabot and Renovate have it.
  - `expected_value_changed` reports more, and flags some correct edits. Under the default `approve_first` it is a warning.
  - When the search for npm setup files reaches a limit, such as a config or `package.json` over 1 MB, every edit to a JS
    or TS file is refused.
  - A Python run can end with the new reason `metadata_write_failed`.
- **Going back to v0.4.0, if you turned on `DDRA_STATUS_CHECK`:** let the open runs end before you go back. v0.4.0 reads a
  check that v0.5.0 left open as CI and waits for it. Turning the setting off does not close it. This comes from reading
  the code; that way back was not run.
- **Going back to v0.4.0:** DBOS needs no restore: v0.4.0 works on the changed tables. Take the backup before the upgrade
  anyway. Remove `extra_update_bots` from the file before you start the old code. v0.4.0 refuses
  keys it does not know, so it would not start. Reject or finish the waiting proposals on listed bots' PRs before
  that: v0.4.0 does not check the PR's author when it reads an approval, so they could still be approved and pushed.

### Mac

1. Stop the service: `launchctl bootout gui/$(id -u)/com.ddra.serve`.
2. Back up: `uv run ddra-mac backup`.
3. Get the release: `git fetch --tags && git checkout v0.5.0 && uv sync`.
4. Start: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ddra.serve.plist`. DBOS changes its tables now.
5. Check: `uv run ddra-mac status` shows `ddra-11` and a fresh heartbeat. From here on `ddra-admin prune` works again.

If Postgres runs from this repository's `compose.yaml`, `docker compose up -d --wait` makes its container again with the newer
build. Do it between steps 3 and 4.

### Linux (systemd)

1. Stop the prune timer if you use one, then the service: `sudo systemctl stop ddra-prune.timer ddra-serve`.
2. Back up: `sudo systemctl start ddra-backup.service`, then check `journalctl -u ddra-backup -n 20`.
3. Get the release:

   ```sh
   cd /opt/ddra && sudo git fetch --tags && sudo git checkout v0.5.0
   sudo env UV_PYTHON_INSTALL_DIR=/opt/ddra-python uv sync --locked --no-dev
   ```

   With the local Postgres container of `deploy/linux/postgres/`, make it again with the newer build now:
   `sudo docker compose -f /opt/ddra/deploy/linux/postgres/compose.yaml up -d --wait`. The data stays in its volume.
4. Start: `sudo systemctl start ddra-serve`. DBOS changes its tables now, so the user in the service's database URL must
   own them.
5. Check: `curl -s http://127.0.0.1:8000/healthz` gives 200, and `journalctl -u ddra-serve -n 50` shows no error. If
   you stopped the prune timer, start it again: `sudo systemctl start ddra-prune.timer`.

**Compose:** [With the published image](#with-the-published-image-compose). If you use the prune timer, stop it before
step 3 there (`sudo systemctl stop ddra-compose-prune.timer`) and start it again after the last step.

## From v0.5.0 to v0.6.0

Runs in flight go on: the workflow version is still `ddra-11`. No migration and no setting you must add. DBOS stays at
3.9.0. This upgrade has not been run on a real host; CI runs it with a fake GitHub and a scripted model.

### What changes

- **The database password could be in your log.** Up to v0.5.0, `ddra-serve`, `ddra-admin` and `ddra-live` could
  print it, or a part of it, when `DDRA_DATABASE_URL` was malformed, for example with a `%` in the password that is not
  written `%25`; `ddra-mac backup` did for a few rare characters. If a start or a command ever failed on the database URL,
  look in the log of that time for `invalid percent-encoded token`, `in connection info string`, `unexpected spaces
  found`, `failed to resolve host` or `invalid characters under NFKC`. Change the password if any part of it is there.
  v0.6.0 does not clean old logs.
- **A new alert, on by default:** `ddra-alert` reports no contact with GitHub for over 2 hours. `DDRA_ALERT_GITHUB_H`
  changes the time (at least 1.5). An idle service now reads one listed repo after 15 minutes without contact. The Mac
  alert agent does not have this alert ([OPERATIONS.md](OPERATIONS.md#contact-with-github)).
- **Compose: limits for the service container**, 8 GB of memory and 1024 processes. If you raised
  `DDRA_MAX_ACTIVE_RUNS` or `DDRA_MAX_CONCURRENT_CHECKS` and serve large repositories, set `DDRA_SERVICE_MEMORY` in
  `compose.env` first ([Limits](../deploy/compose/README.md#limits)). The logs of the service and of Postgres rotate, so
  the next `up` makes both containers again. The data stays in its volume. Docker drops a container's old log with the
  container: save it first if you need it. Both now always use Docker's `json-file` driver. If your Docker sends logs
  elsewhere by default, such as to journald, change `x-logging` in `compose.yaml` before the `up`.
- **New reason codes.** Some runs that ended `internal_error:<type>` now end `checkout_refused`, `github_refused`,
  `repo_moved` or `sandbox_failed`. Change a dashboard or a script of your own that looks for the old codes.
- **A PR with 5,000 comments or more cannot be approved.** The run ends `too_many_comments`.
- **Common setup errors are one line**, not a traceback: a bad setting, a database that refuses the login, a GitHub that
  does not answer. The exit codes are the same.
- **A status check that v0.5.0 gave up closing stays open.** Only refusals from v0.6.0 on are tried again every hour.
- **Going back to v0.5.0:** the old code is enough, with no restore, and runs in flight go on. Take the backup anyway. A
  webhook delivery whose wake failed just before you go back can start a new run on v0.5.0. This comes from reading the
  code; that way back was not run.

### Mac

1. Stop the service: `launchctl bootout gui/$(id -u)/com.ddra.serve`.
2. Back up: `uv run ddra-mac backup`.
3. Get the release: `git fetch --tags && git checkout v0.6.0 && uv sync`.
4. Start: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ddra.serve.plist`.
5. Check: `uv run ddra-mac status` shows `ddra-11` and a fresh heartbeat, and `uv run ddra-serve --version` shows 0.6.0.

### Linux (systemd)

1. Stop the service: `sudo systemctl stop ddra-serve`.
2. Back up: `sudo systemctl start ddra-backup.service`, then check `journalctl -u ddra-backup -n 20`.
3. Get the release:

   ```sh
   cd /opt/ddra && sudo git fetch --tags && sudo git checkout v0.6.0
   sudo env UV_PYTHON_INSTALL_DIR=/opt/ddra-python uv sync --locked --no-dev
   ```

4. Start: `sudo systemctl start ddra-serve`.
5. Check: `curl -s http://127.0.0.1:8000/healthz` gives 200, and `journalctl -u ddra-serve -n 50` shows no error.

**Compose:** [With the published image](#with-the-published-image-compose).

## From v0.6.0 to v0.6.1

Runs in flight go on: the workflow version is still `ddra-11`. No migration, no setting to add, and `compose.yaml` is
the same. This upgrade has not been run on a real host; CI runs it with a fake GitHub and a scripted model.

### What changes

- **A run survives 200 starts of the service, not 20.** Runs already in flight get the new limit at the next start.
  A run that v0.6.0 ended with `workflow_max_recovery_attempts_exceeded` stays ended: `ddra-admin runs retry
  --include-crashed` gives its PR a new run, which pays for its model calls again. It looks at the last 24 hours; `--since` looks further back.
- **The service in a container stops when asked.** The stop in this upgrade is still the old one: v0.6.0 may
  take until Docker kills it (10 seconds by default). Nothing is lost by that.

**Going back to v0.6.0:** the code is enough, no restore. v0.6.0 ends a run in flight at its next start if the service
has already started 21 times or more in that run's life. Approve or reject what waits before you go back. This comes
from reading the code; that way back was not run.

### Mac

1. Stop the service: `launchctl bootout gui/$(id -u)/com.ddra.serve`.
2. Back up: `uv run ddra-mac backup`.
3. Get the release: `git fetch --tags && git checkout v0.6.1 && uv sync`.
4. Start: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ddra.serve.plist`.
5. Check: `uv run ddra-mac status` shows `ddra-11` and a fresh heartbeat, and `uv run ddra-serve --version` shows 0.6.1.

### Linux (systemd)

1. Stop the service: `sudo systemctl stop ddra-serve`.
2. Back up: `sudo systemctl start ddra-backup.service`, then check `journalctl -u ddra-backup -n 20`.
3. Get the release:

   ```sh
   cd /opt/ddra && sudo git fetch --tags && sudo git checkout v0.6.1
   sudo env UV_PYTHON_INSTALL_DIR=/opt/ddra-python uv sync --locked --no-dev
   ```

4. Start: `sudo systemctl start ddra-serve`.
5. Check: `curl -s http://127.0.0.1:8000/healthz` gives 200, and `journalctl -u ddra-serve -n 50` shows no error.

**Compose:** [With the published image](#with-the-published-image-compose).

## From v0.6.1 to v0.7.0

Runs in flight go on: the workflow version is still `ddra-11`. No migration, no setting to add, and `compose.yaml` is
the same. This upgrade has not been run on a real host; CI runs it with a fake GitHub
and a scripted model.

### What changes

- **A misspelled setting stops the start.** `ddra-serve` and `ddra-live` refuse to start when a `DDRA_*` name is
  unknown, in the environment, `.env` or `~/.config/ddra/ddra.env`. v0.6.1 ignored it. The error names it and the
  closest known name. Look for such a name before you restart, for example a setting of your own that starts with
  `DDRA_`, and correct or remove it. `DDRA_ENV_FILES` may only be `none`, or left out.
- **The model no longer sees secrets of a known form.** Nothing to set. A repair that needs a file such as `.env` works
  without it, so it may end with a person where v0.6.1 went on. Text recorded before the upgrade stays as it is: prune
  old runs if a secret may be in it ([OPERATIONS.md](OPERATIONS.md#pruning)).
- **The audit trail says who approved.** A push approved after the upgrade has the approver, the comment's id and the
  patch hash in its `PUBLISHING` row. Rows written before stay as they are.

**Going back to v0.6.1:** the code is enough, no restore. This comes from reading the code; that way back was not run.

### Mac

1. Stop the service: `launchctl bootout gui/$(id -u)/com.ddra.serve`.
2. Back up: `uv run ddra-mac backup`.
3. Get the release: `git fetch --tags && git checkout v0.7.0 && uv sync`.
4. Start: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ddra.serve.plist`.
5. Check: `uv run ddra-mac status` shows `ddra-11` and a fresh heartbeat, and `uv run ddra-serve --version` shows 0.7.0.

### Linux (systemd)

1. Stop the service: `sudo systemctl stop ddra-serve`.
2. Back up: `sudo systemctl start ddra-backup.service`, then check `journalctl -u ddra-backup -n 20`.
3. Get the release:

   ```sh
   cd /opt/ddra && sudo git fetch --tags && sudo git checkout v0.7.0
   sudo env UV_PYTHON_INSTALL_DIR=/opt/ddra-python uv sync --locked --no-dev
   ```

4. Start: `sudo systemctl start ddra-serve`.
5. Check: `curl -s http://127.0.0.1:8000/healthz` gives 200, and `journalctl -u ddra-serve -n 50` shows no error.

**Compose:** [With the published image](#with-the-published-image-compose).

## From v0.7.0 to v0.8.0

Runs in flight go on: the workflow version is still `ddra-11`. No migration, no setting to add. `compose.yaml` changed. This
upgrade ran on a Linux server on 24 December 2026, with systemd (a run of v0.7.0 waited for approval) and with compose (a run of
v0.8.0 waited, and the stack went back to v0.7.0 and forward again) ([record](../results/linux/upgrade-2026-12-24.json)).

### What changes

- **New runs wait while a daily cap is full**, where v0.7.0 started them and ended them `agent_budget`. Nothing to set.
  Expect runs that wait for hours when a cap is tight, and an alert after `DDRA_ALERT_WAITING_H`
  ([RUNBOOK.md](RUNBOOK.md#runs-held-by-a-daily-cap)). A new run waits for room for 2.5 times what one model call reserves:
  $0.86 with the default model. A smaller cap still works, one run at a time, with a warning in the log.
- **New reason code `daily_cap`** (`NEEDS_HUMAN`) for a run a daily cap stopped part-way. `agent_budget` now means the
  run's own limits. Change a dashboard or a script of your own that looks for `agent_budget`. Runs that ended before the
  upgrade keep their code.
- **A model with no price stops the start.** `ddra-serve` and `ddra-live` refuse to start when `DDRA_MODEL` has no price
  in ddra's price file. v0.7.0 started, and each run paid for one call and ended with a person. The default model has a
  price. If you set another, check before you stop the old service: the models with a price are in
  `src/ddra/pricing/anthropic-2026-12-22.json`. If the new version does not start, runs in flight wait in the database;
  correct the setting and start again.
- **New optional setting:** `DDRA_MODEL_FALLBACK` (default `true`, as v0.7.0 behaves). `false` turns off the API beta in
  which another Anthropic model may answer ([OPERATIONS.md](OPERATIONS.md#the-model-its-price-and-the-fallback)).
- **Going back to v0.7.0, if you set `DDRA_MODEL_FALLBACK`:** remove the line before. v0.7.0 does not know the name and
  does not start with it.
- **New reason code `model_refused`.** Runs the model API refused for the key, the credit, a spend limit or the model id
  ended `internal_error:<type>` (a monthly spend cap: `model_unavailable`). Now they end `FAILED model_refused`, with no
  comment on the PR, and `ddra-admin runs retry` restarts them. Change a dashboard or a script of your own that looks
  for the old codes. Runs that ended before the upgrade keep their code, and `runs retry` does not take
  `internal_error:*`: close and reopen those PRs.
- **Going back to v0.7.0 with a run that is just ending `model_refused`:** v0.7.0 cannot read that record. The run ends
  `internal_error:AttributeError` with a comment on the PR. Close and reopen the PR to get a new run.
- **Two new alerts**, with nothing to set: a run ended `model_refused`, and the last 3 runs all failed
  ([RUNBOOK.md](RUNBOOK.md#the-alert-says-the-model-api-refused-a-call)).
- **`ddra-admin prune --apply` deletes trace files.** Until now nothing deleted `<run>.spans.jsonl` in `runs/traces` under
  `DDRA_WORK_DIR`. Now those of runs older than the retention (90 days by default) go, also without `--export-audit`, and
  so also from the shipped prune timers. If you use one and want to keep old trace files, copy them away before you
  upgrade. `ddra-admin prune` shows how many would go.
- **`ddra-admin prune --database-url URL`** now also reads the service's settings, to find the trace files, and stops at an
  invalid one.
- **New optional setting:** `DDRA_ATTEST_KEY_PATH`, off by default, signs a record of each approved push
  ([ATTESTATION.md](ATTESTATION.md)). Only a run approved after the
  upgrade can get a record. For a check made before the upgrade the record says that its image is not known.
- **Going back to v0.7.0, if you set `DDRA_ATTEST_KEY_PATH`:** remove the line before. v0.7.0 does not know the name and does
  not start with it. The records stay in the database, and v0.7.0 ignores them.
- **Compose:** `compose.yaml` has a mount for the optional signing key, and the `admin` job mounts the `ddra-state` volume. With an older `compose.yaml` prune cannot see the trace files,
  and says so.

**Going back to v0.7.0:** the code is enough, no restore, after the two setting lines above are out. That way back ran on the same
server, with a run waiting that was then approved and pushed.

### Mac

1. Check that the model has a price, as above, if you set `DDRA_MODEL`. Stop the service:
   `launchctl bootout gui/$(id -u)/com.ddra.serve`.
2. Back up: `uv run ddra-mac backup`.
3. Get the release: `git fetch --tags && git checkout v0.8.0 && uv sync`.
4. Start: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ddra.serve.plist`.
5. Check: `uv run ddra-mac status` shows `ddra-11` and a fresh heartbeat, and `uv run ddra-serve --version` shows 0.8.0.

### Linux (systemd)

1. Check that the model has a price, as above, if you set `DDRA_MODEL`. Stop the service: `sudo systemctl stop ddra-serve`.
2. Back up: `sudo systemctl start ddra-backup.service`, then check `journalctl -u ddra-backup -n 20`.
3. Get the release:

   ```sh
   cd /opt/ddra && sudo git fetch --tags && sudo git checkout v0.8.0
   sudo env UV_PYTHON_INSTALL_DIR=/opt/ddra-python uv sync --locked --no-dev
   ```

4. Start: `sudo systemctl start ddra-serve`.
5. Check: `curl -s http://127.0.0.1:8000/healthz` gives 200, and `journalctl -u ddra-serve -n 50` shows no error.

**Compose:** [With the published image](#with-the-published-image-compose).

## From v0.8.0 to v0.8.1

Runs in flight go on: the workflow version is still `ddra-11`. No migration, no setting to add, and `compose.yaml` is
the same. This upgrade has not been run on a real host; CI runs it with a fake GitHub and a scripted model.

### What changes

- **`ddra-live` runs beside the service again.** Both use one DBOS application name now. Stop every `ddra-live` before you
  start v0.8.1: the first start gives a database that `ddra-live` had used first to that name, and it refuses while an older
  `ddra-live` still runs on it. If v0.8.0's service did not start on such a database, this upgrade repairs it.
- **The service goes on with the run of a dead `ddra-live`** 2 minutes after that process has gone. Before, the run waited for
  the next `ddra-live`.
- **More lines in the log.** Without `--log-file` (systemd, compose) the service now prints its INFO lines too.

**Going back to v0.8.0:** the code is enough, no restore. Let the runs that `ddra-live` left be finished, or picked up by the
service, before: v0.8.0's service does not go on with them. v0.8.0's `ddra-live` does not start on a database the service
has used. This comes from reading the code; that way back was not run.

### Mac

1. Stop every `ddra-live`, then the service: `launchctl bootout gui/$(id -u)/com.ddra.serve`.
2. Back up: `uv run ddra-mac backup`.
3. Get the release: `git fetch --tags && git checkout v0.8.1 && uv sync`.
4. Start: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ddra.serve.plist`.
5. Check: `uv run ddra-mac status` shows `ddra-11` and a fresh heartbeat, and `uv run ddra-serve --version` shows 0.8.1.

### Linux (systemd)

1. Stop every `ddra-live`, then the service: `sudo systemctl stop ddra-serve`.
2. Back up: `sudo systemctl start ddra-backup.service`, then check `journalctl -u ddra-backup -n 20`.
3. Get the release:

   ```sh
   cd /opt/ddra && sudo git fetch --tags && sudo git checkout v0.8.1
   sudo env UV_PYTHON_INSTALL_DIR=/opt/ddra-python uv sync --locked --no-dev
   ```

4. Start: `sudo systemctl start ddra-serve`.
5. Check: `curl -s http://127.0.0.1:8000/healthz` gives 200, and `journalctl -u ddra-serve -n 50` shows no error.

**Compose:** [With the published image](#with-the-published-image-compose).

## With the published image (compose)

From v0.4.0 on, each release has a signed image, so a compose host does not have to build one. These are the general
steps. Read the section of your release above before you start: it has the settings to add and what the migration may
refuse. `$c` is the command from [deploy/compose/README.md](../deploy/compose/README.md#start-check-stop). Run
everything from the checkout (`/opt/ddra`). With the local profile, write `ddra-local` in place of `ddra-remote`.

Upgrade to vX.Y.Z:

1. Write down what runs now. You need both lines to go back:

   ```sh
   sudo git describe --tags
   sudo grep '^DDRA_IMAGE=' /etc/ddra/compose.env
   ```

   If that is an image you built (`ddra:local`), give it a second name, because the next build takes this one:
   `sudo docker tag ddra:local ddra:before-upgrade`. The old image is then `ddra:before-upgrade`. Otherwise it is the
   digest in that line.
2. Find the digest of the new image and check its signature, with the two commands in
   [The published image](../deploy/compose/README.md#the-published-image) and the new version in place of 0.8.1. Stop
   here if `cosign verify` fails.
3. Get the release's compose files: `sudo git fetch --tags && sudo git checkout vX.Y.Z`. `compose.yaml` comes from the
   checkout and the service from the image, so keep both at the same release.
4. In `/etc/ddra/compose.env`, set `DDRA_IMAGE=ghcr.io/ivgenich/durable-upgrade-agent@sha256:<the digest you checked>`.
   Add the release's new settings to `/etc/ddra/ddra.env`.
5. Pull it while the old service still runs: `$c pull ddra-remote`. Stop here if it fails.
6. Stop the service, then back up, so that the backup holds everything up to the stop. Postgres keeps running here. If
   the release changed the Postgres service in `compose.yaml`, the `up` in step 7 makes that container again: a short
   time without the database, and the data stays in its volume. The release's section above says so when it does:

   ```sh
   $c stop ddra-remote
   $c run --rm --no-deps backup       # it prints the file's name: write it down
   ```

   Do not go on without a backup. The job keeps the newest 14 dumps, so copy this one elsewhere if you may need it for
   longer.
7. Migrate and start. `--no-build` stops compose from building an image when the one you named is missing:

   ```sh
   $c run --rm --no-deps admin ddra-admin migrate
   $c up -d --wait --no-build
   ```

8. Check: `curl -s http://127.0.0.1:8000/healthz` gives 200, and `$c logs --tail 50 ddra-remote` shows no error.

If `migrate` stops with an error, the migration that failed changed nothing. But each migration is committed on its own,
so one before it in the same upgrade may be applied already. Look:

```sh
$c exec -T postgres psql -U ddra -d ddra -c 'SELECT version, name FROM schema_migrations ORDER BY version'
```

If none of this upgrade's migrations (the summary table lists them) is there, the database is as it was: do step 2 of
the way back, then `$c up -d --wait --no-build`. If one is there, do the whole way back, with the restore.

The way back to the release before:

1. `$c stop ddra-remote`.
2. Check out the old tag, and set `DDRA_IMAGE` to the old image from step 1 above: its digest, or
   `ddra:before-upgrade`. Do not build it again. Take out of `ddra.env` and the repo
   settings file what the old release does not know. An older `compose.yaml` can make the containers again at
   step 4, as the upgrade did: back from v0.6.0 to v0.5.0 it makes both again, their logs are dropped, and the
   v0.6.0 limits and log rotation no longer apply.
3. If the upgrade applied a migration, restore the backup from step 6 above. The stack's backup job always dumps the
   database named `ddra`, so give the restored one that name:

   ```sh
   $c exec -T postgres createdb -U ddra ddra_restored
   $c run --rm --no-deps --entrypoint sh backup -c 'PGPASSWORD=$(cat /run/secrets/postgres-password) \
     pg_restore --exit-on-error -h postgres -U ddra -d ddra_restored /backups/<file>.dump'
   $c exec -T postgres psql -U ddra -d postgres \
     -c 'ALTER DATABASE ddra RENAME TO ddra_newer' -c 'ALTER DATABASE ddra_restored RENAME TO ddra'
   ```

   Stop if one of these fails. This is for a `database-url` that ends in `/ddra`, as the compose README sets it up. A
   rename that fails, and a `ddra_restored` or `ddra_newer` that already exists:
   [RUNBOOK.md](RUNBOOK.md#backups-and-restore-compose) (there `ddra_newer` is called `ddra_old`). Drop `ddra_newer`
   when the old release has run for a day.
4. `$c up -d --wait --no-build`, then check as in step 8 above.

Run on a Linux host on 24 December 2026, with the published amd64 images and the `local` profile: v0.7.0 to v0.8.0, back, and
forward again ([record](../results/linux/upgrade-2026-12-24.json)). Tried on a Mac with Docker
Desktop, 23 December 2026, with the published arm64 images by digest and no real GitHub: an install of v0.5.0, the
upgrade to v0.6.0, the way back, and the restore with the two renames. Not tried: the `remote`
profile, and a way back that needs the restore after a real migration (v0.6.0 has none). CI starts the
amd64 image it builds on an empty database ([RELEASES.md](RELEASES.md#the-image-in-ci)); it does not upgrade with it,
and it does not start the published image or the arm64 one.

## Rolling back

An older release refuses a database that a newer one migrated further, so the old code alone is not enough when the
upgrade applied a migration. The way back is the old code and the backup you took before the upgrade:

1. Stop the service.
2. Go back to the previous version: the previous tag, or with the published image the previous digest
   ([the steps for compose](#with-the-published-image-compose)). On a Mac: `git checkout <old tag> && uv sync`. On
   Linux, the `git checkout` and `uv sync` lines of the upgrade steps, with the old tag. Put back the units and the
   settings the old release expects.
3. Restore the backup into a new database and point the service at it: [RUNBOOK.md](RUNBOOK.md#restore-from-backup) on
   a Mac, the "Restore" part of [LINUX.md](LINUX.md#backups) on Linux.
4. Start, and check that the heartbeat shows the old release's workflow version.

If the upgrade applied no migration (the summary table says so), the old release accepts the database as it is, and
step 3 is not needed. When the workflow version changed, the old release then ends the runs still in flight, as the
upgrade did.

If a migration stopped with an error, that one changed nothing, but each migration is committed on its own. When none of
the upgrade's migrations is in the table `schema_migrations`, step 2 and a start are enough. When an earlier one of the
same upgrade is there, restore the backup.

What to undo besides that is in the section of each release: for v0.8.1, "Going back to v0.8.0" above; for v0.8.0, "Going back to v0.7.0" above; for v0.7.0, "Going back to v0.6.1" above; for v0.6.1, "Going back to v0.6.0" above; for v0.6.0, "Going back to v0.5.0" above; for v0.5.0, "Going back to v0.4.0" above; for v0.3.0, the
next section. From v0.4.0 to v0.3.0 there is nothing besides the code and the backup. CI restores a backup made by
v0.3.0 and runs v0.3.0 on it again. A rollback from v0.8.0 to v0.7.0 has run on a Linux server.

What a rollback does not undo:

- **GitHub keeps every write made after the backup**: comments, notices and any push. The restored database does
  not know about them. Look at each PR that had activity after the backup before you approve anything there.
- **Notices about ended runs stay on GitHub**, if the upgrade changed the workflow version (see the next section).

## Going back from v0.3.0 to v0.2.0

The steps above, with what is special to these two releases.

On a Mac:

1. Stop the service: `launchctl bootout gui/$(id -u)/com.ddra.serve`.
2. Get the old code: `git checkout v0.2.0 && uv sync`.
3. Restore the backup into a new database and point `DDRA_DATABASE_URL` at it, as in
   [RUNBOOK.md](RUNBOOK.md#restore-from-backup). Its last step, `ddra-mac install`, starts the service again.
4. Check: `uv run ddra-mac status` shows `ddra-10` and a fresh heartbeat.

On Linux:

1. Stop the service: `sudo systemctl stop ddra-serve`.
2. Stop the timers v0.2.0 does not have: `sudo systemctl disable --now ddra-alert.timer ddra-prune.timer`.
3. Get the old code: in `/opt/ddra`, `sudo git checkout v0.2.0` and the `uv sync` line of the steps above.
4. Copy the v0.2.0 units back: `sudo cp deploy/linux/systemd/* /etc/systemd/system/ && sudo systemctl
   daemon-reload`.
5. Restore the backup into a new database and point `DDRA_DATABASE_URL` at it: the "Restore" part of
   [LINUX.md](LINUX.md#backups). That block starts the service at its end.
6. Check: `curl -s http://127.0.0.1:8000/healthz` gives 200, and the `ddra-report` heartbeat line shows `ddra-10`.

The notices v0.3.0 posted:

- **The retirement notices stay on GitHub.** Each PR whose run v0.3.0 ended says the run ended and that
  `/ddra approve` and `/ddra reject` are no longer read. If runs were in flight when you took the backup, they are
  in flight again in the restored database under `ddra-10`, and they do read those replies. Tell the maintainers
  of those PRs, or close and reopen them.
