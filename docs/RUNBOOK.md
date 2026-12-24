# Runbook

For the setup itself, see [OPERATIONS.md](OPERATIONS.md). `uv run` commands run in the repo folder. The sections
up to "Docker won't start" are for the Mac. [Linux and the compose stack](#linux-and-the-compose-stack) is for a
server.

First, always: `uv run ddra-mac status` and `uv run ddra-mac report`.

A repo gets no run, and the service is up: `uv run ddra-admin doctor owner/repo` says why
([OPERATIONS.md](OPERATIONS.md#why-does-a-repo-get-no-run)).

The service does not start and its log says `the model ... has no price`: set `DDRA_MODEL` to one of the models the line
names and start it again. Runs in flight wait in the database
([OPERATIONS.md](OPERATIONS.md#the-model-its-price-and-the-fallback)).

## Start a run by hand with `ddra-live`

`uv run ddra-live owner/repo <pr>` starts or resumes the run of one PR in its own process. To restart every PR an
outage ended, use `ddra-admin runs retry` ([below](#restart-the-runs-an-outage-ended-ddra-admin-runs-retry)).
`ddra-live` reads the same repo settings as the service: the file in `DDRA_REPO_SETTINGS`, or else `DDRA_REPOS`. It
must see the service's own settings, so run it as the service runs.

- The repo must be listed. If it is not, `ddra-live` stops with "not listed" before it calls GitHub or the model.
  This also stops it from resuming a run that an older `ddra-live` started on a repo that is not listed. The way
  out is to list the repo. Listing it in `ddra.env` (or the settings file) makes `ddra-serve` take it too; a list
  given on the command line for one `ddra-live` command does not.
- With neither setting, `ddra-live` does not start. Set one, as for `ddra-serve`.
- If the service uses `DDRA_REPO_SETTINGS`, never set `DDRA_REPOS` for `ddra-live`: it would drop the file's
  approvers and caps. `ddra-live` refuses when both are set.
- A listed repo keeps its settings: its approvers (only they can approve), its push policy, and its daily cap. The
  account's daily cap and `DDRA_BUDGET_USD_PER_DAY` apply too.
- A bad settings file stops `ddra-live` with the same error the service gives at start.
- At start `ddra-live` also recovers the pending work of dead processes (DBOS recovery). Those runs may be of other
  repos, and the check on the repo you named does not cover them. As in the service, they keep spending under the
  caps, and a run of a repo that is not listed cannot be approved.

**On the Mac**, the service and `ddra-live` both read `~/.config/ddra/ddra.env`, so `uv run ddra-live owner/repo
<pr>` in the repo folder sees the same list.

**On Linux**, the service reads `/etc/ddra/*.env` through systemd (`EnvironmentFile=`, with `DDRA_ENV_FILES=none`).
`ddra-live` run in a shell reads only its own environment, `./.env` and `~/.config/ddra/ddra.env`, so it would not
see them. Run it with the unit's settings, user and key instead (as in [LINUX.md](LINUX.md#database-upkeep-ddra-admin)
for `ddra-admin`):

```sh
sudo systemd-run --quiet --pipe --wait --collect \
  -p User=ddra -p Group=ddra -p SupplementaryGroups=docker \
  -p UMask=0077 -p WorkingDirectory=/var/lib/ddra -p Environment=HOME=/var/lib/ddra -p Environment=DDRA_ENV_FILES=none \
  -p EnvironmentFile=/etc/ddra/ddra.env -p EnvironmentFile=/etc/ddra/db.env -p EnvironmentFile=/etc/ddra/secrets.env \
  -p LoadCredential=github-app.pem:/etc/ddra/credentials/github-app.pem \
  /bin/sh -c 'DDRA_GITHUB_PRIVATE_KEY_PATH="$CREDENTIALS_DIRECTORY/github-app.pem" exec /opt/ddra/.venv/bin/ddra-live "$0" "$1"' \
  owner/repo <pr>
```

The user, groups, folder, umask, environment and key match `deploy/linux/systemd/ddra-serve.service`; the unit's
other hardening (such as `ProtectSystem=strict`) is not copied. The key path is set inside the shell because the
credential folder is known only once the command runs. The command was run on 20 Dec 2026 in systemd 252 and 255
containers with a stub in place of `ddra-live`: the user, groups, env files, readable key, arguments and exit code
were as expected. On 24 Dec 2026 it ran on an EC2 VM next to the service: v0.8.0's `ddra-live` made the run and then stopped
with an error, and the service did the run ([record](../results/linux/upgrade-2026-12-24.json)). That is fixed after v0.8.0.

**With compose**, run it in the service's container, which has the settings and the key (`$c` as in
[deploy/compose/README.md](../deploy/compose/README.md#start-check-stop); `ddra-local` with that profile), never with an inline
list. It needs a release after v0.8.0: up to then `ddra-live` did not read the stack's secret files. This command has not been
tried on a server.

```sh
$c exec -T ddra-remote ddra-live owner/repo <pr>
```

## Restart the runs an outage ended: `ddra-admin runs retry`

After GitHub, Anthropic, Docker, the sandbox engine or Postgres was out, runs that waited it out end `FAILED` with
`github_unavailable`, `model_unavailable`, `docker_unavailable`, `database_unavailable` or `service_unavailable`.
A run the model API refused for the key, the credit or the model id ends `FAILED model_refused`.
An upgrade can end runs `FAILED workflow_version_retired`, and a full daily cap ends a run at work
`NEEDS_HUMAN daily_cap`. Their PRs get no new run by themselves. Give them one,
all at once:

```sh
uv run ddra-admin runs retry            # list what it would do; nothing changes
uv run ddra-admin runs retry --yes      # make the new runs
```

- It looks at runs that ended in the last 24 hours with one of those reasons. `--since 3d` looks further back.
  `--repo owner/name` and `--run <run id>` (repeatable) narrow it. A named run is looked at whatever its age, and
  the line says why it is not retried.
- Each line is `retry` or `skip` with the reason. It skips a repo not on the list, a closed or merged PR, a PR
  whose head is a commit ddra pushed, a PR that already has a newer run, a run already retried, a head that had
  3 runs (runs an outage ended are not counted), a head the PR moved back to that already had a run, and a run
  whose repo, account or `DDRA_BUDGET_USD_PER_DAY` cap has no room for one more model call in the last 24 hours
  (run it again later). The runs it makes in one go count against the caps too. This is an early
  filter; the new run's workflow still checks the caps before every call.
- A run that ended any other way is not retried: never a bug (`internal_error:*`), a cancelled workflow, or any
  other `NEEDS_HUMAN` ending (a gate, the run's own budget, a reject). A run whose process crashed again and again
  (`workflow_max_recovery_attempts_exceeded`) is retried only with `--include-crashed`. The command then prints a
  warning, and each such line says `CRASH LOOP`: if a bug did it, the new run crashes the same way and pays for its
  calls again. Read the service log first.
- The new run is for the PR's head as GitHub shows it now. It waits, as a run from a webhook does. `ddra-serve`
  starts it in its turn, under `DDRA_MAX_ACTIVE_RUNS`, and runs it under its own settings: the repo's approvers,
  push policy and caps. With the service stopped, the runs wait until it starts. With the sandbox engine down,
  they wait until it is back.
- Both runs get an audit event: `retried_as` on the old run and `retry_of` on the new one. Running the command
  twice makes no second run.
- It reads the PRs with the App, so it needs the service's settings and App key, as `ddra-live` does (above). On
  the Mac, `uv run` in the repo folder has them.

**On Linux**, run it with the unit's settings, user and key, as for `ddra-live` above. Arguments after `sh` go to
the command; leave out `--yes` for the list:

```sh
sudo systemd-run --quiet --pipe --wait --collect \
  -p User=ddra -p Group=ddra -p SupplementaryGroups=docker \
  -p UMask=0077 -p WorkingDirectory=/var/lib/ddra -p Environment=HOME=/var/lib/ddra -p Environment=DDRA_ENV_FILES=none \
  -p EnvironmentFile=/etc/ddra/ddra.env -p EnvironmentFile=/etc/ddra/db.env -p EnvironmentFile=/etc/ddra/secrets.env \
  -p LoadCredential=github-app.pem:/etc/ddra/credentials/github-app.pem \
  /bin/sh -c 'DDRA_GITHUB_PRIVATE_KEY_PATH="$CREDENTIALS_DIRECTORY/github-app.pem" exec /opt/ddra/.venv/bin/ddra-admin runs retry "$@"' \
  sh --yes
```

**In the compose stack**, run it in the service container: `$c exec ddra-remote ddra-admin runs retry` (add
`--yes`), or `ddra-local` with the `local` profile. That container has the App key and the repo settings file. The
`admin` service does not: it has only the database URL, so `runs retry` cannot run there. Neither Linux form has
been run yet.

For one PR, `ddra-live owner/repo <pr>` (above) still works: it runs that PR in its own process, at once.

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
   hand-over comment; once Postgres is back, give it a new run with `uv run ddra-admin runs retry --yes`
   ([above](#restart-the-runs-an-outage-ended-ddra-admin-runs-retry)).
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

After the outage, a failed run's PR does not get a new run by itself. Give them all one with
`uv run ddra-admin runs retry --yes` ([above](#restart-the-runs-an-outage-ended-ddra-admin-runs-retry)), or wait
for a new head from Dependabot. For one PR, `uv run ddra-live owner/repo <pr>` works too.

## The alert says the model API refused a call

"the model API refused a call for the account or the setup (model_refused)". A run ended `FAILED model_refused`, and no
model call was answered since. Every other run will end the same way. The PRs get no comment about it. The alert repeats
every 6 hours for up to a day after the last such run, and stops once a call is answered.

1. Find the error's type in the service log: the line `run <run id>: model_refused; ending the run`, and the
   `ModelRefusedError: <type>` under it. The API's own message is left out on purpose.

   | Type | Check |
   |---|---|
   | `AuthenticationError` | The key was revoked, has expired or is wrong. |
   | `BadRequestError` | The account has no credit, a spend limit you set is reached, the organization is disabled, or the model needs data retention turned on. |
   | `EnforcedSpendLimitReachedError`, `ContractSpendLimitReachedError` | The monthly spend cap is reached. |
   | `PermissionDeniedError` | The key's workspace may not use the API or the model. |
   | `NotFoundError` | `DDRA_MODEL` is misspelled, retired, or not open to your account. |
   | another type | The Claude Console, for billing, limits and the organization's settings. |

2. Fix it: the credit and the limits in the Claude Console, the key as in [A key leaked](#a-key-leaked) (a new key, then
   a restart), or `DDRA_MODEL` in the service's settings and a restart.
3. List the runs, then give them a new one: `uv run ddra-admin runs retry`, then the same with `--yes`
   ([above](#restart-the-runs-an-outage-ended-ddra-admin-runs-retry)). Runs older than a day need `--since`.

A run that ended `internal_error:AuthenticationError` on v0.7.0 or older is not retried by the command. Close and reopen
its PR, or use `ddra-live`.

## The alert says the last runs ended FAILED

"The last 3 runs ended FAILED, most often ...". The last 3 ended runs, of at least two PRs, all failed in the last 24
hours with an outage reason or `internal_error:*`. The alert names the most common reason. Runs whose PR moved on or was
closed, and runs an upgrade retired, are not counted. If all your failures are of one PR, there is no such alert.

- An outage reason: check that service (GitHub, Anthropic, Docker, Postgres). Once it is back, run
  `uv run ddra-admin runs retry`, then with `--yes`.
- `internal_error:<type>`: read the service log at the time of those runs. It is a bug or a setup ddra does not know.
  `runs retry` does not restart these; close and reopen the PR once the cause is gone.

It repeats every 6 hours while the last 3 runs are still these, for up to a day. One run that ends in any other way
stops it.

## A repo was renamed or moved

In poll mode the log says `GitHub moved owner/name (renamed or transferred?)` each pass, and that repo gets no new
runs. In webhook mode its deliveries carry the new name, which is not on the list. GitHub answers the old name with
a redirect, and the service does not follow it. Put the new name in `DDRA_REPOS` or in the settings file, check
that the App's installation still holds the repo, and restart the service. Then run
`uv run ddra-admin doctor owner/new-name`. The other repos are polled as before while you do this.

GitHub usually redirects the old name, but not always. If someone takes the old name after a transfer (a fork or a
new repo under that name), GitHub answers 200 and the service polls that other repo under the listed name. So after
a transfer, check that the listed name is still the repo you mean.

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

## The key of the approval records is lost or leaked

This is the key in `DDRA_ATTEST_KEY_PATH` ([ATTESTATION.md](ATTESTATION.md)). It opens nothing: no push, no approval and no
login depends on it. But whoever has it can sign false records that look like yours.

**Lost.** Make a new one and restart ([Change the key](OPERATIONS.md#signed-approval-records)). Records signed before stay good
under the old public key: keep giving it out.

**Leaked.**

1. Make a new key in a new file, set `DDRA_ATTEST_KEY_PATH` to it and restart the service. Delete the old private key.
2. Tell everyone who has the old public key to stop using it, and give them the new one. There is no list ddra or a verifier
   looks at: a verifier trusts the keys it is given.
3. From now on a record signed with the old key proves nothing, also one dated before the leak: the thief chooses the date.
4. If you trust your database, sign the pushes again: `ddra-admin attest sign --repo owner/name`, for each repository, then
   `attest export`. Each push then has two records. Give out those that `attest verify --key new.pub` calls good. Pushes whose rows
   were pruned cannot be signed again.
5. If the key leaked with the host, the database is not to be trusted either. Compare what you sign with the approval
   comments on GitHub.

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
2. New model calls already stop at `DDRA_BUDGET_USD_PER_DAY`, and new runs wait until it has room. To stop all work now:
   `uv run ddra-mac uninstall`. Runs resume when you install again.
3. Lower `DDRA_BUDGET_USD_PER_RUN` or `DDRA_BUDGET_USD_PER_DAY` in `~/.config/ddra/ddra.env`, then
   `uv run ddra-mac install`.
4. Check the Anthropic console's monthly limit is set.

## Runs held by a daily cap

You get the alert "... run(s) held by a daily cap", or `uv run ddra-mac report` shows "held by a daily cap". New runs
wait because the last 24 hours' spend leaves no room for a whole run under the cap it names. Raising
`DDRA_MAX_ACTIVE_RUNS` does not help.

1. Nothing to do if the wait is fine: the runs start by themselves as spend leaves the 24-hour window.
2. `uv run ddra-admin doctor owner/repo` shows each cap of the repo and what is spent under it.
3. To start them sooner, raise the cap and restart the service: `DDRA_BUDGET_USD_PER_DAY` for all runs, or
   `daily_budget_usd` of the account or the repo in the settings file ([SETTINGS.md](SETTINGS.md#budgets)).
4. A run that was at work when the cap filled up ended `NEEDS_HUMAN daily_cap`. Give those PRs a new run once there is
   room: `uv run ddra-admin runs retry`, then again with `--yes`
   ([above](#restart-the-runs-an-outage-ended-ddra-admin-runs-retry)).

If `ddra-serve` logs that a cap "is smaller than one model call can cost", no run under it can repair anything, and its
runs do not wait: raise that cap.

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

## Restore from an off-host copy

Use this when the host and its local dumps are gone. You need the key file (your second copy) and the bucket.
Never restore a copy that `fetch` or `open` refused: a changed dump can run code in the service.

1. On the new host, install as usual, and set the same `DDRA_BACKUP_COPY_*` settings and key file (Mac:
   `~/.config/ddra/ddra.env`; Linux: `/etc/ddra/backup-copy.env`).
2. Pick a copy, by its UTC time: list the bucket with your provider's console or tool. Names are
   `ddra-<UTC time>.dump.enc`.
3. Download, check and decrypt it into a new folder (not the backups folder). On the Mac:

   ```sh
   uv run ddra-offhost fetch ddra-<time>.dump.enc --out ~/ddra-restore
   ```

   It writes `~/ddra-restore/ddra-<time>.dump` only if the integrity check passed. A download over 16 GiB is
   refused. "the copy failed its integrity
   check" means the copy was changed or this is not its key: stop, and treat the bucket as compromised. If you
   downloaded the file yourself: `uv run ddra-offhost open <file>.enc --out ~/ddra-restore`.

   On Linux the settings are in `/etc/ddra/backup-copy.env` (root only) and the key belongs to `ddra`. Run the tool
   as the backup unit does: systemd reads the file as root and runs the tool as `ddra`:

   ```sh
   sudo install -d -o ddra -g ddra -m 0700 /var/lib/ddra/restore
   sudo systemd-run --quiet --pipe --wait --collect -p User=ddra -p UMask=0077 \
     -p Environment=HOME=/var/lib/ddra -p Environment=DDRA_ENV_FILES=none \
     -p EnvironmentFile=/etc/ddra/backup-copy.env \
     /opt/ddra/.venv/bin/ddra-offhost fetch ddra-<time>.dump.enc --out /var/lib/ddra/restore
   ```

   It writes `/var/lib/ddra/restore/ddra-<time>.dump`. If you downloaded the file yourself, put it there and open
   it the same way:

   ```sh
   sudo install -o ddra -g ddra -m 0600 <file>.enc /var/lib/ddra/restore/
   sudo systemd-run --quiet --pipe --wait --collect -p User=ddra -p UMask=0077 \
     -p Environment=HOME=/var/lib/ddra -p Environment=DDRA_ENV_FILES=none \
     -p EnvironmentFile=/etc/ddra/backup-copy.env \
     /opt/ddra/.venv/bin/ddra-offhost open /var/lib/ddra/restore/<file>.enc --out /var/lib/ddra/restore
   ```

4. Restore the dump as in "Restore from backup", above (Mac), or [LINUX.md](LINUX.md#backups) (Linux), with
   `/var/lib/ddra/restore/ddra-<time>.dump` as the dump. Then delete it: `sudo rm -rf /var/lib/ddra/restore`. The
   encrypted copy stays in the bucket.

Compose stack: with `/etc/ddra/backup-copy.env` and `DDRA_BACKUP_COPY_KEY` in place, download into the backups
volume, then restore it as in "Backups and restore (compose)", below, with `/backups/restore/<file>.dump`:

```sh
$c run --rm --no-deps backup-copy ddra-offhost fetch ddra-<time>.dump.enc --out /backups/restore
```

After the restore, delete the decrypted dump; the encrypted copy stays in the bucket:

```sh
$c run --rm --no-deps --entrypoint rm backup-copy -rf /backups/restore
```

## Docker won't start

A run needing a check opens Docker Desktop and waits 120 s. Then it waits about half an hour more, then ends
`FAILED docker_unavailable`.

1. Open Docker Desktop yourself and look at its error.
2. `docker info` in a terminal must work.
3. Disk full: Docker Desktop, Troubleshoot, "Clean / Purge data". Our images download again.
4. Still broken: restart the Mac, or "Reset to factory defaults" in Docker Desktop. The database is not in
   Docker, so nothing is lost.
5. Then restart the failed PRs: `uv run ddra-admin runs retry`, then again with `--yes`
   ([above](#restart-the-runs-an-outage-ended-ddra-admin-runs-retry)).

## Docker has no free network

The service log says `all predefined address pools have been fully subnetted` (or `could not find an available,
non-overlapping` address pool). Each install makes its own Docker network, and Docker has run out of address
ranges for new ones. A run waits about half an hour for one to free up, then ends `FAILED docker_unavailable`.

1. See what holds networks: `docker network ls`. Ours carry the label `ddra=1`.
2. Remove networks nothing uses: `docker network prune` (it keeps the ones a container is on). Other projects'
   compose networks count too. Run it while no install is running: an install's network has no container for a
   moment after it is made, and a prune then removes it and fails that install without a retry.
3. Keep `DDRA_MAX_CONCURRENT_INSTALLS` (default 4) well under the number of networks Docker can make. A
   `ddra-live` run has its own 4 on top of the service's.
4. If the host needs more networks, give Docker more or smaller ranges: `default-address-pools` in
   `daemon.json` (Docker Desktop: Settings, Docker Engine), then restart Docker.
5. Then restart the failed PRs with `uv run ddra-admin runs retry --yes`
   ([above](#restart-the-runs-an-outage-ended-ddra-admin-runs-retry)).

## Linux and the compose stack

On a server, `$c` below is
`sudo docker compose --env-file /etc/ddra/compose.env -f /opt/ddra/deploy/compose/compose.yaml --profile remote`
and the service is `ddra-remote`. With the `local` profile, use `--profile local` and `ddra-local`. Every command
names the profile: without one, `up` starts only Postgres. For the host install from [LINUX.md](LINUX.md), use
`systemctl stop|start ddra-serve` instead of `$c stop|start`. Start with
`curl -s http://127.0.0.1:8000/healthz` and `$c ps`.

Secret files live in `/etc/ddra/credentials/`, owned by root, group 10100, mode 0640 (host install: root 0600).
Write a new one with `sudo install -o root -g 10100 -m 0640 <new file> /etc/ddra/credentials/<name>`. That is a new
file on disk, and a file mounted into a container keeps the old one, so recreate the service after it:
`$c up -d --wait --force-recreate ddra-remote`. A plain restart keeps the old value.

### Pause all pushes

Under `approve_first` (the only policy in use) nothing is pushed until a person approves a patch hash, so not
approving is already a pause. To stop everything at once:

1. Stop the service: `$c stop ddra-remote`. Runs in flight stop and resume when it starts again; nothing is lost.
2. If a host may be compromised, also suspend the App's installation on GitHub (the account or organisation's
   Settings, "GitHub Apps", the App, "Suspend"). That stops every GitHub write made with the App, wherever the key
   is. Lift the suspension only at the last step of the section that sent you here.

### The sandbox engine is down

`/healthz` names it in `sandbox_runtime` ("sandbox engine not reachable", "TLS handshake failed" for an expired
or untrusted certificate, or "TLS files not readable" if the client files went missing or unreadable while the
service ran), and `ddra-alert` sends it. No new run starts meanwhile: no run for a new delivery, no
successor for a superseded run, and no start of a run whose workflow never began. Every delivery waits in the
inbox, the events for runs already going too (a `/ddra reject` comment, a closed PR, a CI result), and none is
lost: they are handled within about a minute of the engine answering. A run that had already started waits about
half an hour, then ends `FAILED docker_unavailable`; once the engine is back, give those PRs a new run with
`ddra-admin runs retry --yes` ([above](#restart-the-runs-an-outage-ended-ddra-admin-runs-retry)), or wait for a
new head. Bring the engine back: on the sandbox host, `sudo systemctl status docker`; for TLS, Rotate the
sandbox TLS certificates (below). A PR superseded more than 24 hours before the engine answers again gets no
successor run: push a new commit, or start one with `ddra-live`.

### Rotate the GitHub App key

1. On the App's GitHub settings page, "Generate a private key".
2. Install it as `/etc/ddra/credentials/github-app.pem` (above; host install: `sudo install -m 0600 ...`), then
   delete the downloaded file.
3. `$c up -d --wait --force-recreate ddra-remote`, or `systemctl restart ddra-serve`. Check `/healthz`.
4. Delete the old key on the App's page.

### Rotate the Anthropic API key, the webhook secret or the alert URLs

1. Make the new value: a new key in the Anthropic console; for the webhook secret, a new random value
   (`openssl rand -hex 32`) set on the App's settings page; for the alert webhook or dead-man URL, a new URL from
   that service.
2. Compose: install it as `/etc/ddra/credentials/anthropic-api-key` or `webhook-secret` (above), then
   `$c up -d --wait --force-recreate ddra-remote`. The alert URLs: `sudo -e /etc/ddra/alert.env`; the next alert
   pass reads it. Host install: `sudo -e /etc/ddra/secrets.env` or `alert.env`, then `systemctl restart ddra-serve`.
3. For the API key: `ddra-admin doctor owner/repo --check-key` says whether Anthropic accepts it
   ([compose](../deploy/compose/README.md#start-check-stop), [Linux](LINUX.md#7-check-that-it-works)).
4. Disable the old API key or URL. Webhook deliveries signed with the old secret during the switch get 401; the
   catch-up poll picks them up.

### Rotate the Postgres password

1. `pw=$(openssl rand -hex 24)`, then send the statement on stdin, so the password is on no command line (`ps`
   shows command lines; `printf` is a shell builtin and starts no process):
   `printf "ALTER ROLE ddra PASSWORD '%s';\n" "$pw" | $c exec -T postgres psql -q -U ddra -d ddra`.
2. Write it to `credentials/postgres-password`, and the URL `postgresql://ddra:$pw@postgres:5432/ddra` to
   `credentials/database-url` (above, both). `unset pw`.
3. `$c up -d --wait --force-recreate ddra-remote`. The alert, backup and admin jobs read the files on each run.
   Postgres reads `postgres-password` only when it creates its data folder, so it needs no restart.

### Rotate the sandbox TLS certificates

`ddra-alert` (the `alert-remote` job) warns 21 days before `cert.pem` or `ca.pem` expires. `make-certs.sh` makes
certificates valid for 90 days. Docker has no revocation list for these certificates: the only way to make an old
client certificate useless is a new CA.

1. On a trusted machine: `deploy/remote-sandbox/make-certs.sh ./docker-tls-new DNS:<sandbox host> IP:<address>`
   (a new CA every time).
2. Sandbox host: replace `ca.pem`, `server-cert.pem` and `server-key.pem` in `/etc/docker/tls/` and
   `sudo systemctl restart docker`. From now on the old client certificate is refused. Runs that need the sandbox
   wait (durable sleeps, about half an hour).
3. Service host: replace the files inside `/etc/ddra/docker-tls/`, not the folder:
   `sudo install -o root -g 10100 -m 0640 docker-tls-new/client/{ca,cert,key}.pem /etc/ddra/docker-tls/`.
   The folder is mounted into the container; a new folder moved into its place would not be seen, the files in it
   are. The docker CLI reads them on each call. Check `/healthz` (`sandbox_runtime`).
4. Delete the old files and keep the new CA key offline.

### The sandbox host may be compromised

Signs: `deploy/remote-sandbox/audit-containers.sh` finds a container with a setting the sandbox never uses
(privileged, host namespaces, bind mounts, not gVisor); containers or images you do not expect; test results that
make no sense. The audit asks that host's own engine, so a host an attacker controls can hide containers from it;
a clean audit does not clear the host.

What it can do: forge test results and the `node_modules` and `site-packages` it sends back, and use its own
network. It has read the source of every repo checked there, private ones included. What it cannot do: read the
App key, the API key or the database ([REMOTE-SANDBOX.md](REMOTE-SANDBOX.md#what-this-does-not-buy)).

1. Pause all pushes (above), with the App suspended. Do not approve any proposal made since the suspected time.
2. Cut it off: on the sandbox host's firewall (or security group), remove the rule that lets the service host in.
3. Throw away what it sent back: the exports cached on the service host.
   `$c run --rm --no-deps --entrypoint sh ddra-remote -c 'rm -rf /var/lib/ddra/work/runs'` (host install:
   `sudo rm -rf /var/lib/ddra/work/runs`).
4. Make a new CA and certificates (above) before any new sandbox host is used: the old CA is no longer trusted.
5. Do not repair the host: build a new one from the image (Docker, gVisor, `daemon.json`, the new server files).
   Keep the old disk for analysis if you need it.
6. Read the proposals and pushes since the suspected time: every push named its commit in the proposal comment.
   Revert any you doubt ("A bad patch was pushed after approval"). Tell the owners of the private repos checked
   there that their source was exposed.
7. Point `DDRA_SANDBOX_DOCKER_HOST` at the new host and `$c up -d --wait`. Check that `/healthz` is 200 and the
   audit on the new host is clean. Then, on GitHub, lift the App's suspension (the same page, "Unsuspend").

### The service host may be compromised

The service host holds every secret. Treat all of them as leaked, and make each new one from a trusted machine.

1. Suspend the App's installation on GitHub (Pause all pushes, above). Stop the service if you still can.
2. Cut the host off: remove its inbound rules and its rule into the sandbox host.
3. Build a new service host; do not repair the old one. Keep its disk for analysis if you need it.
4. Rotate, onto the new host only:
   - the GitHub App key (generate a new one, delete every old one on the App's page);
   - the Anthropic API key (disable the old one; check the console's usage page);
   - the Postgres password, and with it `database-url` (and on a managed database, its admin password);
   - the webhook secret, on the App's settings page;
   - the alert webhook and dead-man URLs (`alert.env`);
   - the key of the approval records, if you use it ([above](#the-key-of-the-approval-records-is-lost-or-leaked));
   - the sandbox TLS client key and the CA: a new CA (Rotate the sandbox TLS certificates), since the old client
     key opens the sandbox engine.
5. Restore the database from a backup taken before the suspected time, if you doubt the database (Backups and
   restore, below).
6. Read the App's recent activity, the proposals and the pushes since the suspected time, and revert any you doubt.
7. Start the new host, check `/healthz`, then lift the App's suspension.

### Backups and restore (compose)

The nightly `ddra-compose-backup.timer` writes `pg_dump -Fc` files to the `ddra-backups` volume (newest 14), with
`pg_dump` from the same Postgres 19 image as the server. `ddra-alert` sends "no backup" or "newest backup is N h
old" when the newest file is over 30 hours old. To restore, load the dump into a new database, then give it the name
`ddra`. The backup job always dumps the database of that name: under another name, the nightly backups would go on
saving the old data.

```sh
$c stop ddra-remote
$c exec -T postgres createdb -U ddra ddra_restored
$c run --rm --no-deps --entrypoint sh backup -c 'PGPASSWORD=$(cat /run/secrets/postgres-password) \
  pg_restore --exit-on-error -h postgres -U ddra -d ddra_restored /backups/<file>.dump'
$c exec -T postgres psql -U ddra -d postgres \
  -c 'ALTER DATABASE ddra RENAME TO ddra_old' -c 'ALTER DATABASE ddra_restored RENAME TO ddra'
$c up -d --wait --force-recreate ddra-remote
```

Stop if one of these fails. `database-url` stays as it is: it ends in `/ddra`, as the compose README sets it up. Drop
`ddra_old` when the service has run for a day.

- **A rename fails** while something is connected to that database, such as an alert pass. Run the `psql` command again.
  If only the second rename was missing, the command prints one error (`database "ddra" does not exist`) and still does
  the second one. Check with `$c exec -T postgres psql -U ddra -l`.
- **`ddra_restored` already exists**, from a restore that failed: look at `database-url`. If it ends in
  `/ddra_restored`, that is your live database: see the next paragraph. If not, drop it
  (`$c exec -T postgres dropdb -U ddra ddra_restored`) and start again at `createdb`.
- **`ddra_old` already exists**, from an earlier restore: neither rename is done then. Drop it if you no longer need it,
  or use another name in the command, such as `ddra_old2`.

**If you restored with an older version of this page**, `database-url` ends in `/ddra_restored`, and the backup job went
on dumping the old database `ddra`. Every dump made since that restore holds the old data, and so does its off-host
copy. Do not restore from them. To put it right:

```sh
$c stop ddra-remote
$c exec -T postgres psql -U ddra -d postgres \
  -c 'ALTER DATABASE ddra RENAME TO ddra_old' -c 'ALTER DATABASE ddra_restored RENAME TO ddra'
sudo -e /etc/ddra/credentials/database-url     # the database name at the end: ddra
$c up -d --wait --force-recreate ddra-remote
$c run --rm --no-deps backup                   # at once: the only dump of the live data since that restore
$c run --rm --no-deps backup-copy              # if you use off-host copies
```

The restore with the renames was tried in the compose stack on a Mac with Docker Desktop, 23 December 2026, with the
published v0.6.0 image. It has not been run on a Linux host, and this repair has not been run at all.

A dump moves to another Postgres major with the `pg_restore` of the target's version: a newer `pg_restore` reads
an older dump, not the other way. The Mac setup in [OPERATIONS.md](OPERATIONS.md) uses Homebrew's
`postgresql@17`; this stack uses 19. So a Mac dump restores here; a dump from here needs Postgres 19 tools on the
Mac (`--pg-docker` with a `postgres:19` container).
