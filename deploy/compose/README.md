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

[deploy/image/Dockerfile](../image/Dockerfile): Python 3.15 slim, pinned by digest; the project installed from
`uv.lock` with `uv sync --frozen --no-dev`; the `docker` CLI and `buildx` copied from the pinned `docker:cli`
image; user `ddra` (uid 10100), not root. It holds `ddra-serve`, `ddra-admin`, `ddra-alert` and `ddra-mac`. No
secret and no settings file is in it. Build it from the repository root:

```sh
sudo docker build -f deploy/image/Dockerfile -t ddra:local .
```

The service listens on 0.0.0.0:8000 inside the container. `compose.yaml` publishes it on the host's 127.0.0.1
only. `/healthz` answers only a loopback `Host` header, which the container's own healthcheck and a `curl` on the
host both send.

Every container of the image runs as uid 10100 with a read-only root, no capabilities, `no-new-privileges` and a
256 MB `/tmp` tmpfs. Its only writable place is the `ddra-state` volume at `/var/lib/ddra` (work folder, Docker
CLI config, the alert log). The `backup` job runs as root with no capabilities, so it can write the backups volume
it owns.

**Health.** The container healthcheck is liveness only: `/healthz`'s database, instance-lock and loop checks,
not `sandbox_runtime` (`src/ddra/app/liveness.py`). So a sandbox engine that is down does not hold `up --wait` or
mark a working service unhealthy; the service waits that outage out itself, and `ddra-alert` reports it from the
full `/healthz`. Docker does not restart an unhealthy container in any case; the service exits by itself when it
loses its instance lock, and `restart: unless-stopped` starts it again.

## Files

Everything secret stays in root-only files under `/etc/ddra` (`DDRA_ETC`), as in [LINUX.md](../../docs/LINUX.md).
`docker compose` reads them as root.

| File | Mode | Holds | Example |
|---|---|---|---|
| `compose.env` | root 0644 | where the files are, the image, the port, the socket group, the sandbox host | [env/compose.env.example](env/compose.env.example) |
| `ddra.env` | root 0644 | settings, no secrets | [env/ddra.env.example](env/ddra.env.example) |
| `postgres.env` | root 0600 | `POSTGRES_PASSWORD` | [postgres.env.example](../linux/postgres/postgres.env.example) |
| `db.env` | root 0600 | `DDRA_DATABASE_URL`, host `postgres` | [env/db.env.example](env/db.env.example) |
| `secrets.env` | root 0600 | `ANTHROPIC_API_KEY`; `DDRA_WEBHOOK_SECRET` in webhook mode | [secrets.env.example](../linux/env/secrets.env.example) |
| `credentials/github-app.pem` | uid 10100, 0400 | the App key, mounted at `/run/secrets/github-app.pem` | |
| `docker-tls/` (`remote` only) | `key.pem` uid 10100, 0400 | the client certificate for the sandbox engine | `make-certs.sh` |
| `alert.env` | root 0600 | the alert channel | [env/alert.env.example](env/alert.env.example) |

The App key and the client key are bind mounts, so the container's user (uid 10100) must be able to read them:
`sudo chown 10100 /etc/ddra/credentials/github-app.pem && sudo chmod 0400 /etc/ddra/credentials/github-app.pem`,
and the same for `/etc/ddra/docker-tls/key.pem`. No other user on the host should be uid 10100.

```sh
sudo install -d -m 0755 /etc/ddra && sudo install -d -m 0700 /etc/ddra/credentials
sudo install -m 0644 deploy/compose/env/compose.env.example /etc/ddra/compose.env
sudo install -m 0644 deploy/compose/env/ddra.env.example /etc/ddra/ddra.env
sudo install -m 0600 deploy/linux/env/secrets.env.example /etc/ddra/secrets.env
sudo install -m 0600 deploy/compose/env/alert.env.example /etc/ddra/alert.env
pw=$(openssl rand -hex 24)
printf 'POSTGRES_PASSWORD=%s\n' "$pw" | sudo install -m 0600 /dev/stdin /etc/ddra/postgres.env
printf 'DDRA_DATABASE_URL=postgresql://ddra:%s@postgres:5432/ddra\n' "$pw" | sudo install -m 0600 /dev/stdin /etc/ddra/db.env
unset pw
sudo -e /etc/ddra/ddra.env /etc/ddra/secrets.env /etc/ddra/compose.env
```

## Start, check, stop

```sh
c="sudo docker compose --env-file /etc/ddra/compose.env -f deploy/compose/compose.yaml"
$c --profile remote up -d --wait      # or --profile local
curl -s http://127.0.0.1:8000/healthz
$c --profile remote logs -f ddra-remote
$c --profile remote down              # keeps the database volume; `down -v` deletes it
```

`up --wait` returns when Postgres and the service report healthy. Both restart after a crash or a reboot
(`restart: unless-stopped`). Run one profile at a time: both publish the same port and take the same instance
lock.

**`local`** mounts `/var/run/docker.sock` into the service container and adds the socket's group
(`DOCKER_SOCKET_GID`: 0 on Docker Desktop, `getent group docker | cut -d: -f3` on Linux). The socket is
root-equivalent on this host: the service container, which holds the App key and the API key, can start a
container that mounts `/`. The hardening above does not change that. Use gVisor
([LINUX.md](../../docs/LINUX.md#why-gvisor-is-required-here)) or the `remote` profile.

**`remote`** mounts no socket. It sets `DOCKER_HOST` from `DDRA_SANDBOX_DOCKER_HOST`, `DOCKER_TLS_VERIFY=1` and
`DOCKER_CERT_PATH=/run/docker-tls`. The service refuses to start if the host is not `tcp://` with all three
client files. Set up the sandbox host before this ([REMOTE-SANDBOX.md](../../docs/REMOTE-SANDBOX.md#set-it-up)).

## Database upkeep

```sh
$c run --rm admin ddra-admin prune                       # dry run; --apply deletes (docs/OPERATIONS.md, Pruning)
$c --profile remote stop ddra-remote
$c run --rm admin ddra-admin migrate
$c --profile remote start ddra-remote
```

`ddra-admin` reads `DDRA_DATABASE_URL` from `db.env`, so the password is not on the command line. Prune is safe
while the service runs; migrate is not. A weekly `prune --apply` timer is shipped but off: enable it after one dry
run and a backup, with `sudo cp deploy/compose/systemd/ddra-compose-prune.* /etc/systemd/system/ && sudo systemctl
daemon-reload && sudo systemctl enable --now ddra-compose-prune.timer`.

## Backups

`$c run --rm backup` writes one `pg_dump -Fc` file into the `ddra-backups` volume and keeps the newest 14. It uses
`pg_dump` from the same Postgres 19 image as the server, so the versions match. `ddra-compose-backup.timer` runs
it nightly at 03:15:

```sh
sudo cp deploy/compose/systemd/ddra-compose-backup.* /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl enable --now ddra-compose-backup.timer
```

The alert job reads the same volume: no dump, or a newest dump over 30 hours old, is an alert. The volume is on
this host, so it does not survive the host. Copy the files off it yourself, for example
`sudo docker run --rm -v ddra_ddra-backups:/b:ro <image with your copy tool> ...` to object storage; no copy is
built in. Restore: [RUNBOOK.md](../../docs/RUNBOOK.md#backups-and-restore-compose), which also says how a dump
moves between Postgres majors.

## Alerts

`ddra-alert check` sends the Mac alert agent's alerts (a stuck run, spend over 80% of the daily cap, no heartbeat
for 30 minutes, the database not reachable or refusing our settings) and more: `/healthz` not answering 200, no
backup in 30 hours, less than 10% free on the volumes' disk, and (with `DDRA_ALERT_CERT_PATH=/run/docker-tls` in
`compose.env`) a sandbox TLS certificate that expires within 21 days.
It sends through `DDRA_ALERT_WEBHOOK_URL` (a POST of `{"text": ...}`) and/or `DDRA_ALERT_COMMAND` (the text on
stdin) from `/etc/ddra/alert.env`. The same alert goes out at most every 6 hours; one that could not be sent is
tried again at the next pass. The `alert` service in `compose.yaml` runs one pass; a systemd timer runs it every
5 minutes:

```sh
sudo cp deploy/compose/systemd/ddra-compose-alert.* /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl enable --now ddra-compose-alert.timer
$c run --rm alert ddra-alert test      # one test message through the channel
```

The unit expects the checkout at `/opt/ddra`. A webhook needs nothing on the host. A `mail` command does not work
in the image, which has no mail client.

**Dead-man ping.** An alert job on this host says nothing when this host is down. Set `DDRA_ALERT_HEARTBEAT_URL`
in `alert.env` to a URL outside this host that you choose, which alerts you when its pings stop (a "dead man's
switch" check). Every pass ends with a GET to it; a failed ping makes the pass exit 1. None is built in or chosen
for you.

## What was tested

On a Mac (Docker Desktop 29.9.3), 17 December 2026, with stand-in App values (a generated key, a fake API key),
webhook mode with the catch-up off, so the service made no GitHub or model call:

- The image built; it runs as uid 10100 with Python 3.15.3, docker 29.10.2 and buildx. Size in the ROADMAP entry.
- `local`: `up -d --wait` came up healthy, the migrations ran, `/healthz` gave 200 on 127.0.0.1. The alert job
  sent a test message through a stub command, said "nothing due" while the service ran, and sent "/healthz did
  not answer" once the service was stopped.
- `remote`: see [REMOTE-SANDBOX.md](../../docs/REMOTE-SANDBOX.md#what-was-tested).
- The hardened containers (read-only, uid 10100, no capabilities) came up healthy in both profiles. The `backup`
  job wrote a dump; the documented restore put it into `ddra_restored`; the alert job then said "nothing due",
  and before the backup it sent "no backup". `admin ddra-admin prune` ran its dry run.

Not tested: a Linux host, gVisor with the compose stack, webhook mode behind Caddy, the systemd alert timer on a
real host (the units pass `systemd-analyze verify`), backups from the stack.
