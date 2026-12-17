# Runbook

For the setup itself, see [OPERATIONS.md](OPERATIONS.md). `uv run` commands run in the repo folder. The sections
up to "Docker won't start" are for the Mac. [Linux and the compose stack](#linux-and-the-compose-stack) is for a
server.

First, always: `uv run ddra-mac status` and `uv run ddra-mac report`.

## The service is down

You get the alert "ddra-serve is down", or `status` shows no recent heartbeat.

1. Read the end of `~/Library/Logs/ddra/serve.launchd.log` and `serve.log` in the same folder.
2. "missing settings": a setting or Keychain secret is missing. The message names it. Fix it, then
   `launchctl kickstart -k gui/$(id -u)/com.ddra.serve`.
3. A database error, or the alert "database not reachable": is Postgres running? `brew services list`. Start it
   with `brew services start postgresql@17`. While Postgres is only down, the service waits for it ("waiting for
   Postgres" in `serve.log`) and goes on by itself when it is back. A wrong password, database name or role in
   `DDRA_DATABASE_URL` is not waited for: the service fails at once, and the alert says "database error ...
   check DDRA_DATABASE_URL". A wrong port looks the same as a stopped Postgres (connection refused): the service
   waits at start-up instead of failing, and only the "database not reachable" alert reports it. If Postgres is
   running and the alert persists, check the host and port in `DDRA_DATABASE_URL`.
4. `com.ddra.serve` is "not loaded": run `uv run ddra-mac install`.
   The log says "failed 5 times within 120 s of starting: giving up": launchd restarts the service after a
   crash at most once a minute, and after 5 quick failures in 30 minutes it stops trying, so a bad setting
   does not loop all day. "had to exit 5 times within 30 min" is the same stop for exits while running (a lost
   executor slot, or a database that stayed unreachable for 2 minutes inside a step). Such an exit ends the whole
   process: every workflow in flight stops at once and is replayed after the restart. Fix the cause above, then
   run `uv run ddra-mac install`.
   A run whose proposal post lost its database connection ends `FAILED database_unavailable` and posts no
   hand-over comment; once Postgres is back, start a new run with `uv run ddra-live owner/repo <pr>`.
   If GitHub had already accepted that proposal comment, it stays on the PR as "proposed repair (not pushed yet)" with
   no outcome note, and nothing acts on an approval of it: ignore or delete it.
5. Still down: run it by hand to see the error, `uv run ddra-serve`. Stop it with Ctrl-C, then start the agent.

Runs resume on their own once it is back. Nothing a run waits for is lost while it is down: the first poll
catches up. A bump PR opened over 72 hours before (`DDRA_POLL_START_MAX_AGE_H`) that has never had a run is not
started; use `ddra-live`. A PR that has had a run gets a new one when Dependabot pushes a new head to it.

## GitHub or Anthropic is out

Do nothing at first. A run waits out an outage with durable sleeps for about half an hour. After that it ends
`FAILED github_unavailable` or `FAILED model_unavailable`. A rate limit makes the poller skip that repo until
GitHub's Retry-After time.

After the outage, a failed run's PR does not get a new run by itself. Start one with
`uv run ddra-live owner/repo <pr>`, or wait for a new head from Dependabot.

## A key leaked

Do both keys if you are not sure which one leaked.

**The GitHub App private key.**

1. GitHub, Settings, Developer settings, GitHub Apps, your App, "Generate a private key". A `.pem` downloads.
2. `uv run ddra-mac secrets set github-private-key < ~/Downloads/<app>.<date>.private-key.pem`
3. Delete the downloaded file.
4. On the same App page, delete the old key.
5. `launchctl kickstart -k gui/$(id -u)/com.ddra.serve`.
6. Look at the App's recent activity and the repos' recent commits and comments for anything you did not expect.

**The Anthropic API key.**

1. Anthropic console: create a new key, then disable the old one.
2. `uv run ddra-mac secrets set anthropic-api-key` (paste, Enter; it is not shown).
3. Restart the service as above.
4. Check the console's usage page for spend you do not recognise.

## A bad patch was pushed after approval

The service pushed one commit on the bot's branch after you approved its hash. It never merges.

1. Do not merge the PR.
2. Revert our commit on the PR branch: `git revert <our commit>` and push, or ask Dependabot to recreate the PR
   (comment `@dependabot recreate`). Our commit is named in the outcome section of the proposal comment.
3. If CI with repo secrets ran on that commit, read its logs and treat those secrets as exposed. Rotate them.
4. To stop the run: comment `/ddra reject`, or close the PR. Close and reopen starts no new run in poll mode.
5. Write down what the gates missed. Every incident gets a test and a fix.

## Runaway spend

You get the alert "Spend ... of the daily cap".

1. `uv run ddra-mac report` shows the spend and the runs in flight.
2. New model calls already stop at `DDRA_BUDGET_USD_PER_DAY`. To stop all work now:
   `uv run ddra-mac uninstall`. Runs resume when you install again.
3. Lower `DDRA_BUDGET_USD_PER_RUN` or `DDRA_BUDGET_USD_PER_DAY` in `~/.config/ddra/ddra.env`, then
   `uv run ddra-mac install`.
4. Check the Anthropic console's monthly limit is set.

## Restore from backup

1. Stop the service: `uv run ddra-mac uninstall`.
2. Pick a dump: `ls ~/Library/Application\ Support/ddra/backups/`.
3. Restore it into a new database. The command creates it and refuses one that has tables:

   ```sh
   uv run ddra-mac restore ~/Library/Application\ Support/ddra/backups/ddra-<time>.dump \
     --to postgresql://$USER@127.0.0.1:5432/ddra_restored
   ```

4. Set `DDRA_DATABASE_URL` to the new database in `~/.config/ddra/ddra.env`.
5. `uv run ddra-mac install`, then `uv run ddra-mac status`.
6. Keep the old database until the service has run a day. Then drop it if you like.

Work done after the dump is not in it. The ledger may then miss a commit we pushed. A run that tries to push
again checks GitHub first and finds its own commit by its op key, so it does not push twice. Read the open PRs
anyway.

## Docker won't start

A run needing a check opens Docker Desktop and waits 120 s. Then it waits about half an hour more, then ends
`FAILED docker_unavailable`.

1. Open Docker Desktop yourself and look at its error.
2. `docker info` in a terminal must work.
3. Disk full: Docker Desktop, Troubleshoot, "Clean / Purge data". Our images download again.
4. Still broken: restart the Mac, or "Reset to factory defaults" in Docker Desktop. The database is not in
   Docker, so nothing is lost.
5. Then restart the failed PRs with `uv run ddra-live owner/repo <pr>`.

## Linux and the compose stack

On a server, `$c` below is `sudo docker compose --env-file /etc/ddra/compose.env -f /opt/ddra/deploy/compose/compose.yaml`
and the service is `ddra-remote` (or `ddra-local`). For the host install from [LINUX.md](LINUX.md), use
`systemctl stop|start ddra-serve` instead of `$c stop|start`. Start with `curl -s http://127.0.0.1:8000/healthz`
and `$c ps`.

### Pause all pushes

Under `approve_first` (the only policy in use) nothing is pushed until a person approves a patch hash, so not
approving is already a pause. To stop everything at once:

1. Stop the service: `$c stop ddra-remote`. Runs in flight stop and resume when it starts again; nothing is lost.
2. If the service host may be compromised, also suspend the App's installation on GitHub (the account or
   organisation's Settings, "GitHub Apps", the App, "Suspend"). That stops every GitHub write made with the App,
   wherever the key is. Unsuspend there when it is safe.

### Rotate the GitHub App key

1. On the App's GitHub settings page, "Generate a private key".
2. `sudo install -o 10100 -m 0400 <file>.pem /etc/ddra/credentials/github-app.pem` (host install:
   `sudo install -m 0600 ...`), then delete the downloaded file.
3. `$c up -d --wait --force-recreate ddra-remote` (a bind-mounted file replaced on disk is a new file; a plain
   restart would keep the old one), or `systemctl restart ddra-serve`. Check `/healthz`.
4. Delete the old key on the App's page.

### Rotate the Anthropic API key or the webhook secret

1. Create the new value: a new key in the Anthropic console; for the webhook secret, a new random value
   (`openssl rand -hex 32`) set on the App's settings page.
2. `sudo -e /etc/ddra/secrets.env`, then `$c up -d --wait --force-recreate ddra-remote` (compose reads env files
   when it creates the container, so a plain restart keeps the old value).
3. Disable the old API key. Webhook deliveries signed with the old secret during the switch get 401; the catch-up
   poll picks them up.

### Rotate the sandbox TLS certificates

`ddra-alert` warns 21 days before `cert.pem` or `ca.pem` expires (`DDRA_ALERT_CERT_PATH=/run/docker-tls`).
`make-certs.sh` makes certificates valid for 90 days. Docker has no revocation list for these certificates: the
only way to make an old client certificate useless is a new CA.

1. On a trusted machine: `deploy/remote-sandbox/make-certs.sh ./docker-tls-new DNS:<sandbox host> IP:<address>`
   (a new CA every time).
2. Sandbox host: put the new `ca.pem`, `server-cert.pem`, `server-key.pem` in `/etc/docker/tls/` and
   `sudo systemctl restart docker`. From now on the old client certificate is refused. Runs that need the sandbox
   wait (durable sleeps, about half an hour).
3. Service host: put the new `ca.pem`, `cert.pem`, `key.pem` in `/etc/ddra/docker-tls/` (`key.pem` uid 10100,
   0400). The folder is mounted, not the files, so the service sees them; the docker CLI reads them on each call.
   Check `/healthz` (`sandbox_runtime`).
4. Delete the old files and keep the new CA key offline.

### The sandbox host may be compromised

Signs: `deploy/remote-sandbox/audit-containers.sh` finds a privileged, bind-mounted or non-gVisor container;
containers or images you do not expect; test results that make no sense. What it can do: forge test results and
`node_modules`, and use its own network. What it cannot do: read the App key, the API key or the database
([REMOTE-SANDBOX.md](REMOTE-SANDBOX.md#what-this-does-not-buy)).

1. Pause all pushes (above). Do not approve any proposal made since the suspected time.
2. Cut it off: on the sandbox host's firewall (or security group), remove the rule that lets the service host in.
3. Make a new CA and certificates (above) before any new sandbox host is used: the old CA is no longer trusted.
4. Do not repair the host: build a new one from the image (Docker, gVisor, `daemon.json`, the new server files).
   Keep the old disk for analysis if you need it.
5. Read the proposals and pushes since the suspected time: every push named its commit in the proposal comment.
   Revert any you doubt ("A bad patch was pushed after approval").
6. Point `DDRA_SANDBOX_DOCKER_HOST` at the new host, `$c up -d --wait`, unsuspend the App.

### Backups and restore (compose)

The nightly `ddra-compose-backup.timer` writes `pg_dump -Fc` files to the `ddra-backups` volume (newest 14), with
`pg_dump` from the same Postgres 19 image as the server. `ddra-alert` sends "no backup" or "newest backup is N h
old" when the newest file is over 30 hours old. To restore into a new database:

```sh
$c stop ddra-remote
$c exec -T postgres createdb -U ddra ddra_restored
$c run --rm --no-deps --entrypoint sh backup -c \
  'PGPASSWORD="$POSTGRES_PASSWORD" pg_restore -h postgres -U ddra -d ddra_restored /backups/<file>.dump'
sudo -e /etc/ddra/db.env           # database name at the end of DDRA_DATABASE_URL: ddra_restored
$c up -d --wait ddra-remote
```

A dump moves to another Postgres major with the `pg_restore` of the target's version: a newer `pg_restore` reads
an older dump, not the other way. The Mac setup in [OPERATIONS.md](OPERATIONS.md) uses Homebrew's
`postgresql@17`; this stack uses 19. So a Mac dump restores here; a dump from here needs Postgres 19 tools on the
Mac (`--pg-docker` with a `postgres:19` container).
