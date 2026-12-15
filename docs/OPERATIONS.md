# Running it on one Mac

This is the production setup for one person: the service runs on your own Mac, for your own repos, at no hosting
cost. It needs no public URL. For what to do when something breaks, see [RUNBOOK.md](RUNBOOK.md).

## What runs

| Piece | How it runs | Always on? |
|---|---|---|
| `ddra-serve` | launchd agent `com.ddra.serve`. Restarts after a crash, at most once a minute; stops after 5 failed starts, or 5 hard exits while running, within 30 minutes. | Yes |
| Postgres 17 | Homebrew, `brew services`. On macOS itself, not in Docker. | Yes (about 50 MB idle) |
| Docker Desktop | Started by the service when a run needs a check (`open -a Docker`). | No. You may quit it. |
| Nightly backup | launchd agent `com.ddra.backup`, 03:15. | Runs and exits |
| Daily summary | launchd agent `com.ddra.notify`, 09:00. A macOS notification. | Runs and exits |
| Alerts | launchd agent `com.ddra.alert`, every 5 minutes. | Runs and exits |

The service polls GitHub (`DDRA_INGEST=poll`). It does not receive webhooks, so nothing on the internet reaches
your Mac.

## Install

Do these once. Nothing here is done for you.

1. **Postgres.**

   ```sh
   brew install postgresql@17
   brew services start postgresql@17
   createdb ddra
   ```

   The database URL is `postgresql://$USER@127.0.0.1:5432/ddra`. Homebrew's Postgres trusts local connections,
   so no password is needed. Any program running as you can then write to the database. The service already
   trusts that database fully (DBOS stores workflow state with pickle), so keep Postgres listening on 127.0.0.1
   only, which is Homebrew's default.

   Why not the compose Postgres: repo code runs in Docker Desktop's Linux VM. Postgres in the same VM would share
   its kernel, disk and memory with the code we are testing. On macOS it does not. Keep `compose.yaml` for
   development and the test suite.

2. **The code.** Clone the repo and run `uv sync` in it. The launchd agents run the scripts from this checkout's
   `.venv`, so keep the folder where it is.

3. **The GitHub App.** Run `uv run ddra-setup-app owner/repo` with no `--webhook-url`. Poll mode needs no webhook.
   Install the App on each repo you want watched.

4. **Settings.** Put these in `~/.config/ddra/ddra.env` (the setup command already wrote the App lines):

   ```sh
   DDRA_DATABASE_URL=postgresql://<you>@127.0.0.1:5432/ddra
   DDRA_INGEST=poll
   DDRA_REPOS=you/repo-one,you/repo-two
   DDRA_POLL_S=180
   DDRA_BUDGET_USD_PER_DAY=2
   DDRA_SECRETS=keychain
   ```

   Also set a monthly limit in the Anthropic console. The daily cap in the service is a second guard.

5. **Secrets in the Keychain.** Each command reads the value from stdin and never prints it.

   ```sh
   uv run ddra-mac secrets set github-private-key < ~/.config/ddra/app.pem
   uv run ddra-mac secrets set anthropic-api-key      # paste, then Enter (not shown)
   uv run ddra-mac secrets list                       # names only
   ```

   The App key must come from the file, as above: typed at a terminal it is refused, because a terminal prompt
   reads only one line. Each value is sent to `security -i` on stdin as one `b64:` line, never on the command
   line. That tool cuts lines longer than 4095 bytes, so a value whose line would pass 4000 bytes is refused
   and nothing is written. A GitHub App key (2048-bit RSA, about 1.7 KB) fits; a 4096-bit key does not. After
   each write the value is read back and compared, so a cut value fails loudly instead of being stored.

   Once the service runs from the Keychain (step 7: `ddra-mac status` shows a fresh heartbeat), delete the key
   file (`rm ~/.config/ddra/app.pem`) and remove `DDRA_GITHUB_PRIVATE_KEY_PATH` and any `ANTHROPIC_API_KEY`
   line from your env files. The Keychain value wins over the environment.
   `webhook-secret` is only needed in webhook mode.

6. **Docker Desktop.** Install it. Turn on Resource Saver. Lower the VM memory to about 6 GB: a check needs
   3 GB plus its work area (2 GB by default).

7. **Start it.**

   ```sh
   uv run ddra-mac install --dry-run   # look at the four plists first
   uv run ddra-mac install
   uv run ddra-mac status
   ```

   macOS may ask once whether "ddra-serve" and "ddra-mac" may run in the background. Allow it. It may also ask
   whether Script Editor may send notifications. Allow that too, or the summary and alerts stay silent.

## Start, stop, restart

- Stop everything: `uv run ddra-mac uninstall`. It unloads the agents and removes their plists.
- Start again: `uv run ddra-mac install`.
- Restart only the service: `launchctl kickstart -k gui/$(id -u)/com.ddra.serve`.
- State: `uv run ddra-mac status` shows each agent and the service heartbeat.

A run survives a restart. The service resumes it where it stopped.

At start the service waits for Postgres while it is only down, logging "waiting for Postgres"; a configuration
error (wrong password, missing database or role) fails at once and counts toward the crash guard. A wrong port in
`DDRA_DATABASE_URL` looks the same as a stopped Postgres (connection refused), so the service waits instead of
failing; only the "database not reachable" alert reports it. Exits while running are counted too. A hard exit (a
lost executor slot, or a database gone for 120 s inside a step) ends the whole process: every workflow in flight
stops at once and is replayed after the restart. 5 hard exits within 30 minutes stop the service until you run
`uv run ddra-mac install`; the log says "had to exit 5 times within 30 min".

## Catch-up after sleep

At start the service polls once at once. It lists, page by page, the open PRs and, for each PR with a run in
flight, its comments (since the run began), its reviews and the CI results on our commits. The inbox drops what it
has already seen. So nothing that happened to a run's PR while the Mac slept or was off is lost; it is only
handled later. New bump PRs opened meanwhile are started too, within the age limit below.

In webhook mode, set `DDRA_REPOS` too. The service then runs the same poller over those repos at start and every
`DDRA_WEBHOOK_CATCH_UP_S` seconds (default 900; 0 turns it off, any other value must be at least 60), so a lost
`opened` or `synchronize` delivery still starts its run. A head delivered both ways starts one run. Without
`DDRA_REPOS` there is no catch-up, and the start-up log says so. Tested on the fake GitHub only; unproven against a
real lost webhook.

## Poll mode, in detail

- Every `DDRA_POLL_S` seconds (default 180) it lists, per repo: the open PRs; for each PR with a run in flight,
  its comments, its reviews and the check suites on our commit.
- Each item becomes a synthetic delivery in `webhook_inbox`, with a fixed id such as
  `poll:opened:<pr id>:<head sha>` or `poll:issue_comment:<id>:<updated_at>`. The same item polled again has the
  same id, so it is stored once. The router and the dedup are the webhook ones, unchanged.
- Lists are read page by page (100 a page, GitHub's `Link` header), at most 10 pages a list; past that it logs a
  warning and uses the first 1,000 items.
- Comments are asked for from the newest one already seen (`since`), so a long thread never hides a new
  `/ddra approve`.
- Lists use ETags. An unchanged page costs no rate limit.
- If one PR's lists fail (a 404, a 5xx), that PR is skipped for this pass with a log line; the repo's other PRs
  are still read.
- On a 403 or 429 rate limit it skips that repo until the Retry-After time has passed.
- An approval reaches the run within one poll interval.

Old PRs are not started. A bump PR gets a run from polling only if it was opened after both of these:

- `DDRA_POLL_START_MAX_AGE_H` hours ago (default 72);
- the first time the service ran against this database (`service_heartbeat.first_started_at`, never moved).

So turning poll mode on does not start a paid run on every old bump PR in the repo. A PR that has had a run,
active or ended, is still followed: a new head on it (Dependabot rebased it) starts a run, as in webhook mode; the
same head never starts a second one. Start an old PR by hand with
`uv run ddra-live owner/repo <pr>`.

Limits of poll mode:

- Reopening a PR on the same head does not start a new run. Webhook mode treats `reopened` as a new start; a
  poller cannot see a reopen. Use `uv run ddra-live owner/repo <pr>` for that, or wait for a new head.
- More than 1,000 new comments (or reviews) on one PR between two polls would be read in part (10 pages). A run
  still reads GitHub itself before it acts.
- One item that cannot be stored (for example a comment with a NUL character, which is removed before storing) is
  logged and skipped; the pass goes on to the other items and repos. A broken database connection still fails the
  pass, and the next pass tries again.

## Docker on demand

Before an install or a check, the service runs `docker info`. If Docker is not running, it runs
`open -a Docker` and waits up to `DDRA_DOCKER_START_S` (default 120 s). If Docker still does not answer, the run
waits with durable sleeps and tries again, for about half an hour. Then it ends `FAILED docker_unavailable`.
A passing `docker info` is trusted for 30 s. If Docker quits inside that window, the failed `docker` command is
checked with a new `docker info`, and a stopped daemon is waited out the same way. The re-install a round makes
when its dependency snapshot was wiped (a reboot clears `/tmp`) waits for Docker too.

## Sandbox isolation, and gVisor

What separates repo code from your Mac:

- Repo code runs only in Docker containers, inside Docker Desktop's Linux VM. The VM has its own kernel. Your
  files, your Keychain, the App key and the API key are on macOS, not in the VM.
- The containers are hardened: no network for checks, an allowlisting proxy for installs, non-root, all
  capabilities dropped, a read-only root, memory, process and file-size limits.
- Postgres runs on macOS, so it is outside that VM.

gVisor (`runsc`) would add a user-space kernel between repo code and the VM's kernel. The service supports it:
`DDRA_SANDBOX_RUNTIME=runsc` adds `--runtime=runsc` to the install and check containers. Whether you can use it:

- gVisor builds for arm64, and Linux 4.14.77 or newer is enough. This Mac's Docker Desktop VM runs Linux
  7.0.14 (linuxkit) on aarch64, with only `runc` registered (`docker info`, 2026-12-14, Docker Desktop 4.100).
- Docker Desktop does not install or support other runtimes. To add one, you must put the `runsc` binary
  where the VM's Docker daemon can read it (its root filesystem is read-only, so people use a Docker volume
  under `/var/lib/docker/volumes/...`), then add a `runtimes` entry to the daemon config (Settings, Docker
  Engine) and fully restart Docker Desktop. A Docker Desktop update or reset can undo it. Docker says nothing
  to suggest that custom runtimes are supported in Docker Desktop.
- Not tested here. A test that runs `runsc` inside a throwaway container on this VM was not allowed in this
  session, and Docker Desktop's settings were not changed. So it is unknown whether gVisor's `systrap` platform
  works on this kernel, and whether our tmpfs, memory and network settings behave the same under it.

Verdict: not practical as a production default on Docker Desktop for Mac. It is unsupported, it is undone by
updates, and it is unproven on this VM. The Mac setup relies on the VM boundary and the hardened containers, with
Postgres moved out of the VM. If you want to try gVisor, do it by hand, run the e2e test
(`tests/e2e/test_pr_flow.py`) with `DDRA_SANDBOX_RUNTIME=runsc`, and keep `runc` if anything differs.

Sources: [gVisor install](https://gvisor.dev/docs/user_guide/install),
[Docker: alternative runtimes](https://docs.docker.com/engine/daemon/alternative-runtimes/),
[Using gVisor in Docker Desktop](https://dev.to/rimelek/using-gvisors-container-runtime-in-docker-desktop-374m).

## Upgrade

1. Look at what is in flight: `uv run ddra-mac report`.
2. Read the diff of `APPLICATION_VERSION` in `src/ddra/workflows/dbos_setup.py`.
   - Same version: upgrade at any time. Runs resume after the restart.
   - New version: every run still in flight ends `FAILED workflow_version_retired`, including runs waiting for
     your approval. So drain first: approve or reject what is waiting, and wait until `runs in flight` is
     `none`. Or accept the loss and nudge those PRs afterwards.
3. `git pull && uv sync`.
4. `launchctl kickstart -k gui/$(id -u)/com.ddra.serve`.
5. `uv run ddra-mac status`. The heartbeat should be under a minute old and show the new version.

If the templates changed, run `uv run ddra-mac install` again instead of step 4.

## Backups

- `com.ddra.backup` runs `ddra-mac backup` every night at 03:15. If the Mac sleeps then, launchd runs it when
  it wakes.
- Each backup is `pg_dump -Fc` of the whole database: runs, the ledger of GitHub writes, spend and the DBOS
  workflow state. Files go to `~/Library/Application Support/ddra/backups/ddra-<UTC time>.dump`, mode 0600.
  The newest 14 are kept.
- The password, if any, is passed in `PGPASSWORD`, never on the command line.
- For an extra copy, copy that folder to iCloud Drive or a disk. That is up to you.
- Restore: see [RUNBOOK.md](RUNBOOK.md#restore-from-backup).

Restore drill, 2026-12-14 (`results/ops/restore-drill-2026-12-14.json`): a copy of a database from the live
runs (5 runs, 1,651 workflow steps) was backed up with `ddra-mac drill`, restored into a new database
`ddra_restore_drill`, and every table counted. 22 tables, 1,748 rows, all equal. The schema then applied
cleanly to the restored database, and `ddra-mac report` read it. The tools ran inside the compose Postgres 19
container, because this Mac has no Homebrew Postgres yet. Not yet done: a drill with Homebrew's `pg_dump` 17,
and a service run on a restored database.

## Monitoring

- `uv run ddra-mac report`: the last 24 hours. Service alive or down (from its heartbeat), runs by end state,
  runs in flight, spend against the daily cap, errors, and stuck runs.
- `com.ddra.notify` sends the same as one line, every day at 09:00.
- `com.ddra.alert` checks every 5 minutes and notifies at once on:
  - a stuck run: not finished, and no step recorded for 2 hours;
  - spend over 80% of `DDRA_BUDGET_USD_PER_DAY` in the last 24 hours (no cap set: no alert);
  - the service down: no heartbeat for over 30 minutes;
  - the database not reachable, or refusing our settings (a wrong password, database or role): checked without
    the database, so it is sent while Postgres is down (`db:unreachable` "database not reachable ... Start
    Postgres", or `db:error` "database error ... check DDRA_DATABASE_URL"). `ddra-mac notify` sends the same line,
    and `ddra-mac report` prints it and exits 1.

  The same alert is repeated at most every 6 hours.
- The service writes its heartbeat every minute to the `service_heartbeat` table.
- Logs: `~/Library/Logs/ddra/serve.log` (rotates at 10 MB, 5 kept). Start-up errors go to
  `serve.launchd.log` in the same folder (rotated at 5 MB when the service starts, one old copy kept). The
  backup, notify and alert jobs each log one small file there.
