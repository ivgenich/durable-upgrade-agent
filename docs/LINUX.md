# Running it on a Linux server

This guide runs the service on one Ubuntu 24.04 VM, for example an AWS EC2 instance. It replaces the Mac's
launchd agents with systemd units, the Keychain with root-only files, and Docker Desktop's VM with gVisor. The
files are in [deploy/linux/](../deploy/linux/).

Two other ways to run it: the service image and compose stack ([deploy/compose/README.md](../deploy/compose/README.md)),
and the same stack with the sandbox on a second host, so the host with the keys holds no Docker socket for repo
code ([REMOTE-SANDBOX.md](REMOTE-SANDBOX.md)).

**It has run on one cloud host.** Steps 2 to 7 were followed, with stand-in App values, on an AWS EC2 `t4g.medium`
(arm64) and in a local Ubuntu 24.04 VM. On the EC2 VM, four real runs (GitHub plus the model) were then started by
hand with `ddra-live`. On 20 December 2026 the service itself ran one real repair on Linux, from a webhook to the
push, as the compose stack on two EC2 hosts ([REMOTE-SANDBOX.md](REMOTE-SANDBOX.md#what-was-tested)). What ran on
the single VM and what did not is in [What was tested](#what-was-tested).

## The shape

- `ddra-serve` runs on the host under systemd, as a dedicated user `ddra`. It is not in a container: it starts
  its own sandbox containers, so in a container it would need the Docker socket mounted in, which gives the same
  power with less to see.
- Docker runs every container that holds repo code under gVisor (`runsc`).
- Postgres 19 runs in one container bound to 127.0.0.1, or on RDS.
- Three timers: a nightly backup, a daily summary in the journal, and alerts every 5 minutes through a webhook or a
  command ([Alerts](#alerts)). A fourth, a weekly prune, is shipped off.
- Poll mode by default. Nothing on the internet has to reach the VM.

## Why a dedicated VM

The `ddra` user is in the `docker` group. Anyone who can use the Docker socket can start a container that mounts
`/` and so is root on the host. So the service is root-equivalent there, whatever the unit's hardening says. Use
a VM that does nothing else: no other services, no other secrets, and on EC2 an instance role with no
permissions (or no role). The sandbox containers never get the socket.

## Why gVisor is required here

On a Mac, repo code runs in Docker Desktop's Linux VM, and the App key, API key and database stay on macOS. On a
Linux host there is no such VM. A container under `runc` shares the host's kernel with the service, its GitHub
App key, its API key and its database connection. One kernel bug reached from an install script or a test would
reach all of them. gVisor puts a user-space kernel between the container and the host kernel.

The example settings set both `DDRA_SANDBOX_RUNTIME=runsc` and `DDRA_REQUIRE_SANDBOX_RUNTIME=runsc`. With the
second one, `ddra-serve` refuses to start unless `DDRA_SANDBOX_RUNTIME` is `runsc` and `docker info` lists a `runsc`
runtime (`src/ddra/sandbox/runtime_check.py`). The error names what to fix.

## 1. The VM

- **Size.** One check holds up to 3 GB plus its work area (2 GB by default) in memory. Add Postgres, the service
  and Docker. Start with 4 vCPUs and 16 GB, for example `m7g.xlarge` (arm64) or `m7i.xlarge` (x86). Disk: 40 GB
  gp3 or more for images and Docker volumes.
- **Network.** Inbound: SSH from your address only. Webhook mode also needs 80 and 443 for Caddy. Poll mode needs
  no inbound port besides SSH.
- gVisor's default platform (`systrap`) needs no nested virtualisation, so it should work on any instance type.
  It worked on a `t4g.medium` (Graviton) and a `t3.xlarge` (x86) EC2 instance; other types are not tested.

## 2. Packages, Docker and gVisor

```sh
sudo apt-get update && sudo apt-get install -y ca-certificates curl gnupg git openssl
# Docker Engine, from Docker's apt repository
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu noble stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list
# gVisor, from its apt repository
curl -fsSL https://gvisor.dev/archive.key | sudo gpg --dearmor -o /usr/share/keyrings/gvisor-archive-keyring.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/gvisor-archive-keyring.gpg] https://storage.googleapis.com/gvisor/releases release main" \
  | sudo tee /etc/apt/sources.list.d/gvisor.list
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin runsc
sudo runsc install                 # adds "runsc" to /etc/docker/daemon.json
sudo systemctl restart docker
sudo docker info --format '{{json .Runtimes}}' | grep -o '"runsc"'
sudo docker run --rm --runtime=runsc busybox uname -r   # prints a "-gvisor" kernel version
# uv, for every user
curl -LsSf https://astral.sh/uv/install.sh | sudo env UV_INSTALL_DIR=/usr/local/bin INSTALLER_NO_MODIFY_PATH=1 sh
```

## 3. The user and the code

```sh
sudo useradd --system --home-dir /var/lib/ddra --shell /usr/sbin/nologin ddra
sudo usermod -aG docker ddra       # root-equivalent: see "Why a dedicated VM"
sudo install -d -o ddra -g ddra -m 0700 /var/lib/ddra
sudo git clone https://github.com/ivgenich/durable-upgrade-agent /opt/ddra
cd /opt/ddra && sudo env UV_PYTHON_INSTALL_DIR=/opt/ddra-python uv sync --locked --no-dev
```

The code and its Python belong to root. The service can read them but not change them. Its only writable place
is `/var/lib/ddra`.

## 4. Postgres

The database is trusted: DBOS stores workflow state with Python pickle, so whoever can write to the database can
run code in the service. Keep it reachable by the service only.

Both options keep their settings in `/etc/ddra`:

```sh
sudo install -d -m 0755 /etc/ddra && sudo install -d -m 0700 /etc/ddra/credentials
```

**Local, on the same VM** ([deploy/linux/postgres/compose.yaml](../deploy/linux/postgres/compose.yaml)):

```sh
pw=$(openssl rand -hex 24)
printf 'POSTGRES_PASSWORD=%s\n' "$pw" | sudo install -m 0600 /dev/stdin /etc/ddra/postgres.env
printf 'DDRA_DATABASE_URL=postgresql://ddra:%s@127.0.0.1:5432/ddra\n' "$pw" | sudo install -m 0600 /dev/stdin /etc/ddra/db.env
unset pw
sudo docker compose -f /opt/ddra/deploy/linux/postgres/compose.yaml up -d --wait
```

It listens on 127.0.0.1:5432 only. Docker starts it again at boot.

**RDS.** Create it in the same VPC, not publicly accessible, with a security group that allows 5432 only from
the VM's security group. Use `sslmode=verify-full` with the RDS CA bundle (example in
[db.env.example](../deploy/linux/env/db.env.example)). Check that RDS offers the Postgres major version you
want; CI and the tests use Postgres 19. For backups, install the matching
`postgresql-client-<major>` from the PostgreSQL apt repository and leave `DDRA_BACKUP_ARGS` empty. RDS is not
tested.

```sh
sudo curl -fsSL -o /etc/ddra/rds-ca.pem https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem
sudo install -m 0600 /opt/ddra/deploy/linux/env/db.env.example /etc/ddra/db.env
sudo -e /etc/ddra/db.env      # set the RDS host, user and password in DDRA_DATABASE_URL
```

**Which user goes in `DDRA_DATABASE_URL`.** Start-up applies the schema migrations
([OPERATIONS.md](OPERATIONS.md#schema-migrations)). On a fresh database that creates tables and a scratch schema,
so the user must own the database, or have `CREATE` on the database and on schema `public`. On RDS, do not use
the master user: create a `ddra` user and a `ddra` database it owns (`CREATE DATABASE ddra OWNER ddra`). In the local
compose Postgres, `ddra` is the superuser and owns the `ddra` database. Once migrated, a user with only `SELECT`, `INSERT`, `UPDATE` and `DELETE` on
the tables (and `USAGE` on their sequences) can run the service, but a release that adds a migration then needs
the owner for its start, or a `ddra-admin migrate` run as the owner. DBOS also creates and migrates its own
`dbos` schema at launch, which needs `CREATE` on the database; a DML-only user is not tested with DBOS.

## 5. Settings and secrets

No secret is in a unit file. systemd reads these files as root before it starts the service as `ddra`.
Create them from the examples first, so each one has the right owner and mode before anything is written into it:

```sh
sudo install -m 0644 /opt/ddra/deploy/linux/env/ddra.env.example /etc/ddra/ddra.env
sudo install -m 0600 /opt/ddra/deploy/linux/env/secrets.env.example /etc/ddra/secrets.env
sudo install -m 0600 /opt/ddra/deploy/compose/env/alert.env.example /etc/ddra/alert.env
sudo -e /etc/ddra/ddra.env    # set DDRA_GITHUB_APP_ID, DDRA_GITHUB_APP_SLUG and DDRA_REPOS (yours, not the examples)
```

| File | Mode | Holds |
|---|---|---|
| `/etc/ddra/ddra.env` | root 0644 | settings, no secrets ([example](../deploy/linux/env/ddra.env.example)) |
| `/etc/ddra/db.env` | root 0600 | `DDRA_DATABASE_URL` with its password |
| `/etc/ddra/secrets.env` | root 0600 | `ANTHROPIC_API_KEY`; `DDRA_WEBHOOK_SECRET` in webhook mode ([example](../deploy/linux/env/secrets.env.example)) |
| `/etc/ddra/credentials/github-app.pem` | root 0600 | the App private key |
| `/etc/ddra/alert.env` | root 0600 | where alerts go: `DDRA_ALERT_WEBHOOK_URL` and/or `DDRA_ALERT_COMMAND` ([example](../deploy/compose/env/alert.env.example)) |

The App key goes in with `LoadCredential`. systemd copies it into a private directory that only this service
sees, and the unit sets `DDRA_GITHUB_PRIVATE_KEY_PATH` to it. The code reads a key file
(`src/ddra/app/runtime_factory.py`), so nothing else changes. The API key, the webhook secret and the database
URL come from `secrets.env` and `db.env` here. They are in the service's environment while it runs, as on the
Mac: root and the `ddra` user can read them from `/proc/<pid>/environ`, and a crash tool that dumps the
environment would show them. The service also takes each of them as a file (`ANTHROPIC_API_KEY_FILE`,
`DDRA_WEBHOOK_SECRET_FILE`, `DDRA_DATABASE_URL_FILE`; `src/ddra/core/secret_files.py`), which the compose stack
uses. It reads the file at start and puts the value in its own environment, so on this host install it changes
where the value rests on disk, not what `/proc` shows while it runs.

Do not set `DDRA_GITHUB_PRIVATE_KEY_PATH` in an env file: in systemd an `EnvironmentFile` value wins over the
unit's `Environment=` line. `DDRA_SECRETS` stays `env`; the Keychain is macOS only.

**Signed approval records** (optional, [ATTESTATION.md](ATTESTATION.md)). The service reads this key itself, so the `ddra` user
owns the file:

```sh
sudo install -d -o root -g root -m 0755 /etc/ddra/credentials
sudo sh -c 'umask 077; /opt/ddra/.venv/bin/ddra-admin attest keygen /etc/ddra/credentials/attest.key' > attest.pub
sudo chown ddra:ddra /etc/ddra/credentials/attest.key       # mode stays 0600
sudo -e /etc/ddra/ddra.env      # DDRA_ATTEST_KEY_PATH=/etc/ddra/credentials/attest.key
sudo systemctl restart ddra-serve && journalctl -u ddra-serve -n 50 | grep 'approval records'
```

`LoadCredential` is not used for it: systemd may show such a file as readable by a group, and the service refuses that.
Keep `attest.pub`: `keygen` leaves an existing key as it is, but the `>` empties the file first. To make it again:
`sudo openssl pkey -in /etc/ddra/credentials/attest.key -pubout > attest.pub`. The log line needs a release after v0.8.0.
`attest sign` and `attest export` run like `prune` ([Database upkeep](#database-upkeep-ddra-admin)). Tried on an EC2 VM on
24 December 2026 ([record](../results/linux/upgrade-2026-12-24.json)).

**The GitHub App.** Two ways:

- Reuse an App you have. On its GitHub settings page, "Generate a private key", copy the `.pem` to the VM with
  `scp`, then `sudo install -m 0600 <file>.pem /etc/ddra/credentials/github-app.pem` and delete the copy. Put its
  id and slug in `ddra.env`.
- Create one on the VM. `ddra-setup-app` serves its page on 127.0.0.1:8765, so open an SSH tunnel from your
  machine (`ssh -L 8765:127.0.0.1:8765 <vm>`), run
  `sudo -u ddra -H /opt/ddra/.venv/bin/ddra-setup-app owner/repo` on the VM, and open
  `http://127.0.0.1:8765/` in your browser. It writes `/var/lib/ddra/.config/ddra/app.pem` and `ddra.env`. Move
  the key to `/etc/ddra/credentials/github-app.pem`, the id and slug to `/etc/ddra/ddra.env`, the webhook secret
  (if any) to `secrets.env`, then delete `/var/lib/ddra/.config/ddra`. Not tested on a VM.

Then put the API key in `secrets.env`, which already exists with mode 0600, with an editor run by root
(`sudo -e /etc/ddra/secrets.env`), and set a monthly limit in the Anthropic console. Check the modes:
`sudo ls -l /etc/ddra /etc/ddra/credentials` should show 0600 on every file except `ddra.env`.

## 6. Start it

```sh
sudo cp /opt/ddra/deploy/linux/systemd/* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemd-analyze verify /etc/systemd/system/ddra-*.service /etc/systemd/system/ddra-*.timer
sudo systemctl enable --now ddra-serve.service ddra-backup.timer ddra-report.timer ddra-alert.timer
```

`ddra-serve` restarts after a crash at most once a minute. After 5 failed starts in 10 minutes it stays stopped.
Start it again with `sudo systemctl reset-failed ddra-serve && sudo systemctl start ddra-serve`.

## 7. Check that it works

```sh
systemctl status ddra-serve
journalctl -u ddra-serve -f                       # the service log; Ctrl-C to stop
sudo systemctl start ddra-report && journalctl -u ddra-report -n 12 -o cat
```

The report should say `service: alive, last heartbeat ... ago`. The service also answers on 127.0.0.1:8000:
`curl -s http://127.0.0.1:8000/healthz` gives 200 and `"status": "ok"` when the database answers, the instance
lock is held, the loops tick and gVisor is registered (`sandbox_runtime`, since this setup sets
`DDRA_REQUIRE_SANDBOX_RUNTIME=runsc`); 503 names each failing check. `curl -s http://127.0.0.1:8000/metrics` gives
the Prometheus metrics. Both are listed in [OPERATIONS.md](OPERATIONS.md) "Health and metrics", with
`DDRA_METRICS_HOSTS` for a scraper that uses another name than 127.0.0.1. Caddy forwards only `/webhooks/github`,
so neither is reachable from outside. In webhook mode, an unsigned POST must get 401:
`curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'X-GitHub-Event: ping' -H 'X-GitHub-Delivery: check-1'
-H 'Content-Type: application/json' --data '{}' http://127.0.0.1:8000/webhooks/github`. Without the two
`X-GitHub-` headers the answer is 422 instead, before the signature is checked.

To check the Anthropic key and the model, and whether a repo would get runs, run doctor with the service's settings and
keys ([OPERATIONS.md](OPERATIONS.md#why-does-a-repo-get-no-run)):

```sh
sudo systemd-run --quiet --pipe --wait --collect -p User=ddra -p Environment=DDRA_ENV_FILES=none \
  -p EnvironmentFile=/etc/ddra/ddra.env -p EnvironmentFile=/etc/ddra/db.env -p EnvironmentFile=/etc/ddra/secrets.env \
  -p LoadCredential=github-app.pem:/etc/ddra/credentials/github-app.pem \
  sh -c 'DDRA_GITHUB_PRIVATE_KEY_PATH="$CREDENTIALS_DIRECTORY/github-app.pem" \
    exec /opt/ddra/.venv/bin/ddra-admin doctor you/repo-one --check-key'
```

## Webhooks (optional)

Poll mode (`DDRA_INGEST=poll`, the default in the example) needs no public URL: the service lists `DDRA_REPOS`
every `DDRA_POLL_S` seconds. Use it unless you need faster starts.

For webhook mode, set `DDRA_INGEST=webhook` and `DDRA_WEBHOOK_SECRET`, keep `DDRA_REPOS` (the allowlist, also
read by the catch-up poll; or a root-owned settings file, [SETTINGS.md](SETTINGS.md)),
and put HTTPS in front with Caddy ([deploy/linux/caddy/Caddyfile](../deploy/linux/caddy/Caddyfile)). It passes
only `/webhooks/github` to 127.0.0.1:8000 and gets its own certificate. Install Caddy from its apt repository
(caddyserver.com/docs/install, "Debian, Ubuntu"), copy the file to `/etc/caddy/Caddyfile` with your host name,
run `sudo systemctl reload caddy`, and open ports 80 and 443 in the VM's security group. Webhook App setup is tested on the fake GitHub only
([OPERATIONS.md](OPERATIONS.md#settings-the-github-app-and-run-behaviour-any-host)). Caddy is not tested here.

## Backups

`ddra-backup.timer` runs `ddra-mac backup` at 03:15 (a missed time runs at the next boot). It is the Mac's
command: `pg_dump -Fc`, newest 14 kept, mode 0600. With the local Postgres, `DDRA_BACKUP_ARGS=--pg-docker
ddra-postgres` runs `pg_dump` inside that container. Files go to
`/var/lib/ddra/Library/Application Support/ddra/backups/` (the Mac's layout under the service user's home).

**Off-host copies.** The dumps are on this VM's disk and do not survive the VM. To copy each one off it, create
`/etc/ddra/backup-copy.env` from `deploy/linux/env/backup-copy.env.example` (root:root 0600; only
`ddra-backup.service` reads it) and a key the `ddra` user can read:

```sh
sudo install -d -o root -g root -m 0755 /etc/ddra/credentials
sudo sh -c 'umask 077; openssl rand -hex 32 > /etc/ddra/credentials/backup-copy.key'
sudo chown ddra:ddra /etc/ddra/credentials/backup-copy.key      # mode stays 0600
sudo cp deploy/linux/systemd/ddra-backup.service /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl start ddra-backup.service && journalctl -u ddra-backup.service -n 5
```

Keep a second copy of the key off this VM; without it no copy can be opened. After the dump, the unit encrypts it,
copies it, reads it back and compares size and SHA-256, and records the result in `offhost-copy.json` next to the
dumps. The destination is an S3 bucket through the built-in client, or any `SOURCE DESTINATION` copy tool
(`DDRA_BACKUP_COPY_COMMAND`, run as the `ddra` user: rclone, the aws CLI, scp). How it works, the bucket rights to
give, and why the copy is encrypted and checked: [OPERATIONS.md](OPERATIONS.md#off-host-backup-copies). Old copies
are not deleted: set a lifecycle rule on the bucket. The unit stops after 2 hours (`TimeoutStartSec`); each transfer stops after 30
minutes. Without `backup-copy.env`, the unit logs "no off-host copy
configured", `ddra-alert` prints the same warning each pass (not sent), and `/healthz` lists it under `warnings`. If copies were configured before, that warning says they were configured
and are not now (OPERATIONS.md, Off-host backup copies).
`/metrics` has `ddra_backup_offhost_configured`, `ddra_backup_offhost_last_ok_timestamp_seconds` and
`ddra_backup_offhost_record_unreadable`. Set
`DDRA_BACKUP_COPY_MAX_AGE_H` in `ddra.env` to change the 36-hour alert limit. Restore from a copy:
[RUNBOOK.md](RUNBOOK.md#restore-from-an-off-host-copy).

**Restore.** Restore into a new database, check it, then point the service at it. The dump file name is the one
you pick from the backups folder:

```sh
sudo systemctl stop ddra-serve
sudo bash -c 'set -a; . /etc/ddra/db.env; set +a
  HOME=/var/lib/ddra /opt/ddra/.venv/bin/ddra-mac restore "/var/lib/ddra/Library/Application Support/ddra/backups/<dump>" \
    --to "${DDRA_DATABASE_URL%/*}/ddra_restored" --pg-docker ddra-postgres'
sudo -e /etc/ddra/db.env      # change the database name at the end of DDRA_DATABASE_URL to ddra_restored
sudo systemctl start ddra-serve
```

With RDS, leave out `--pg-docker ddra-postgres`; `pg_restore` then comes from the installed client.

## Alerts

`ddra-alert.timer` runs `ddra-alert check` every 5 minutes (`src/ddra/alert/`). It sends the Mac alert agent's
alerts and some more:

- a stuck run (not finished, no step for 2 hours);
- a run the model API refused (`model_refused`), or the last 3 runs all failed ([RUNBOOK.md](RUNBOOK.md#the-alert-says-the-model-api-refused-a-call));
- a run waiting to start for over 6 hours (`DDRA_ALERT_WAITING_H` in `ddra.env`): the service is not starting
  runs, or `DDRA_MAX_ACTIVE_RUNS` is too low for the load. A run whose repo left the allowlist is not counted:
  `ddra-mac report` lists those apart ("waiting, repo not listed"), and they start if the repo is listed again;
- a run a daily cap has held for as long, with the cap's name ([RUNBOOK.md](RUNBOOK.md#runs-held-by-a-daily-cap));
- spend over 80% of `DDRA_BUDGET_USD_PER_DAY` in the last 24 hours;
- the service down: no heartbeat for over 30 minutes, or none ever;
- the database not reachable, or refusing our settings, or not answering in time. The pass gives the database
  10 seconds to connect, 10 seconds to wait for a lock, 25 seconds per query and 30 seconds in all;
- `/healthz` not answering 200 (`DDRA_HEALTHZ_URL`, default `http://127.0.0.1:8000/healthz`). The alert names the
  failing checks, for example `failing: drain_loop`. A `DDRA_HEALTHZ_URL` that is not a URL is this alert too;
- no contact with GitHub for over 2 hours (`DDRA_ALERT_GITHUB_H` in `ddra.env`, at least 1.5): GitHub or the network is
  down, the App's key was revoked, or the App was suspended or uninstalled. `/healthz` stays 200, because a restart does
  not help. An idle service asks GitHub itself, so a quiet day is no alert
  ([OPERATIONS.md](OPERATIONS.md#contact-with-github));
- no backup dump newer than 30 hours in the backups folder (`DDRA_BACKUP_DIR`, set by the unit). Change the
  limit with `DDRA_BACKUP_MAX_AGE_H` in `ddra.env`. A value that is not a positive number of hours (`30h`) is not
  used: the pass prints a warning and keeps the default;
- with an off-host copy configured: none made yet, or the last good one older than 36 hours (Backups, above);
- less than 10% free on `/var/lib/ddra` or `/var/lib/docker` (`DDRA_ALERT_DISK_PATHS`, set by the unit);
- with a remote sandbox engine (`DOCKER_CERT_PATH`), a TLS certificate that expires within 21 days.

**Dead-man ping.** An alert job on this host says nothing when the host itself is down. Set
`DDRA_ALERT_HEARTBEAT_URL` in `alert.env` to a URL outside this host that you choose, which alerts you when its
pings stop. Every pass ends with a GET to it.

Where they go is set in `/etc/ddra/alert.env` (root 0600), read by systemd as root:

- `DDRA_ALERT_WEBHOOK_URL`: a POST of `{"text": "ddra alert: ..."}`, the shape Slack and Mattermost incoming
  webhooks take. The URL is never printed.
- `DDRA_ALERT_COMMAND`: a command, split like a shell line but run without a shell, with the text on stdin and
  `DDRA_ALERT_TITLE` in its environment. The command does not get ddra's own settings (`DDRA_*`,
  `ANTHROPIC_API_KEY`): they hold the database password and the URLs above. The rest of the environment is passed
  on, such as `PATH`, `HTTPS_PROXY` or a CA bundle. So keep the copy tool's own secrets (`AWS_*`, `RCLONE_*`)
  in `backup-copy.env`, which the alert unit does not read, not in `ddra.env`. A `mail` through a local Postfix
  does not work under the unit: Postfix hands mail over through a setgid helper (`NoNewPrivileges=yes` stops it)
  into `/var/spool/postfix`, which `ProtectSystem=strict` makes read-only. Use the webhook, or a command that sends
  over the network (an SMTP client such as `msmtp`), not a local mail queue.

The same alert goes out at most every 6 hours (the sent log is `/var/lib/ddra/alerts-sent.json`). An alert is
written to the log only after its send worked, so one that could not be sent, or a pass that systemd stopped, is
tried again at the next pass. Each send gives up after 10 seconds, and a pass stops sending after 90 seconds (the
unit allows 120); the rest go out at the next pass. A webhook that answers only after the 10 seconds counts as
failed, so its alert may arrive twice. With both channels set, each is tracked on its own: when the webhook
fails and the command works, only the webhook is tried again. The unit exits 1, and shows in `systemctl --failed`,
when a send failed or no channel is set. A setting that cannot be used (a command with an open quote, a webhook
URL or `DDRA_ALERT_HEARTBEAT_URL` that is not an http(s) URL, a service setting that does not validate, such as
`DDRA_BUDGET_USD_PER_DAY=-1`) stops the pass: one line names the setting, and the unit exits 1. For a service setting, the pass also sends one
alert that names it, at most every 6 hours. A sent log that is not valid JSON is read as empty, with a warning
line. A sent log that cannot be written (a full disk, a read-only folder) does not stop the pass: every alert that
is due is sent, then one more that says the log cannot be written, the dead-man ping is skipped, and the unit
exits 1. Until it is fixed, each alert repeats at every pass. Test the channel with:

```sh
sudo systemd-run --quiet --pipe --wait --collect -p User=ddra -p Environment=DDRA_ENV_FILES=none \
  -p EnvironmentFile=/etc/ddra/ddra.env -p EnvironmentFile=/etc/ddra/db.env -p EnvironmentFile=/etc/ddra/alert.env \
  /opt/ddra/.venv/bin/ddra-alert test
```

`ddra-report.timer` still runs `ddra-mac report` at 09:00 into the journal (`journalctl -u ddra-report`).

The tests use a stub command and a stub webhook on a local port (`tests/unit/test_linux_alert.py`); the units pass
`systemd-analyze verify` (`deploy/linux/verify-units.sh`). On 24 December 2026 the timer ran on an EC2 VM
and sent an alert (no backup yet) through a command.

The service unit does not act on `/healthz` itself. systemd cannot act on an HTTP answer by itself, and a restart
on 503 would be wrong for the common cases: a database outage is already waited out by the service, and a stalled
loop needs a person to read the log. The service already exits by itself when it loses the instance lock or its
executor slot, and `Restart=on-failure` starts it again. A second `ddra-serve` on the same database (a copy of the
unit under another name, or a manual start) exits with code 3, so systemd counts it as a failed start.
After a network break to a remote database (RDS), a restart may wait up to 5 minutes for Postgres to drop the old
process's lock; [OPERATIONS.md](OPERATIONS.md) "One instance per database" has the details and the manual recovery.

## Upgrades

As on the Mac ([OPERATIONS.md](OPERATIONS.md#upgrade)): a new `APPLICATION_VERSION` ends every run still in
flight, so let those runs end before you upgrade. Read [UPGRADING.md](UPGRADING.md) first: its notes for each
version list the new files and units to set up, for example `/etc/ddra/alert.env` and `ddra-alert.timer`. Then:

```sh
cd /opt/ddra && sudo git pull && sudo env UV_PYTHON_INSTALL_DIR=/opt/ddra-python uv sync --locked --no-dev
sudo cp deploy/linux/systemd/* /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl restart ddra-serve
```

Upgrade gVisor and Docker with `apt-get upgrade`, then restart Docker and the service.

## Database upkeep (ddra-admin)

`ddra-admin migrate` and `ddra-admin prune` ([OPERATIONS.md](OPERATIONS.md#pruning)) need the database URL. It
is in `/etc/ddra/db.env`, which only root can read. Let systemd read the files as root and run the tool as
`ddra`, as it does for the service:

Any ddra tool run by hand as the `ddra` user needs `DDRA_ENV_FILES=none`, set in its environment or passed with
`systemd-run` as below. `ddra-admin` without `--database-url` builds the same settings as the service to find
`DDRA_DATABASE_URL`, so without it the tool reads `/var/lib/ddra/.env` and `~/.config/ddra/ddra.env`, which the
`ddra` user owns, and one of them could point it at another database ([SETTINGS.md](SETTINGS.md)). `prune` and
`purge-repo` read the settings with `--database-url` too, to find the trace files, and stop at an invalid one.

```sh
sudo systemd-run --quiet --pipe --wait --collect -p User=ddra -p Environment=DDRA_ENV_FILES=none \
  -p EnvironmentFile=/etc/ddra/ddra.env -p EnvironmentFile=/etc/ddra/db.env \
  /opt/ddra/.venv/bin/ddra-admin prune            # add --apply to delete; DBOS workflows and audit rows are kept
```

`ddra-admin purge-repo OWNER/NAME` runs the same way ([OPERATIONS.md](OPERATIONS.md#delete-one-repositorys-data)).

To export the DBOS workflows and audit rows and then delete them too, add
`--apply --export-audit /var/lib/ddra/audit-export.jsonl`: an absolute path in a directory `ddra` can write (its
home under systemd-run). Copy the file off the host afterwards if it must survive the host.

For `migrate`, stop the service before (`sudo systemctl stop ddra-serve`) and start it after. A weekly
`prune --apply` is shipped as `ddra-prune.timer`, off by default: enable it after one dry run, with
`sudo systemctl enable --now ddra-prune.timer`. Its unit starts `ddra-backup.service` and waits for it, and does
not prune if the backup fails. It passes no `--export-audit`, so it deletes only processed webhook_inbox rows the
service did not sweep, and the trace files of old runs: DBOS workflows, audit rows and evidence stay, and no space is
freed in the database. Do not pass
`--database-url` on the command line: the password would show in `ps` and in the shell history. This form is not
tested on a VM.

## Service image

This page runs the service on the host, not in a container: in a container on this host it would need the Docker
socket, which is root here, so it would add a layer without taking that power away. The image and the compose
stack are in [deploy/compose/README.md](../deploy/compose/README.md). Their `remote` profile moves the sandbox to a
second host, and then the service container holds no socket at all ([REMOTE-SANDBOX.md](REMOTE-SANDBOX.md)).

## What was tested

In a local Lima VM: Ubuntu 24.04, kernel 6.8, arm64, 4 CPUs, 6 GB, Docker Engine from Docker's apt repository,
gVisor `release-20261207.4` (`systrap`). Stand-in App values (a generated key, a fake API key), webhook mode with
the catch-up off, so the service made no GitHub or model call.

- `tests/sandbox` plus the two e2e PR-flow tests (`tests/e2e/test_pr_flow.py`, `test_pr_flow_python_script.py`;
  mock model, fake GitHub, $0) with `DDRA_SANDBOX_RUNTIME=runsc`, `DDRA_REQUIRE_DOCKER=1` and a test Postgres:
  230 passed, none skipped, in 4 minutes. `docker inspect` during a run showed every install and check container
  (node and Python images, with and without the egress network) on `runsc`. The helper containers the code
  starts without a runtime flag stay on `runc`: the egress proxy, and the helpers that prepare and read the
  work volumes (`sandbox/volumes.py`, some as root with CHOWN, DAC_OVERRIDE and FOWNER) and the install record
  (`sandbox/install_record.py`). None of them runs repo code, but some read files that repo install code
  wrote.
  Since step 4 (17 December 2026) those helpers get `--runtime=runsc` too; only the egress proxy stays on
  `runc`. That ran in a second Lima VM (gVisor `release-20261214.0`): `tests/sandbox` 243 passed, and every
  helper, install and check container was on `runsc` ([REMOTE-SANDBOX.md](REMOTE-SANDBOX.md#what-was-tested)).
- `systemd-analyze verify` on all five units: no warnings (also in an `ubuntu:24.04` container:
  `deploy/linux/verify-units.sh`).
- `ddra-serve` under its unit, with the local Postgres from compose: started, applied its schema, wrote its
  heartbeat. Listening on 127.0.0.1:8000 only; Postgres on 127.0.0.1:5432 only. A signed `ping` delivery got
  202, an unsigned one 401.
- With `DDRA_SANDBOX_RUNTIME=runc` it refused to start, naming the setting. With `runsc` removed from Docker's
  config it refused too: "Docker has no runtime named runsc (it has: io.containerd.runc.v2, runc)". Both came
  back up once fixed; the Postgres container came back after a Docker restart.
- Under the unit's hardening, the `ddra` user started a `--runtime=runsc` container (kernel `4.19.0-gvisor`).
  `systemd-analyze security` rates the unit 2.9 ("OK").
- `ddra-backup.service` wrote a dump (mode 0600); `ddra-report.service` printed the summary with a fresh
  heartbeat.

On AWS EC2, 16 December 2026: `t4g.medium` (2 vCPUs, 4 GB, arm64) in eu-central-1, the Ubuntu 24.04 image from
Canonical, 30 GB gp3. Steps 2 to 7 were run as written on this page, with the same stand-in App values. The run
found and fixed four gaps in this page: the settings files were never created, `secrets.env` could be created
readable by all, the RDS path had no commands, and the 401 check had no GitHub headers.

- gVisor from its apt repository: `docker run --runtime=runsc busybox uname -r` printed `4.19.0-gvisor`.
- `tests/sandbox` plus the two e2e PR-flow tests under `runsc`: 230 passed in 8 minutes.
- `ddra-serve` started under its unit and listened on 127.0.0.1 only. The report showed a fresh heartbeat. A
  signed `ping` got 202. No signature, or a wrong one, got 401.
- The backup unit wrote a 0600 dump. The restore commands above restored it into `ddra_restored` with all 23
  tables.
- After `systemctl reboot`, Postgres and `ddra-serve` came back by themselves, and both timers were scheduled.
- `systemd-analyze security` rated the unit 2.9 ("OK").

Later the same day, on the same VM, with the real App and the real model (code 25984a6). Record:
[ec2-real-app-2026-12-16.json](../results/live/ec2-real-app-2026-12-16.json).

- The four scratch PRs were older than 72 hours, so the poller started no run, by design. Each was started by hand
  with `ddra-live`, as the `ddra` user with the unit's settings and key, each against its own new database.
- ddra-scratch#5 and ddra-scratch-python#1: a proposal, the owner's `/ddra approve <hash>`, one bot commit each
  (aa5bafd, 7c4d7cf), CI green.
- ddra-scratch#2: a bot commit (0162937) and green CI, but on an approval from 13 Dec. ddra-scratch-python#1 ended
  on a review from 15 Dec. Both are the same bug, fixed by PR #18.
- ddra-scratch#1: ended NEEDS_HUMAN for merge conflicts, with no push.
- Model cost: 13 calls, $0.066.
- `DDRA_SANDBOX_RUNTIME=runsc` was set, but no container was inspected during these runs. The VM, its databases and
  its logs were deleted afterwards. What remains is GitHub's record and the operator's session log.

On AWS EC2, 24 December 2026: `t3.xlarge` (x86, 4 vCPUs, 16 GB), v0.7.0 set up as on this page, the upgrade to v0.8.0 with a
signing key while a run waited for approval, and the way back to v0.7.0 with another run waiting. Both were approved after
the change and pushed, with green CI. A key Anthropic does not know ended a run `model_refused` with an alert. Record:
[upgrade-2026-12-24.json](../results/linux/upgrade-2026-12-24.json).

Not tested with the systemd units on this page: RDS, webhooks behind Caddy, `ddra-setup-app` on a VM, and a run that the
poller started (these were started with `ddra-live`; the service did them). The compose stack did start one by
itself on two EC2 hosts on 20 December 2026, from a webhook through a smee relay
([REMOTE-SANDBOX.md](REMOTE-SANDBOX.md#what-was-tested)). The size advice in step 1 is not measured: the tests ran on 2 vCPUs and
4 GB, one check at a time.
