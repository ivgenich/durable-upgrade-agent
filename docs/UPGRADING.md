# Upgrading

How to move a running install from one release to the next. Each section lists what changes, what you must set
before the restart, and the steps for a Mac (launchd) and a Linux server (systemd). The release plan and its rules
are in [RELEASES.md](RELEASES.md); the list of changes is in [CHANGELOG.md](../CHANGELOG.md).

Two things hold for every upgrade:

- **Take a backup before.** Restoring it is the only way back. A release with numbered migrations refuses a
  database that a newer release migrated ([OPERATIONS.md](OPERATIONS.md#upgrade)).
- **A new workflow version ends runs in flight.** When `APPLICATION_VERSION` in
  `src/ddra/workflows/dbos_setup.py` changes, the new process ends every run still in flight under the old version
  as `FAILED workflow_version_retired`, including runs waiting for your approval. Approve or reject what is
  waiting before you upgrade, or accept the loss and nudge those PRs after.

Releases go one step at a time: v0.1.0 to v0.2.0, then v0.2.0 to v0.3.0. A jump from v0.1.0 straight to v0.3.0
applies both migrations at one start; that path is not tested as one step.

## Summary

| From → to | Workflow version | Schema migrations | Settings you must add | Deploy changes |
|---|---|---|---|---|
| v0.1.0 → v0.2.0 | `ddra-9` → `ddra-10` | `0001_baseline` (adopts the old schema) | none | none |
| v0.2.0 → v0.3.0 | `ddra-10` → `ddra-11` | `0002_isolation` | `DDRA_BUDGET_USD_PER_DAY`, and `DDRA_REPOS` or `DDRA_REPO_SETTINGS` | new Linux units and `/etc/ddra/alert.env`; compose stack and remote sandbox are new and optional |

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

1. See what is in flight: `uv run ddra-mac report`. Approve or reject what waits.
2. Back up: `uv run ddra-mac backup`.
3. Get the release: `git fetch --tags && git checkout v0.2.0 && uv sync`.
4. Restart: `launchctl kickstart -k gui/$(id -u)/com.ddra.serve`.
5. Check: `uv run ddra-mac status`. The heartbeat should be under a minute old and show `ddra-10`.
   `curl -s http://127.0.0.1:8000/healthz` gives 200.

The launchd templates did not change in this release, so `ddra-mac install` is not needed.

### Linux

1. See what is in flight: `sudo systemctl start ddra-report.service && journalctl -u ddra-report -n 50`.
2. Back up: `sudo systemctl start ddra-backup.service`, then check `journalctl -u ddra-backup -n 20`.
3. Get the release and restart:

   ```sh
   cd /opt/ddra && sudo git fetch --tags && sudo git checkout v0.2.0
   sudo env UV_PYTHON_INSTALL_DIR=/opt/ddra-python uv sync --locked --no-dev
   sudo systemctl restart ddra-serve
   ```

4. Check: `curl -s http://127.0.0.1:8000/healthz` gives 200, and `journalctl -u ddra-serve -n 50` shows no
   adoption error.

The systemd units did not change in this release.

## From v0.2.0 to v0.3.0

### What changes

- **Workflow version `ddra-10` → `ddra-11`** (#42: isolation between repositories). Every run in flight ends at the
  restart, with the drainer's notice on each PR (#44). The bump is covered by
  `test_new_version_retires_the_run_and_frees_the_pr[ddra-10-ddra-11]`.
- **Migration `0002_isolation`** (#42) adds the installing account's id to each run. It runs by itself at the
  restart. A database user that has only `SELECT`, `INSERT`, `UPDATE` and `DELETE` cannot apply it: start once as
  the owner, or run `ddra-admin migrate` as the owner.
- **`ddra-serve` refuses to start without these** (#42), in poll and webhook mode:
  - `DDRA_BUDGET_USD_PER_DAY`: a daily cap over all runs. There is no default amount.
  - A repo list: `DDRA_REPOS` (comma list of `owner/name`), or `DDRA_REPO_SETTINGS` (a TOML file,
    [SETTINGS.md](SETTINGS.md)). Set one, not both: with both set it refuses too. A repo not listed is ignored.
- **Webhook mode serves only listed repos.** Before, it served every repo the App could see.
- **Approvals:** an edited or hidden `/ddra approve` no longer counts; post a new one. If you list approvers in the
  settings file, each is `{ login = "...", id = ... }`, with the numeric user id
  (`gh api users/<login> --jq .id`).
- **Per-account budgets** are `[accounts.<id>]`, keyed by the id of the user or organization that installed the
  App, not the installation id. A reinstall keeps the same cap.
- **The settings file's owner** must be root, or the user named in `DDRA_REPO_SETTINGS_OWNER`, with no group or
  other write on the file and its folders. The service's own user is refused, unless
  `DDRA_REPO_SETTINGS_SELF_OWNED=true`, the override for one Mac ([SETTINGS.md](SETTINGS.md)).
- **`DDRA_ENV_FILES=none`** stops the service from reading `.env` and `~/.config/ddra/ddra.env`. The Linux units and
  compose set it. Unset, both files are read as before. On Linux, a ddra tool you run by hand as the `ddra` user
  needs it too ([LINUX.md](LINUX.md#database-upkeep-ddra-admin)).
- **New on Linux** (#43): `ddra-alert.timer` (alerts every 5 minutes) and `ddra-prune.timer` (off until you enable
  it). `ddra-alert.service` reads `/etc/ddra/alert.env`, which must exist.
- **New and optional** (#43): the compose stack ([deploy/compose/README.md](../deploy/compose/README.md)) and the
  sandbox on a second Docker host over mutual TLS ([REMOTE-SANDBOX.md](REMOTE-SANDBOX.md)). They are new installs.
  Moving a running Mac or systemd install onto compose is not described or tested; restore a backup into the
  compose Postgres if you try it ([RUNBOOK.md](RUNBOOK.md#restore-from-backup)).

The full checklist for `ddra-11` is in [OPERATIONS.md](OPERATIONS.md#upgrade).

### Mac

1. See what is in flight: `uv run ddra-mac report`. Approve or reject what waits, or accept that those runs end.
2. Back up: `uv run ddra-mac backup`.
3. Add to `~/.config/ddra/ddra.env`:

   ```sh
   DDRA_BUDGET_USD_PER_DAY=2        # your number; this one is only an example
   DDRA_REPOS=owner/repo1,owner/repo2
   ```

   Or, for per-repo settings, write the TOML file from [SETTINGS.md](SETTINGS.md) and set
   `DDRA_REPO_SETTINGS=/path/to/repos.toml` (with `DDRA_REPO_SETTINGS_SELF_OWNED=true` if you own it).
4. Get the release: `git fetch --tags && git checkout v0.3.0 && uv sync`.
5. Restart: `launchctl kickstart -k gui/$(id -u)/com.ddra.serve`. If it does not come up, the log names the missing
   setting.
6. Check: `uv run ddra-mac status` shows `ddra-11` and a fresh heartbeat. Each PR whose run was ended has the
   notice.

The launchd templates did not change in this release, so `ddra-mac install` is not needed.

### Linux (systemd)

1. See what is in flight: `sudo systemctl start ddra-report.service && journalctl -u ddra-report -n 50`.
2. Back up: `sudo systemctl start ddra-backup.service`.
3. Add `DDRA_BUDGET_USD_PER_DAY` and `DDRA_REPOS` (or `DDRA_REPO_SETTINGS` with a root-owned file) to
   `/etc/ddra/ddra.env`.
4. Create the alert settings, then fill in your webhook or heartbeat URL ([LINUX.md](LINUX.md#alerts)):

   ```sh
   sudo install -m 0600 /opt/ddra/deploy/compose/env/alert.env.example /etc/ddra/alert.env
   ```

5. Get the release, install the new units and restart:

   ```sh
   cd /opt/ddra && sudo git fetch --tags && sudo git checkout v0.3.0
   sudo env UV_PYTHON_INSTALL_DIR=/opt/ddra-python uv sync --locked --no-dev
   sudo cp deploy/linux/systemd/* /etc/systemd/system/ && sudo systemctl daemon-reload
   sudo systemd-analyze verify /etc/systemd/system/ddra-*.service /etc/systemd/system/ddra-*.timer
   sudo systemctl restart ddra-serve
   sudo systemctl enable --now ddra-alert.timer
   ```

6. Check: `curl -s http://127.0.0.1:8000/healthz` gives 200, and `journalctl -u ddra-serve -n 50` shows
   `ddra-11` and no settings error.
7. Optional: after one dry run of `ddra-admin prune` ([LINUX.md](LINUX.md#database-upkeep-ddra-admin)),
   `sudo systemctl enable --now ddra-prune.timer`.

Not shown on a real Linux host yet: the timers of this setup, and this upgrade itself. The two-host EC2 run used
the compose stack, not these units ([LINUX.md](LINUX.md)).

### If v0.3.0 also holds the in-flight branches

Two branches may join v0.3.0 before it is tagged ([RELEASES.md](RELEASES.md#v030)). This part applies only if
they merge; the release notes will say which did.

- **Admission limits.** Migration `0003_admission` (adds `repair_runs.waiting`). No workflow version change: runs
  in flight resume. New optional settings `DDRA_MAX_ACTIVE_RUNS` (default 5 per check slot) and
  `DDRA_MAX_CONCURRENT_INSTALLS` (default 4). New runs from the inbox may wait before they start.
- **Off-host backup copies.** Off unless you set `DDRA_BACKUP_COPY_TO`. Needs a key file
  (`DDRA_BACKUP_COPY_KEY_FILE`, 64 hex characters, mode 0600); keep a second copy of the key off the host. A new
  command, `ddra-offhost`, comes with `uv sync`. On Linux, settings go in the optional `/etc/ddra/backup-copy.env`,
  and the new `ddra-backup.service` must be copied in (step 5 does it). The compose job needs Docker Compose 2.24 or
  later.
