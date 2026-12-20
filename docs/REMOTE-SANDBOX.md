# The sandbox on a separate Docker host

`ddra-serve` can run repository code on another machine's Docker engine. The service host keeps the GitHub App
key, the Anthropic key and the database. The sandbox host runs the install, test and helper containers and the
egress proxy, and holds none of those secrets. The service reaches the sandbox engine over the Docker API with
mutual TLS.

This page says how it works, how to set it up, and what the change does and does not protect.

**What was tested.** On one Mac, with a second Docker engine in a container (Docker in Docker) that the service
could reach only over mutual TLS; then on two AWS EC2 hosts, 20 December 2026
([PLAN-step4-ec2.md](PLAN-step4-ec2.md)).
Details in [What was tested](#what-was-tested).

## The shape

```
service host                                       sandbox host
-------------------------------                    ------------------------------------
ddra-serve (container, uid 10100)    mutual TLS    dockerd on tcp/2376 (tlsverify)
  App key, Anthropic key, DB URL  --------------->   gVisor (runsc) for repo code
  docker CLI + client cert                           install/check/helper containers
Postgres                                             egress proxy + internal network per install
(no Docker socket in the service)                    named volumes (deps, files)
```

- The service sets `DOCKER_HOST=tcp://<sandbox host>:2376`, `DOCKER_TLS_VERIFY=1` and `DOCKER_CERT_PATH` (a
  folder with `ca.pem`, `cert.pem`, `key.pem`). Every sandbox call already goes through the `docker` CLI, which
  reads these variables, so there is no second code path.
- At start, `ddra-serve` refuses a `tcp://` engine without `DOCKER_TLS_VERIFY=1` and all three client files
  (`src/ddra/sandbox/docker_endpoint.py`). A plain TCP Docker API is root on that host for anyone who can reach the
  port.
- If the remote engine does not answer, the run waits it out like any Docker outage (durable sleeps, then
  `FAILED docker_unavailable` after about half an hour). On a Mac, the service does not try to start Docker
  Desktop for a remote engine (`src/ddra/sandbox/docker_host.py`).

## How files move

Nothing reaches a container through a path on the service host. There are no bind mounts in the sandbox code:
every `-v` names a Docker volume, and the volume name is checked against a strict pattern
(`src/ddra/sandbox/docker_runner.py`, `_check_name`). So the same calls work on a local or a remote engine.

| What | Direction | How |
|---|---|---|
| The repository tree (with the agent's edits) | in | a tar built in memory, sent on `docker run -i` stdin, unpacked by a helper container into the deps volume (install) or by the check container into its tmpfs (`src/ddra/sandbox/volumes.py`, `checks.py`, `python_sandbox.py`) |
| The npm reporter files | in | a tar on stdin into a small read-only volume (`volumes.fill_files`) |
| `node_modules` for the agent's `read_file` and `search_code` | out | `tar -c` in a helper container, streamed on stdout, unpacked on the service host with the `data` filter and the 2 GB / 300,000-entry cap (`volumes.export_node_modules`) |
| The install record and the installed `package.json` files | out | read by a helper container and printed on stdout, size-bounded (`install_record.py`) |
| Test output | out | the tail of the container's stdout and stderr (`bounded_capture.py`) |
| The egress proxy's log | out | `docker logs` of the proxy (`egress_proxy.py`) |
| The proxy program | in | passed as a `python -c` argument |
| The Python check images | built there | `docker build -` with the Dockerfile on stdin and no build context (`python_images.py`) |
| Images | pulled there | by digest, by the sandbox host's engine |

The startup sweep (`src/ddra/sandbox/sweep.py`), the `docker info` runtime check
(`DDRA_REQUIRE_SANDBOX_RUNTIME`) and `/healthz`'s `sandbox_runtime` check all ask the engine `DOCKER_HOST` names,
so on a remote setup they list, remove and check resources on the sandbox host.

## The egress proxy

The proxy is not a long-running service. For each install, the service creates an `--internal` macvlan network
and a proxy container on the same engine as the install, and removes both afterwards
(`src/ddra/sandbox/egress_proxy.py`). With a remote engine, both are on the sandbox host. The allowlist is the
same: `registry.npmjs.org` and `registry.yarnpkg.com` for npm and yarn, `pypi.org` and `files.pythonhosted.org`
for Python, port 443 only. The sandbox host needs:

- the `macvlan` kernel module (standard on Ubuntu; Docker in Docker on Docker Desktop had it);
- outbound HTTPS to those registries, and to the image registries (Docker Hub for `node`, `python`, `alpine`;
  `ghcr.io` for the `uv` image the Python check images copy from).

## What the sandbox host can and cannot see

It sees:

- the repository's files at the PR head, with the agent's edits, and everything the install fetched;
- each command line and environment of the containers: `HOME`, the npm or pip settings, the proxy address, and
  for a check the per-check nonce that marks our own reporter lines (it is a marker, not a credential);
- test output, the proxy's request log, and the images.

It does not get:

- the GitHub App key, an installation token or any other GitHub credential. The sandbox containers get only the
  fixed variables above (`docker_runner.FIXED_ENV`, `installers.NPM_ENV`, `python_sandbox.INSTALL_ENV` and
  `CHECK_ENV`, the proxy variables). The tree comes from a tarball the service downloads; it has no `.git` folder
  and no remote URL with a token. This is the same as today on one host: the sandbox never got a token.
- the Anthropic key. The sandbox never calls the model.
- the database URL or any connection to Postgres.

## What this buys

- **A container escape lands on a host with no secrets.** On one Linux host, a kernel bug reached from an install
  script or a test reached the App key, the API key and the database. With a separate host, it reaches the
  sandbox host's Docker engine and whatever that host can reach on the network.
- **The service process no longer holds a Docker socket on its own kernel.** In the compose `remote` profile, no
  socket is mounted into the service container. Before, the service user was in the `docker` group on the key
  host, which is root there.

## What this does not buy

- **The client key is root on the sandbox host.** Whoever holds `key.pem` can start any container there. Keep it
  like the App key: root-only on the service host, readable by the service's user only.
- **The sandbox host decides what the tests say.** Someone who controls it can report green tests, change
  `node_modules`, or change the proxy's log. That host is trusted for the results, as the local engine was. The
  patch itself is the agent's own bytes, held by the service, and a person still approves its hash before any
  push (`approve_first`; `auto` is off).
- **It can be a stepping stone.** A firewall must stop the sandbox host from opening connections to the service
  host. The service connects to the sandbox host, never the other way.
- **The service host still runs Docker in the compose setup.** The compose stack runs the service and Postgres as
  containers, so the service host has a Docker engine, used by root and by `docker compose` only. No repository
  code runs on it. Running the service under systemd without Docker ([LINUX.md](LINUX.md)) is also possible.
- **gVisor is still needed on the sandbox host.** Containers there share that host's kernel with each other and
  with the egress proxy. Set `DDRA_SANDBOX_RUNTIME=runsc` and `DDRA_REQUIRE_SANDBOX_RUNTIME=runsc`; the check asks
  the remote engine.
- **Certificates expire, and cannot be revoked one by one.** `make-certs.sh` makes them valid for 90 days by
  default; `ddra-alert` warns 21 days ahead (on by default with the compose `remote` profile: the
  `alert-remote` job reads the mounted client files). After expiry the engine refuses the service's TLS
  handshake: `/healthz` names it, no new run starts, and a run already started waits, then fails as
  `docker_unavailable`. Docker reads no revocation list for these certificates, so a leaked client key is
  made useless only by a new CA ([RUNBOOK.md](RUNBOOK.md#rotate-the-sandbox-tls-certificates)).

## Known gaps

- **Nothing on the sandbox host refuses a dangerous container.** The client certificate is full Docker API
  access: whoever holds it can start a privileged container, mount `/`, or skip gVisor. No Docker authorization
  plugin is built. `deploy/remote-sandbox/audit-containers.sh` is a check, not a guard. It lists every container,
  running or stopped, and fails on: privileged; host network, PID, IPC, UTS, cgroup or user namespace; added
  capabilities; devices; an `unconfined` security option; a bind mount, a volume whose options bind a host path,
  or a volume of a non-local driver; a runtime other than `runsc`. It reads each field as JSON, so a label such as
  `ddra=x|y` cannot hide a bind mount. The egress proxy may run on runc only when its image, its `ddra=1` and
  `ddra.role=egress-proxy` labels, user, read-only root, dropped capabilities and `no-new-privileges` all match.
  The audit finds the proxy by that role label, not by name. A long run id's name is cut before
  `egress-proxy`. Any client with the certificate can set that label or copy all those settings. The label alone
  passes nothing: the copy must still be a non-root, capability-free, read-only container on runc. Run the audit by
  hand or from a timer on the sandbox host. It was tried against the test engine: each of those settings was
  flagged (the non-local driver was not tried: no such driver was installed), a `ddra=x|y` label with `-v /:/host`
  was flagged, a stand-in proxy with the right settings passed, and one running as root was flagged.
- **The audit cannot catch a lying engine.** It asks the sandbox host's own Docker engine. Someone who controls
  that host can make the engine hide containers or report false settings, so a clean audit does not prove a clean
  host. It catches mistakes and a client that misuses the API; it does not catch a compromised host.
- **The egress proxy runs under runc.** It is attached to the install's internal network after it starts, and
  that step is not tested under gVisor. It runs only our program (standard library Python, hardened like the
  sandbox), but install code connects to it.
## Set it up

1. **Certificates**, on a machine you trust (not the sandbox host):
   `deploy/remote-sandbox/make-certs.sh ./docker-tls DNS:<sandbox host name> IP:<its private address>`.
   Keep `docker-tls/ca/ca-key.pem` offline. Copy `docker-tls/server/*` to the sandbox host and
   `docker-tls/client/*` to the service host.
2. **The sandbox host** (Ubuntu 24.04): Docker Engine and gVisor as in [LINUX.md](LINUX.md), steps 2. Then:

   ```sh
   sudo install -d -m 0700 /etc/docker/tls
   sudo install -m 0644 ca.pem server-cert.pem /etc/docker/tls/
   sudo install -m 0600 server-key.pem /etc/docker/tls/
   sed "s/SANDBOX_PRIVATE_IP/<its private address>/" /opt/ddra/deploy/remote-sandbox/daemon.json \
     | sudo install -m 0644 /dev/stdin /etc/docker/daemon.json
   sudo runsc install        # adds the runsc runtime to daemon.json
   sudo install -D -m 0644 /opt/ddra/deploy/remote-sandbox/docker-tls.conf \
     /etc/systemd/system/docker.service.d/docker-tls.conf
   sudo systemctl daemon-reload && sudo systemctl restart docker
   ```

   `docker-tls.conf` removes the `-H fd://` flag from Docker's unit, because `daemon.json` now lists the
   listeners. `daemon.json` also sets `no-new-privileges` for every container and `icc: false`, so containers on
   Docker's default bridge cannot reach each other (the install network is a separate internal network). The API listens on the private address only, never `0.0.0.0`. Then a host firewall that lets only
   the service host reach it (and SSH from your address):

   ```sh
   sudo ufw default deny incoming && sudo ufw default allow outgoing
   sudo ufw allow from <your address> to any port 22 proto tcp
   sudo ufw allow from <service host private address> to any port 2376 proto tcp
   sudo ufw enable && sudo ufw status verbose
   ```

   `ufw` filters dockerd's own listener (a host process). It does not filter ports Docker publishes for
   containers, and nothing here publishes one. On EC2, also use security groups: 2376 only from the service host's
   group, and nothing from the sandbox host into the service host ([PLAN-step4-ec2.md](PLAN-step4-ec2.md)).
   Neither firewall step was tested here. On the service host, allow nothing in from the sandbox host.
3. **The service host**: the compose stack's `remote` profile ([deploy/compose/README.md](../deploy/compose/README.md)).
   Put the client files in `/etc/ddra/docker-tls/` (owned by root, group 10100, mode 0640) and set
   `DDRA_SANDBOX_DOCKER_HOST=tcp://<sandbox host>:2376` in `/etc/ddra/compose.env`. Check with
   `curl -s http://127.0.0.1:8000/healthz`: `sandbox_runtime` is `ok` only when the remote engine answers and has
   `runsc`.

Use `DOCKER_HOST`. With it empty, the docker CLI uses a Docker context (`DOCKER_CONTEXT`, or the current one in
`~/.docker/config.json`); the service reads that context's endpoint (`docker context inspect`) and applies the same
rules: a `tcp://` context needs all three TLS files and no `skip-tls-verify`. A context on a local socket, such as
Docker Desktop's `desktop-linux`, counts as the local engine.

## SSH instead of TLS

The `docker` CLI also takes `DOCKER_HOST=ssh://user@host`: it runs `ssh user@host docker system dial-stdio` and
speaks the API over that. `ddra-serve` accepts it, and since it only drives the CLI, nothing else changes. The
image does not include an SSH client, so this needs an image with `openssh-client` and a `known_hosts` entry, and
the remote user must be in the `docker` group (root on that host, as with TLS). **Not tested here.** Prefer TLS.

## What was tested

On a Mac (Docker Desktop 29.9.3), 17 December 2026. The remote engine was `docker:29.10.2-dind` in a privileged
container, started by `scripts/remote_sandbox/test_engine.sh` with certificates from `make-certs.sh`, published
on 127.0.0.1:23760 only, and reachable only with the client certificate (`docker info` without it failed). It
sees no file of the Mac but its own server certificate folder, so a run that passed there could not have used a
bind mount of a checkout.

The same suites ran against the Mac's own engine for comparison:

| Suite | Local engine | Remote engine (TLS) |
|---|---|---|
| `tests/e2e/test_pr_flow.py` | 5 passed | 5 passed |
| `tests/sandbox` | 241 passed | 241 passed |


- `tests/e2e/test_pr_flow.py` (fake GitHub, scripted model, real DBOS and Postgres, $0) with `DOCKER_HOST`,
  `DOCKER_TLS_VERIFY` and `DOCKER_CERT_PATH` pointing at it: 5 passed. During that run, the Mac's own engine
  recorded no event for a `ddra=1` resource, and the remote engine recorded 170 `ddra=1` containers.
- `tests/sandbox` (the hostile-network suite, the escape tests, npm, yarn and Python installs and checks, the
  sweep, the egress proxy on its internal macvlan network) against the same engine: 241 passed. In an earlier
  try, seven yarn tests failed there, because the test helper itself bind-mounted a host folder; it now sends its
  fixtures as a tar on stdin too (`tests/sandbox/test_yarn_bypasses.py`).
- The compose `remote` profile with the service in its container, no Docker socket mounted, and the engine on the
  stack's network: `/healthz` 200 with `sandbox_runtime` `ok` (`DDRA_REQUIRE_SANDBOX_RUNTIME=runc`, so the
  runtime check asked the remote engine over TLS). The container ran read-only, as uid 10100, with no
  capabilities. With the engine cut off from the network, `/healthz` went to 503 (`sandbox_runtime`), the
  container stayed healthy (liveness), and `ddra-alert` sent the `/healthz` alert. With `DOCKER_TLS_VERIFY=0` the
  service refused to start, naming the setting.

**The helpers under gVisor.** In a Lima VM (Ubuntu 24.04, arm64, Docker Engine from Docker's apt repository, gVisor `release-20261214.0`,
with this folder's `daemon.json` settings `no-new-privileges` and `icc: false`), 17 December 2026:
`tests/sandbox` and `tests/unit/test_helper_runtime.py` with `DDRA_SANDBOX_RUNTIME=runsc` and a test Postgres,
243 passed, none skipped. A watcher read `docker inspect` of every running container every 0.3 s: the volume
helpers (`alpine`, among them the root ones with CHOWN, DAC_OVERRIDE and FOWNER) and every install and check
container (node and Python images) ran on `runsc`. On `runc`: the egress proxy, and containers the test files
start themselves to set up or inspect fixtures (`test_yarn_bypasses.py`, `test_egress_hostile.py`,
`test_installed_manifests.py`, `test_requirements_parser_vs_pip.py`), not product code.

**Two EC2 hosts, 20 December 2026** ([ec2-two-host-2026-12-20.json](../results/live/ec2-two-host-2026-12-20.json)). A `t4g.medium` service host ran the compose `remote` profile; a
`t4g.large` sandbox host ran Docker 29.10.2 with gVisor `release-20261214.0`, the TLS listener on its private
address, this folder's `daemon.json`, `ufw` and security groups as above, and its metadata endpoint off.
- `/healthz` 200 with `sandbox_runtime` `ok` under `DDRA_REQUIRE_SANDBOX_RUNTIME=runsc`.
- `tests/e2e/test_pr_flow.py` and `tests/sandbox` from the service host against the sandbox engine with
  `DDRA_SANDBOX_RUNTIME=runsc`: 251 passed. The service host's own engine recorded no `ddra=1` event.
- `audit-containers.sh` every 20 seconds: install, check and helper containers on `runsc`. It also flagged every
  egress proxy of a real run, because it found the proxy by its name and a long run id's name is cut before
  `egress-proxy`. Fixed in PR #63 (a role label); with that code, `test_pr_flow` again had no finding.
- From the sandbox host, ports 22, 8000 and 5432 on the service host timed out.
- One real repair through the stack (the real App and model, one scratch PR). The sandbox engine was stopped
  before the approval: the approval waited in the inbox, nothing was pushed, and the push came 35 seconds after
  the engine was back.

Not tested: latency under load, SSH, certificate rotation.
