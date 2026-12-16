# Runbook

One page. For the setup itself, see [OPERATIONS.md](OPERATIONS.md). `uv run` commands run in the repo folder.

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
