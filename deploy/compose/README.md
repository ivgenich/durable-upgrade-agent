# The compose stack

`compose.yaml` starts `ddra-serve` (from the service image) and Postgres 19 together. The service applies the
schema migrations when it starts. Pick one profile:

| Profile | Sandbox engine | Docker socket in the service |
|---|---|---|
| `local` | this host's Docker | yes: root on this host |
| `remote` | another host's Docker over mutual TLS ([REMOTE-SANDBOX.md](../../docs/REMOTE-SANDBOX.md)) | no |

The egress proxy is part of every install, but not a compose service: `ddra-serve` starts one per install, with
its own internal network, on the sandbox engine, and removes it afterwards. With `remote`, it runs on the sandbox
host.

## The image

[deploy/image/Dockerfile](../image/Dockerfile): Python 3.14 slim (the version CI and `requires-python` use),
pinned by digest; the project installed from `uv.lock` with `uv sync --locked --no-dev`; the `docker` CLI and
`buildx` copied from the pinned `docker:cli` image; user `ddra` (uid 10100), not root. It holds `ddra-serve`,
`ddra-admin`, `ddra-alert`, `ddra-offhost` and `ddra-live` (not the Mac's `ddra-mac`). No secret and no settings
file is in it. Build it from the repository root:

```sh
sudo docker build -f deploy/image/Dockerfile -t ddra:local .
```

The service listens on 0.0.0.0:8000 inside the container. `compose.yaml` publishes it on the host's 127.0.0.1
only. `/healthz` answers only a loopback `Host` header, which the container's own healthcheck and a `curl` on the
host both send.

Every container of the image runs with a read-only root, no capabilities, `no-new-privileges` and a 256 MB
`/tmp` tmpfs, as uid 10100 except `backup-copy`. Their only writable place is the `ddra-state` volume at
`/var/lib/ddra` (work folder, Docker CLI config, the alert log); `backup-copy` writes the backups volume instead.
The `backup` job (the Postgres image) and `backup-copy` run as root with no capabilities: `backup` owns the
backups volume, and `backup-copy` reads the root 0600 dumps. Postgres drops every capability but the five its
entrypoint needs to set up its data folder and switch to the `postgres` user, with `no-new-privileges`.

**Health.** The container healthcheck is liveness only: `/healthz`'s database, instance-lock and loop checks,
not `sandbox_runtime` (`src/ddra/app/liveness.py`). So a sandbox engine that is down does not hold `up --wait` or
mark a working service unhealthy. The `docker info` behind `sandbox_runtime` runs in the background, at most once
a minute, so a slow engine never holds a `/healthz` request either.

**The sandbox engine down.** With `DDRA_REQUIRE_SANDBOX_RUNTIME` set (the example `ddra.env` sets it), the service
checks the engine at start and once a minute after. An engine that does not answer, or refuses the TLS handshake
(an expired certificate), is an outage, not a wrong setting: the service starts anyway and logs a warning,
`/healthz` is 503 naming it in `sandbox_runtime`, and `ddra-alert` reports it. While it lasts, no new run starts
(no successor run and no start of a run whose workflow never began either). Every delivery waits in the inbox, the
events for runs already going too (a `/ddra reject` comment, a closed PR, a CI result); none is lost, and they are
handled within about a minute of the engine answering again. A run that had already started and needs the sandbox
keeps its own retries (durable sleeps, about half an hour); if the outage lasts longer, it ends `FAILED
docker_unavailable` and its PR needs a new head, a reopen or `ddra-live` (docs/RUNBOOK.md). Without
`DDRA_REQUIRE_SANDBOX_RUNTIME` nothing checks the engine, and new runs start and wait the same way. A missing
docker CLI, a socket the service may not use, or a wrong runtime setting still stops the start, and so do TLS files
that are missing or not readable. If one of those appears while the service runs, the same hold applies until it
is fixed. Docker does not restart an unhealthy container in any case; the service exits by
itself when it loses its instance lock, and `restart: unless-stopped` starts it again.

### The published image

Each `v*` tag builds this image in CI ([image.yml](../../.github/workflows/image.yml)), starting with v0.4.0. It is
built for linux/amd64 and linux/arm64 and pushed to `ghcr.io/ivgenich/durable-upgrade-agent`, tagged with the
version (`0.8.0`) and `sha-<short commit>`. There is no `latest` tag. CI builds a tag only if its commit is on
`main`. From v0.5.0 on it also asks that the tag is the version in `pyproject.toml`, that the release
notes are finished, and that the commit is one of `main` itself, not the head of a pull request, on which CI passed. These checks run in the workflow
file at the tagged commit; the signature does not prove them.

CI signs the image digest with cosign, keyless: the signature is tied to the workflow file and the tag that ran it,
and it is recorded in Sigstore's public Rekor log. No key is kept anywhere. The image index also holds a BuildKit
provenance attestation and an SBOM. They are not signed on their own, but the signed digest covers them, because
the index lists them by digest.

Check the signature before you use the image, then run it by digest, not by tag. A tag can be moved; a digest
cannot. With [cosign](https://docs.sigstore.dev/cosign/system_config/installation/) 3 or later (CI signs with cosign
v3.1.5, in the newer bundle format):

```sh
image=ghcr.io/ivgenich/durable-upgrade-agent
digest=$(docker buildx imagetools inspect "$image:0.8.0" --format '{{json .Manifest}}' | jq -r .digest)
cosign verify "$image@$digest" \
  --certificate-identity https://github.com/ivgenich/durable-upgrade-agent/.github/workflows/image.yml@refs/tags/v0.8.0 \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

`cosign verify` exits non-zero if no valid signature matches. To accept any release tag, use
`--certificate-identity-regexp '^https://github\.com/ivgenich/durable-upgrade-agent/\.github/workflows/image\.yml@refs/tags/v'`
in place of `--certificate-identity`. To read the provenance:
`docker buildx imagetools inspect "$image@$digest" --format '{{json .Provenance}}'`.

Then set `DDRA_IMAGE=ghcr.io/ivgenich/durable-upgrade-agent@sha256:...` (the digest you checked) in
`/etc/ddra/compose.env`, in place of `ddra:local`. Building the image yourself, as above, still works. To move
a running stack to a new image, and back: [UPGRADING.md](../../docs/UPGRADING.md#with-the-published-image-compose).

## Files

Everything secret stays in root-owned files under `/etc/ddra` (`DDRA_ETC`), as in [LINUX.md](../../docs/LINUX.md).
`docker compose` reads them as root. The secrets reach the containers as files under `/run/secrets` (compose
`secrets:`), not as environment variables: the service reads `DDRA_DATABASE_URL_FILE`, `ANTHROPIC_API_KEY_FILE`
and `DDRA_WEBHOOK_SECRET_FILE` at start (`src/ddra/core/secret_files.py`), and Postgres reads
`POSTGRES_PASSWORD_FILE`. So `docker inspect`, which anyone with this host's Docker socket can run, shows paths,
not values.

| File | Owner, mode | Holds | Example |
|---|---|---|---|
| `compose.env` | root 0644 | the profile, where the files are, the image, the port, the socket group, the sandbox host | [env/compose.env.example](env/compose.env.example) |
| `ddra.env` | root 0644 | settings, no secrets | [env/ddra.env.example](env/ddra.env.example) |
| `credentials/github-app.pem` | root, group 10100, 0640 | the App key | |
| `credentials/anthropic-api-key` | root, group 10100, 0640 | the Anthropic API key | |
| `credentials/database-url` | root, group 10100, 0640 | `postgresql://ddra:<password>@postgres:5432/ddra` | |
| `credentials/postgres-password` | root, group 10100, 0640 | the same password, for Postgres and the backup job | |
| `credentials/webhook-secret` | root, group 10100, 0640 | the webhook secret; empty in poll mode | |
| `credentials/attest.key` (optional) | 10100, 0400 | the key that signs approval records (below) | |
| `docker-tls/` (`remote` only) | root, group 10100, 0640 | the client certificate for the sandbox engine | `make-certs.sh` |
| `alert.env` | root 0600 | the alert channel and dead-man URL | [env/alert.env.example](env/alert.env.example) |
| a repo settings file (optional) | root, group 10100, 0640 | step 5's per-repository settings (below) | |

Group 10100 is the containers' group, so they can read these files and cannot change them. No other user or group
on the host should have id 10100. `alert.env` is still an env file: its webhook and dead-man URLs are in the alert
job's container configuration while that job runs (a few seconds every 5 minutes), and `docker inspect` shows
them then.

```sh
sudo install -d -m 0755 /etc/ddra && sudo install -d -o root -g 10100 -m 0750 /etc/ddra/credentials
sudo install -m 0644 deploy/compose/env/compose.env.example /etc/ddra/compose.env
sudo install -m 0644 deploy/compose/env/ddra.env.example /etc/ddra/ddra.env
sudo install -m 0600 deploy/compose/env/alert.env.example /etc/ddra/alert.env
put() { sudo sh -c 'umask 077; f="/etc/ddra/credentials/$1"; cat > "$f" && chown root:10100 "$f" && chmod 0640 "$f"' put "$1"; }
pw=$(openssl rand -hex 24)
printf '%s' "$pw" | put postgres-password
printf 'postgresql://ddra:%s@postgres:5432/ddra' "$pw" | put database-url
unset pw
printf '' | put webhook-secret                    # poll mode; webhook mode: `openssl rand -hex 32`
put anthropic-api-key                             # paste the key, then Enter and Ctrl-D
put github-app.pem < <downloaded App key>.pem     # then delete the download
sudo docker volume create ddra-backups            # once: the backups volume is not part of the project
sudo -e /etc/ddra/ddra.env /etc/ddra/compose.env
```

**Repo settings.** The service needs an allowlist and a daily cap: `DDRA_REPOS` and `DDRA_BUDGET_USD_PER_DAY` in
`ddra.env`. For a push policy, approvers or budgets per repo, use a settings file instead (`DDRA_REPO_SETTINGS`,
[SETTINGS.md](../../docs/SETTINGS.md)). It must be owned by root. Install it as root, group 10100, 0640 (for
example `/etc/ddra/repos.toml`), set `DDRA_REPO_SETTINGS_FILE` to that path in `compose.env`, set
`DDRA_REPO_SETTINGS=/etc/ddra/repos.toml` in `ddra.env`, and leave `DDRA_REPOS` out. Compose mounts it read-only
at `/etc/ddra/repos.toml` in the service container. Unset, `/dev/null` is mounted there and nothing reads it.

**Signed approval records** (optional, [ATTESTATION.md](../../docs/ATTESTATION.md)). The service refuses a key that a group can
read, so this file is owned by uid 10100 itself, unlike the others. Make it with OpenSSL (3.x was used to test this), as root:

```sh
sudo sh -c 'umask 077; cd /etc/ddra/credentials && set -C && openssl genpkey -algorithm ed25519 > attest.key && chown 10100:10100 attest.key && chmod 0400 attest.key'
sudo openssl pkey -in /etc/ddra/credentials/attest.key -pubout > attest.pub      # the public key, to give out
sudo -e /etc/ddra/compose.env      # DDRA_ATTEST_KEY_FILE=/etc/ddra/credentials/attest.key
sudo -e /etc/ddra/ddra.env         # DDRA_ATTEST_KEY_PATH=/run/attest.key
$c up -d --wait --force-recreate ddra-remote
$c exec -T ddra-remote ddra-admin attest export --repo you/repo-one > records.jsonl
```

`set -C` stops the command when the file is there already. With only one of the two settings, either the service does not
start (it finds no key) or it runs and signs nothing. `attest sign` runs with `exec` in the service's container too: the
`admin` job has no key. The image has no git, so run `attest verify --repo-dir` on another machine.

## Start, check, stop

Every command names the profile. Without `--profile`, `up` starts only Postgres.

```sh
c="sudo docker compose --env-file /etc/ddra/compose.env -f deploy/compose/compose.yaml --profile remote"
$c up -d --wait                       # with the local profile: --profile local
curl -s http://127.0.0.1:8000/healthz
$c logs -f ddra-remote
$c down                               # keeps the database; `down -v` deletes it (below)
```

Check the API key and the model, and whether a repo would get runs, before or after the start (use `ddra-local` with that
profile):

```sh
$c run --rm ddra-remote ddra-admin doctor you/repo-one --check-key
```

It runs in a container of its own, with the service's settings and secrets, and starts Postgres if it is down. With
`--check-key` it sends Anthropic one free token count ([OPERATIONS.md](../../docs/OPERATIONS.md#why-does-a-repo-get-no-run)). The `admin`
container cannot do this: it has neither key.

`up --wait` returns when Postgres and the service report healthy. Both restart after a crash or a reboot
(`restart: unless-stopped`). A container you stopped yourself, with `$c stop`, `docker stop` or `docker kill`, is not
started again by Docker: use `$c up -d`. Run one profile at a time: both publish the same port and take the same
instance lock.

`$c stop` ends the service within a few seconds. The runs in flight are not lost: the next start goes on with them
from their recorded steps.

**`down -v` deletes the database.** It removes `ddra-pgdata` (the database) and `ddra-state`. `ddra-exports`
belongs to the `admin` profile: `down -v` with only the service's profile leaves it, and with `--profile admin` added
removes it too. It holds the only copy of what prune deleted, so copy any export file off the host before that. `down -v`
does not remove `ddra-backups`, which is external (created once, above), so the backups survive it (tried: a dump was
still there after `down -v`). Never use `-v` unless you mean to start from an empty database.

**`local`** mounts `/var/run/docker.sock` into the service container and adds the socket's group
(`DOCKER_SOCKET_GID` in `compose.env`: `getent group docker | cut -d: -f3` on Linux, 0 on Docker Desktop). Set
it for this profile. It defaults to 0 so the file stays valid for the `remote` profile and the jobs (compose
reads every service's settings, whatever the profile); on Linux, 0 is the wrong group, and the service then
refuses to start, naming `DOCKER_SOCKET_GID`. The socket is root-equivalent on this host: the service container, which holds the App key and
the API key, can start a container that mounts `/`. The hardening above does not change that. Use gVisor
([LINUX.md](../../docs/LINUX.md#why-gvisor-is-required-here)) or the `remote` profile.

**`remote`** mounts no socket. It sets `DOCKER_HOST` from `DDRA_SANDBOX_DOCKER_HOST`, `DOCKER_TLS_VERIFY=1` and
`DOCKER_CERT_PATH=/run/docker-tls`. The service refuses to start if the host is not `tcp://` with all three
client files. Set up the sandbox host before this ([REMOTE-SANDBOX.md](../../docs/REMOTE-SANDBOX.md#set-it-up)).

## Limits

| What | Limit | Change it with |
|---|---|---|
| memory of the service container | 8 GB | `DDRA_SERVICE_MEMORY` in `compose.env`, for example `12g` |
| processes and threads of the service container | 1024 | `DDRA_SERVICE_PIDS` in `compose.env` |
| log of the service and of Postgres | 5 files of 20 MB each | `x-logging` in `compose.yaml` |

After a change run the `up -d` command from above again; it makes a new container, and the runs go on.

The memory number comes from [OPERATIONS.md](../../docs/OPERATIONS.md#memory-and-size-limits): a run holds its
repository in memory, at most about 1 GiB, and the one check that runs holds up to two copies more. Five active runs
(the default) at that cap need about 7 GiB. Most repositories are far smaller. Raise the limit when you raise
`DDRA_MAX_ACTIVE_RUNS` or `DDRA_MAX_CONCURRENT_CHECKS` and serve large repositories. At the limit the kernel kills a
process in the container; if that is the service, it starts again and the runs go on where they stopped.
`docker stats` shows the use now, and `docker events --filter event=oom` shows such a kill as it happens.

The sandbox containers are not under this limit: they run beside the service with their own (3 GiB plus the work
area each). Postgres has no memory limit on purpose: Postgres killed for memory stops every run. Give the host
memory for all three ([LINUX.md](../../docs/LINUX.md#1-the-vm) starts with 16 GB). The one-shot jobs have no limits
and leave no log behind (`run --rm`).

## Database upkeep

```sh
$c run --rm --no-deps admin ddra-admin prune             # dry run; --apply deletes (docs/OPERATIONS.md, Pruning)
$c stop ddra-remote
$c run --rm --no-deps admin ddra-admin migrate
$c start ddra-remote
```

`ddra-admin` reads the database URL from its secret file, so the password is not on the command line. Prune is
safe while the service runs; migrate is not. With `--apply` it also deletes the trace files of old runs in `ddra-state`.
Prune keeps DBOS workflows (the model turns), audit rows and evidence unless
`--export-audit FILE` is given; in the `admin` container, write that file to the `ddra-exports` volume
(`--export-audit /exports/audit-<date>.jsonl`), then copy it off the host
(`sudo docker run --rm -v ddra_ddra-exports:/e:ro ...`).

`$c run --rm --no-deps admin ddra-admin purge-repo OWNER/NAME` counts what one repository's ended runs left, and
deletes it with `--apply` ([OPERATIONS.md](../../docs/OPERATIONS.md#delete-one-repositorys-data)).

A weekly `prune --apply` timer is shipped but off. Its unit starts a backup and waits for it, and does not prune
if the backup fails. It passes no export, so it deletes only processed webhook_inbox rows the service did not
sweep, and old trace files; no space is freed in the database. Enable it after one dry run:
`sudo cp deploy/compose/systemd/ddra-compose-prune.* /etc/systemd/system/ && sudo systemctl daemon-reload && sudo
systemctl enable --now ddra-compose-prune.timer` (it needs `ddra-compose-backup.service` installed, below).

## Backups

`$c run --rm --no-deps backup` writes one `pg_dump -Fc` file into the `ddra-backups` volume and keeps the newest
14. It uses `pg_dump` from the same Postgres 19 image as the server, so the versions match. The file is written as
`.part` with `umask 077` and renamed when the dump ends; a failed dump leaves no `.part` behind. `ddra-compose-backup.timer` runs
it nightly at 03:15:

```sh
sudo cp deploy/compose/systemd/ddra-compose-backup.* /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl enable --now ddra-compose-backup.timer
```

The alert job reads the same volume: no dump, or a newest dump over 30 hours old, is an alert. The volume is on
this host, so it does not survive the host. Restore: [RUNBOOK.md](../../docs/RUNBOOK.md#backups-and-restore-compose),
which also says how a dump moves between Postgres majors.

### Off-host copies

`ddra-compose-backup.service` runs a second job after `backup`: `backup-copy` (the service image, root without
capabilities, since the dumps are root 0600). It encrypts the newest dump with your key, copies it to an S3 bucket
with the built-in client (AWS S3, Backblaze B2, Cloudflare R2, MinIO), reads it back, compares size and SHA-256,
and writes `offhost-copy.json` into the backups volume. The image has no other copy tool, so
`DDRA_BACKUP_COPY_COMMAND` does not work here. The optional `backup-copy.env` needs Docker Compose 2.24 or later.
The S3 secret is a mounted file, like the other secrets, so `docker inspect` shows a path, not the value. Off until
you set it up:

```sh
sudo install -m 0600 deploy/compose/env/backup-copy.env.example /etc/ddra/backup-copy.env && sudo -e /etc/ddra/backup-copy.env
sudo sh -c 'umask 077; openssl rand -hex 32 > /etc/ddra/credentials/backup-copy.key'   # root 0600
sudo sh -c 'umask 077; cat > /etc/ddra/credentials/backup-s3-secret'   # paste the S3 secret, then Ctrl-D
sudo -e /etc/ddra/compose.env      # DDRA_BACKUP_COPY_KEY=/etc/ddra/credentials/backup-copy.key
                                   # DDRA_BACKUP_S3_SECRET=/etc/ddra/credentials/backup-s3-secret
$c run --rm --no-deps backup-copy  # copies the newest dump now
```

Keep a second copy of the key off this host; without it no copy can be opened. Without `backup-copy.env` the job
only records "no off-host copy configured" and exits 0; the alert job prints that warning each pass and sends
nothing. Once configured, the alert job sends "no off-host backup copy has been made yet" or "last good off-host
backup copy is N h old (limit 36 h)" (`DDRA_BACKUP_COPY_MAX_AGE_H` in `ddra.env`). The service mounts the backups
volume read-only to show the copy's state in `/healthz` (`offhost_backup`, `warnings`) and `/metrics`; as uid 10100
it can read that record but not the root 0600 dumps. Old copies are not deleted: set a lifecycle rule on the
bucket. Why the copy is encrypted and checked, and the bucket rights to give:
[OPERATIONS.md](../../docs/OPERATIONS.md#off-host-backup-copies). Restore from a copy:
[RUNBOOK.md](../../docs/RUNBOOK.md#restore-from-an-off-host-copy).

## Alerts

`ddra-alert check` sends the Mac alert agent's alerts (a stuck run, a model API that refuses the key or
the account, the last 3 runs all failed, spend over 80% of the daily cap, no heartbeat
for 30 minutes, the database not reachable or refusing our settings, a run waiting to start for over 6 hours) and
more: `/healthz` not answering 200, no contact with GitHub for over 2 hours (`DDRA_ALERT_GITHUB_H` in `ddra.env`; the
App key revoked, the App suspended, or GitHub down, while `/healthz` stays 200), no backup in 30 hours (`DDRA_BACKUP_MAX_AGE_H` in `ddra.env`), a configured
off-host copy missing or over 36 hours old, less than 10% free on the volumes' disk, and, with the `remote`
profile, a sandbox TLS certificate that expires within 21 days.
It sends through `DDRA_ALERT_WEBHOOK_URL` (a POST of `{"text": ...}`) and/or `DDRA_ALERT_COMMAND` (the text on
stdin) from `/etc/ddra/alert.env`. The same alert goes out at most every 6 hours; one that could not be sent is
tried again at the next pass. The `alert-local` and `alert-remote` services in `compose.yaml` run one pass;
`alert-remote` also mounts the client certificates and checks their expiry. A systemd timer runs the one that
matches `DDRA_PROFILE` in `compose.env` every 5 minutes:

```sh
sudo cp deploy/compose/systemd/ddra-compose-alert.* /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl enable --now ddra-compose-alert.timer
$c run --rm --no-deps alert-remote ddra-alert test      # one test message through the channel
```

The unit expects the checkout at `/opt/ddra`. A webhook needs nothing on the host. A `mail` command does not work
in the image, which has no mail client.

**Dead-man ping.** An alert job on this host says nothing when this host is down. Set `DDRA_ALERT_HEARTBEAT_URL`
in `alert.env` to a URL outside this host that you choose, which alerts you when its pings stop (a "dead man's
switch" check). Every pass ends with a GET to it; a failed ping makes the pass exit 1. None is built in or chosen
for you. When an alert could not be sent, the pass skips the ping, so the dead-man check fires while the channel
is broken.

## Prometheus

Optional, and no part of this stack: a Prometheus server you run yourself can read `/metrics` over the compose
network. Add the name it uses to `ddra.env`, then recreate the service (`$c up -d --wait`):

```sh
# exact names only, no wildcards; opens /metrics and nothing else
DDRA_METRICS_HOSTS=ddra
```

`ddra` is the service's alias on the project's network, `ddra_default`, whichever profile runs. Join your Prometheus
container to it (`docker network connect ddra_default <your Prometheus container>`) and add the target:

```yaml
scrape_configs:
  - job_name: ddra
    scrape_interval: 15s
    static_configs:
      - targets: ["ddra:8000"]
```

A container on that network can also reach Postgres (with its password) and the service's port, so join only one you
trust. The metrics are listed in [OPERATIONS.md](../../docs/OPERATIONS.md#get-metrics); without the setting the
scrape gets 403.

## What was tested

On a Mac (Docker Desktop 29.9.3), 17 December 2026, with stand-in App values (a generated key, a fake API key),
webhook mode with the catch-up off, so the service made no GitHub or model call:

- The image built (399 MB); it runs as uid 10100 with Python 3.14.11, docker 29.10.2 and buildx, without
  `ddra-mac`.
- With no `--profile`, `up` started only Postgres. The `remote` flow above ran with `compose.env` copied from
  the example as shipped (empty `DOCKER_SOCKET_GID`), except for the paths and the test engine's address.
- `local`: `up -d --wait` came up healthy, the migrations ran, `/healthz` gave 200 on 127.0.0.1 with
  `sandbox_runtime` `ok`. No secret value was in `docker inspect` of the service or Postgres container. The repo
  settings file was mounted read-only. Postgres ran with the five capabilities above and `no-new-privileges`.
- The `backup` job wrote a 0600 dump; the dump was still in the backups volume after `down -v`. `admin ddra-admin
  prune` ran its dry run, and the `admin` container could write to `/exports`. `alert-local` said "nothing due"
  and had no certificate folder.
- `remote`, against the TLS test engine ([REMOTE-SANDBOX.md](../../docs/REMOTE-SANDBOX.md#what-was-tested)):
  healthy, `sandbox_runtime` `ok`. `alert-remote` ran with `DOCKER_CERT_PATH=/run/docker-tls` and the three
  files mounted. With the engine stopped and the service restarted, the service stayed up (0 restarts, container
  healthy), logged "Starting anyway", and `/healthz` gave 503 naming `sandbox_runtime`; with the engine started
  again, `sandbox_runtime` went back to `ok`.
- In an earlier run of the same day: the restore as it was documented then (into `ddra_restored`, with `database-url`
  changed, no renames), and the alert job sending "no backup" and "/healthz did not answer" through a stub command.

On two AWS EC2 hosts (Ubuntu 24.04, arm64), 20 December 2026 (code bf4559d), `remote` profile with gVisor on the
sandbox host ([ec2-two-host-2026-12-20.json](../../results/live/ec2-two-host-2026-12-20.json)): healthy; a repo
settings file mounted from the host loaded; one real repair from proposal to push; the `backup` job and that same
older form of the restore, with the run going on from the restored database; `alert-remote` sent the
certificate-expiry alert (10-day certificates) and, from the alert timer, "/healthz did not answer".

On a Mac, 22 December 2026, the scrape above with Prometheus 3.17.0: three containers on a Docker network of their own
(Postgres, the service's web app with a stub workflow engine, Prometheus), not this compose file. With
`DDRA_METRICS_HOSTS=ddra` the target `ddra:8000` was up and a seeded blocked run showed in
`ddra_gate_findings_total`; a second, unlisted name of the same container got 403, and so did `ddra` without the
setting.

Tried on 23 December 2026, on a Mac with Docker Desktop, with the published arm64 images by digest and no real
GitHub: an install of v0.5.0, the upgrade to v0.6.0, the way back, and the RUNBOOK's restore with the two renames.

On one AWS EC2 host (Ubuntu 24.04, x86), 24 December 2026, `local` profile with gVisor and the published amd64 images: v0.7.0 to
v0.8.0 and back with a run waiting, a real repair pushed, its signed record, the backup, prune and alert units, and a reboot
([record](../../results/live/linux-upgrade-2026-12-24.json)).

Not tested: a way back that needs the restore after a real
migration; webhook mode behind
Caddy (a smee relay was used), the backup and prune timers on a real host (the backup job ran by hand),
`--export-audit` in the compose stack, the `backup-copy` job and the Linux off-host copy unit on a real host (they ran
in a local container only).
