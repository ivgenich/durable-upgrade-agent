# Operations

Two things are here. The setup for one person on one Mac: the service runs on your own Mac, for your own repos, at no
hosting cost, with no public URL. And the parts that hold on any host: schema migrations, pruning, the status check,
health and metrics, and the [settings](#settings-the-github-app-and-run-behaviour-any-host).

For what to do when something breaks, see [RUNBOOK.md](RUNBOOK.md). To install it on a Linux server (systemd, gVisor,
no Keychain), see [LINUX.md](LINUX.md).

## What runs

| Piece | How it runs | Always on? |
|---|---|---|
| `ddra-serve` | launchd agent `com.ddra.serve`. Restarts after a crash, at most once a minute; stops after 5 failed starts, or 5 hard exits while running, within 30 minutes. | Yes |
| Postgres 17 | Homebrew, `brew services`. On macOS itself, not in Docker. | Yes (about 50 MB idle) |
| Docker Desktop | Started by the service when a run needs a check (`open -a Docker`). | No. You may quit it. |
| Nightly backup | launchd agent `com.ddra.backup`, 03:15; then the off-host copy, if set. | Runs and exits |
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
   `DDRA_REPOS` is the allowlist: a repo not listed gets no run. For a push policy or a daily budget per repo or per
   account, use a settings file instead (`DDRA_REPO_SETTINGS`, [SETTINGS.md](SETTINGS.md)).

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

8. **Check the key and the model**, for one of your repos: `uv run ddra-admin doctor you/repo-one --check-key`. It also
   says whether the repo would get runs ([below](#why-does-a-repo-get-no-run)).

## Start, stop, restart

- Stop everything: `uv run ddra-mac uninstall`. It unloads the agents and removes their plists.
- Start again: `uv run ddra-mac install`.
- Restart only the service: `launchctl kickstart -k gui/$(id -u)/com.ddra.serve`.
- State: `uv run ddra-mac status` shows each agent and the service heartbeat.

A run survives a restart. The service resumes it where it stopped.

Restarts are counted. Each start of the service counts once for every run in flight, and the count never goes back.
A run survives 200 starts. Its repair round, the minutes in which the model is called, survives 20: a crash in the
middle of a model call pays for that call again, so a service that keeps crashing must stop paying. One start past
its limit a run ends `FAILED` with `workflow_max_recovery_attempts_exceeded`, and its PR is told. Bring it back with
`ddra-admin runs retry --include-crashed` ([Retrying runs after an outage](#retrying-runs-after-an-outage)). A run
that had started its push ends `NEEDS_HUMAN` instead (`internal_error_after_push` or
`internal_error_during_publish`) and is not retried: its commit stays on the PR. A run lives at most about 22 days,
so 200 allows about 9 restarts a day. Up to v0.6.0 the limit of a run was 20 too, so a run that only waited for an
approval ended at the 22nd start of the service.

At start the service waits for Postgres while it is only down, logging "waiting for Postgres"; a configuration
error (wrong password, missing database or role) fails at once and counts toward the crash guard. A wrong port in
`DDRA_DATABASE_URL` looks the same as a stopped Postgres (connection refused), so the service waits instead of
failing; only the "database not reachable" alert reports it. Exits while running are counted too. A hard exit (a
lost executor slot, or a database gone for 120 s inside a step) ends the whole process: every workflow in flight
stops at once and is replayed after the restart. 5 hard exits within 30 minutes stop the service until you run
`uv run ddra-mac install`; the log says "had to exit 5 times within 30 min".

A start that fails for something you can fix (a bad or missing setting, a wrong database password, another instance
running) is logged as one line that names the setting. Its value is not shown, except a `DDRA_REPOS` entry that is not
owner/name. The exit code is 1 when the settings are refused and 3 when the start-up fails after that. A traceback means a bug or something this list does not know.
`ddra-serve --version` prints the version; every other command has the flag too.

## Catch-up after sleep

At start the service polls once at once. It lists, page by page, the open PRs and, for each PR with a run in
flight, its comments (since the run began), its reviews and the CI results on our commits. The inbox drops what it
has already seen. So nothing that happened to a run's PR while the Mac slept or was off is lost; it is only
handled later. New bump PRs opened meanwhile are started too, within the age limit below.

In webhook mode the service runs the same poller over the allowed repos (`DDRA_REPOS` or the settings file,
[SETTINGS.md](SETTINGS.md)) at start and every `DDRA_WEBHOOK_CATCH_UP_S` seconds (default 900; 0 turns it off, any
other value must be at least 60), so a lost `opened` or `synchronize` delivery still starts its run. A head
delivered both ways starts one run. Against the real App (16 Dec 2026,
[`results/live/webhook-catchup-2026-12-16.json`](../results/live/webhook-catchup-2026-12-16.json)) a lost comment
on a PR with a run in flight was caught up by the next pass; a lost `opened` or `synchronize` is tested on the fake
GitHub only.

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
`uv run ddra-live owner/repo <pr>` ([RUNBOOK.md](RUNBOOK.md#start-a-run-by-hand-with-ddra-live)).

Limits of poll mode:

- Reopening a PR on the same head does not start a new run. Webhook mode treats `reopened` as a new start; a
  poller cannot see a reopen. Use `uv run ddra-live owner/repo <pr>` for that ([RUNBOOK.md](RUNBOOK.md#start-a-run-by-hand-with-ddra-live)), or wait for a new head.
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

## Memory and size limits

The service keeps each run's repository in its own memory. Plan host memory with these numbers:

- **Checkout.** GitHub's tarball is read into memory (at most 200 MiB compressed), then unpacked to disk: at most
  1 GiB and 50,000 files (`src/ddra/github/checkout.py`). A bigger repository is refused.
- **The tree.** Every file of the checkout (without `.git` and `node_modules`) is then read into memory, and stays
  there while the run works on it (`src/ddra/sandbox/canonical_tree.py`). Near the cap that is about 1 GiB per run in flight.
- **Each check and install.** The tree is packed into a tar in memory and sent to the container
  (`src/ddra/sandbox/volumes.py`). For a short time that is one or two more copies of the tree, so a 1 GiB
  repository can need 2 to 3 GiB of service memory during a check.
- **Inside Docker.** A check container may use 3 GiB plus its work area (`DDRA_CHECK_WORK_BYTES`, default 2 GiB).
  `DDRA_MAX_CONCURRENT_CHECKS` (default 1) limits how many run at once. It does not limit trees held by runs
  that are waiting. `DDRA_MAX_ACTIVE_RUNS` (below) limits how many runs hold a tree while they work.
- **Webhooks.** A body over 5 MiB is refused. The signature is checked before any database access, and a signed
  delivery opens one connection with a 10 s connect timeout. There is no rate limit: put a reverse proxy with
  limits in front if the endpoint is public.

This is a design limit, not a bug: there is no streaming of large repositories. Most dependency PRs are on
repositories far below these caps.

### Load limits

Three settings bound the work in flight. A burst test (50 PRs at once, PR #68, `docs/RESULTS-burst-1.md`) found
why each is needed.

| Setting | Default | What it limits |
|---|---|---|
| `DDRA_MAX_ACTIVE_RUNS` | 5 per check slot (5 with the default 1 slot) | PR runs doing work at once: from the start of the run to its proposal (or its end) |
| `DDRA_MAX_CONCURRENT_CHECKS` | 1 | Check containers at once (memory: 3 GiB plus the work area each) |
| `DDRA_MAX_CONCURRENT_INSTALLS` | 4 | Installs at once. Each install makes its own Docker network and egress proxy |

- **Active runs.** A delivery that makes a run makes it *waiting*: the run row exists, its workflow does not. Each
  drain pass (every 5 s, and at once on a new delivery) starts the oldest waiting runs while fewer than the limit
  do work. A run counts while it is in `RECEIVED`, `PREFLIGHT`, `REPAIRING` or `VERIFYING`. A run waiting for
  approval, CI or a review does not count, so hours of waiting hold no place.
  Without a limit every run starts at once and shares the check slot, so they all finish together: in the burst
  test no proposal came for about 2 minutes, and most came after 4 to 5. With the limit the earliest runs finish
  early. The 5 is a starting point, not a measured best: with 10 runs on one slot every proposal came within 24 s.
  With real model calls a run spends more time off the slot, so a higher number may keep the slot busier.
- **Order and fairness.** Waiting runs start in the order they were made, whatever their repo. A repo that opens
  50 PRs at once fills the queue ahead of a later PR of another repo. That later PR waits about as long as it
  would have without a limit (then all 51 shared the slot and ended together). There is no per-repo share.
- **A daily cap with no room holds new runs.** The same pass leaves a run waiting while a daily cap that applies to it
  (all runs, its account, its repo) has less room than a whole run is expected to need. The run
  starts by itself in the pass that finds room, as spend leaves the 24-hour window or after you raise the cap and
  restart. It takes no place, so runs behind it whose caps have room start before it; it keeps its own place in the
  order. Its PR shows what any waiting run shows: nothing, or "Waiting to start" with `DDRA_STATUS_CHECK=true`. When it
  starts it reads the PR then, so a PR that was closed or moved on meanwhile ends or restarts the run as usual
  (`src/ddra/storage/cap_room.py`).
  - The room a run waits for is 2.5 times what one model call reserves, or all of a smaller cap. Each run at work counts
    for what it may still need. So runs started together do not count the same room, and near the cap fewer runs work
    at once than `DDRA_MAX_ACTIVE_RUNS` allows.
  - The room is a forecast; the check before each call is the real limit. A run that started and then meets a cap ends
    `NEEDS_HUMAN daily_cap` with a hand-over comment. `ddra-admin runs retry` can restart it.
  - A cap smaller than one call holds nothing, because waiting would never end. Runs under it start and end
    `daily_cap`. `ddra-serve` logs an error for such a cap at its start, and `ddra-admin doctor` fails on it.
  - An account cap holds a run only when a run of the same repo or owner spent something in the last 24 hours: a run
    that has not started has no account recorded. Otherwise the check before its call applies.
  - Every waiting run is held, also one that would need no model call: whether it does is known only after its tests.
    Its PR gets its answer when the run starts.
  - A small cap can be filled by one run at work that does not get on, for example during a GitHub outage: the others
    wait until it moves or ends.
  - Not held: successor runs and `ddra-live` runs (next point).
  - To see them: `ddra-mac report` ("held by a daily cap"), `ddra-admin doctor owner/repo`, `ddra_runs_held_by_cap` on
    `/metrics`, and one log line for each run when a cap begins to hold it.
- **What does not wait.** A successor run (a PR's head moved and the run ended `SUPERSEDED`) and a `ddra-live`
  run start at once. They count against the limit but are not held back by it. When `ddra-live` picks up a run
  that `ddra-serve` made and that still waits, it marks the run not waiting first (an `admitted` audit event with
  `"by": "ddra-live"`), so it counts from then on and no admission pass picks it again. Successors can be many: if
  Dependabot rebases 30 PRs whose runs wait for approval, each of the 30 runs ends `SUPERSEDED` and starts its
  successor at once, so 30 runs do work together, whatever the limit. Routing successors through the admission
  needs a workflow version change (ROADMAP). One case does wait: while the sandbox engine is down, a superseded
  run makes no successor. The drainer's reaper makes it once the engine answers, if that is within 24 hours of the
  supersede; after that no successor is made, and a new commit or `ddra-admin`/`ddra-live` starts a run (RUNBOOK,
  "The sandbox engine is down").
- **A run from `ddra-admin runs retry` waits** like a run from the inbox, and is admitted in its turn
  ([Retrying runs after an outage](#retrying-runs-after-an-outage)).
- **Install slots are per process.** `ddra-serve` and a `ddra-live` run on the same host each have their own
  `DDRA_MAX_CONCURRENT_INSTALLS`, so together they can hold 8 install networks at the default.
- **A repo taken off the list.** A run admitted but not started yet (a crash between the two) whose repo is no
  longer allowed is put back to waiting by the resume pass, so it holds no place. It starts if the repo is listed
  again. One case is not covered: a `ddra-live` run on a repo the service does not list, against the same
  database, can be marked waiting in the moment before its workflow starts. It still runs, but is not counted as
  working until it ends.
- **Crash and restart.** The waiting state is a column of the run row (`repair_runs.waiting`, migration 0003).
  The admission marks runs not waiting and commits before it starts their workflows. A crash in between leaves
  runs that are not waiting and have no workflow; the resume pass starts them. Waiting runs keep their order across
  a restart. `tests/faults/test_admission_kill.py` kills the process at both points.
- **Installs.** An install holds an install slot from before its network is made until the network is removed.
  Docker's default address pools hold about 30 networks for the whole host. With no install limit, the burst test
  at 4 check slots ran out of them, and two runs ended `FAILED`. Installs do not take a check slot: an install
  waits on the registry and a check on CPU and memory, so one of each may overlap.
- **A used-up address pool.** If Docker still cannot make an install's network (`all predefined address pools
  have been fully subnetted`, for example because other containers hold networks), the run waits and tries again,
  for about half an hour, as for Docker being down. Then it ends `FAILED docker_unavailable`. The failed attempt's
  proxy and network are removed before the wait.
- `/metrics` shows `ddra_runs_waiting`, `ddra_install_slots_in_use` and `ddra_install_slots`.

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

On a Linux host there is no such VM, so gVisor is required there: see [LINUX.md](LINUX.md#why-gvisor-is-required-here),
which also sets `DDRA_REQUIRE_SANDBOX_RUNTIME=runsc` so the service refuses to start without it.

Sources: [gVisor install](https://gvisor.dev/docs/user_guide/install),
[Docker: alternative runtimes](https://docs.docker.com/engine/daemon/alternative-runtimes/),
[Using gVisor in Docker Desktop](https://dev.to/rimelek/using-gvisors-container-runtime-in-docker-desktop-374m).

## Upgrade

**Before upgrading to `ddra-11`** (the per-repository settings release, [SETTINGS.md](SETTINGS.md)):

- [ ] `DDRA_BUDGET_USD_PER_DAY` is set. The service does not start without it.
- [ ] A repo list is set: `DDRA_REPOS`, or `DDRA_REPO_SETTINGS` (a file, owned as SETTINGS.md says; on one Mac,
      with `DDRA_REPO_SETTINGS_SELF_OWNED=true`). The service does not start without one, in webhook mode too.
- [ ] No run is waiting on a push you want to keep. `ddra-11` is a new workflow version: every run still in flight
      under `ddra-10` ends `FAILED workflow_version_retired`, including runs waiting for your approval. Each
      such PR gets the drainer's notice (step 2 below): its proposal is edited to say so, or it gets a hand-over.
- [ ] Approval comments: an edited or hidden approval no longer counts. Post a new one.
- [ ] If you list approvers in the settings file, each is `{ login = "...", id = ... }` (the numeric user id:
      `gh api users/<login> --jq .id`).
- [ ] A budget per account is `[accounts.<id>]`, keyed by the id of the user or organization that installed the
      App (`gh api users/<login> --jq .id`), not the installation id: a reinstall keeps the same cap.

**The load limits (migration 0003, still `ddra-11`):** no workflow version change, so runs in flight resume. The
migration adds `repair_runs.waiting`; every run from before it is not waiting and starts or resumes as before. New
runs from the inbox wait for `DDRA_MAX_ACTIVE_RUNS` (see "Load limits"). Going back to code from before
migration 0003 on a database that has waiting runs starts the whole queue at once: the older code starts every
run that has no workflow. Before going back, let the queue drain (`ddra_runs_waiting` at 0).

**One active run per PR, in any letter case (migration 0004, still `ddra-11`):** runs in flight resume. The
one-active-run index and the run lookups by repo ignore case, so a repo renamed only in case (`Acme/Widget` to
`acme/widget`) keeps one active run per pull request. Run ids keep the spelling they were made with. The migration
also indexes `audit_events` by run. It holds `repair_runs` locked until it ends and blocks writes to
`audit_events` while it builds, so run it with the service stopped. It stops, and changes nothing, if a pull
request already has two active runs that differ only by case. Steps and timing:
[UPGRADING.md](UPGRADING.md#from-v030-to-v040).

1. Look at what is in flight: `uv run ddra-mac report`.
2. Read the diff of `APPLICATION_VERSION` in `src/ddra/workflows/dbos_setup.py`.
   - Same version: upgrade at any time. Runs resume after the restart.
   - New version: every run still in flight ends `FAILED workflow_version_retired`, including runs waiting for
     your approval. So drain first: approve or reject what is waiting, and wait until `runs in flight` is
     `none`. Or accept the loss and nudge those PRs afterwards.
   - What maintainers see on each PR whose run was ended: if the run had posted a proposal, that comment is
     edited. On top it says the run ended (`FAILED`, reason `workflow_version_retired`), that ddra was upgraded
     and the new version cannot continue the run, that nothing was pushed, and that `/ddra approve` and
     `/ddra reject` replies are no longer read. The next step it gives: push a new commit, or close and reopen
     the PR, to get a new run. A run with no proposal yet gets one hand-over comment with the same lines, if it
     had started the repair and had not started a push. Nothing is posted twice. If GitHub is down, the edit or
     post is tried again for about half an hour, then by a new notice workflow, up to 12 of them within 7 days.
     So a GitHub outage longer than about 5.4 hours (12 tries of about 27 minutes) uses them all up: the
     notice's ledger row ends `NEEDS_HUMAN`, the log has an error line, and the PR gets nothing. A notice not
     settled after 7 days ends the same way. A locked PR or a deleted comment is skipped, with a warning
     in the log. The same notice follows every run the drainer ends: a dead, cancelled or stalled workflow.
3. `git pull && uv sync`.
4. `launchctl kickstart -k gui/$(id -u)/com.ddra.serve`.
5. `uv run ddra-mac status`. The heartbeat should be under a minute old and show the new version.

Since the per-repository settings, webhook mode serves only listed repos; before, it served every repo the App
could see.

Schema migrations run by themselves at the restart (below). Take a backup before an upgrade: restoring it is the
only way back. A release with numbered migrations refuses a database that a newer release migrated. Releases up
to and including `fb7cdc5` have no migrations: they run their old `schema.sql` at every start and do not refuse.
They are not a safe way back past this release either; restore the backup instead.

If the templates changed, run `uv run ddra-mac install` again instead of step 4.

## Backups

- `com.ddra.backup` runs `ddra-mac backup` every night at 03:15. If the Mac sleeps then, launchd runs it when
  it wakes.
- Each backup is `pg_dump -Fc` of the whole database: runs, the ledger of GitHub writes, spend and the DBOS
  workflow state. Files go to `~/Library/Application Support/ddra/backups/ddra-<UTC time>.dump`, mode 0600.
  The newest 14 are kept.
- The password, if any, is passed in `PGPASSWORD`, never on the command line.
- For a copy off this Mac, set up the off-host copy below.
- Restore: see [RUNBOOK.md](RUNBOOK.md#restore-from-backup).

### Off-host backup copies

The dumps above live on this Mac. If the Mac is lost, they are lost with it. With `DDRA_BACKUP_COPY_TO` set, each
`ddra-mac backup` also does this with the new dump (`src/ddra/offhost/`):

1. Encrypts it with your key (AES-256-GCM).
2. Copies it to the destination as `ddra-<UTC time>.dump.enc`.
3. Downloads it again and compares the size and SHA-256 with what it sent.
4. Writes the result to `offhost-copy.json` in the backups folder: when the last good copy was made, which dump,
   its size and SHA-256, and the last failure.

It is off by default. Then `ddra-mac status` and the backup log say "no off-host copy configured". That is a
warning: no alert is sent for it. After you set it up, `status` still says "not configured" until the next backup
runs (or `ddra-offhost copy`), because the record is written by the backup. A failed copy makes `ddra-mac backup`
exit 1; the local dump is kept. `ddra-offhost copy` copies the newest dump again by hand.

Two cases do not read as "not configured". A record that is there but cannot be read or is not a JSON object is
an alert, "off-host copy record unreadable", so a broken record cannot turn the stale-copy alert off. And when
copies were configured before but a backup runs without `DDRA_BACKUP_COPY_TO` (on Linux, a missing
`backup-copy.env`), the warning says so instead: "off-host copies were configured before and are not now". It
names the record's full path, and stays until a copy runs again, or you delete that file if you turned copies off
on purpose.

Each transfer (upload, read-back, download) is stopped after 30 minutes in total once it is connected, whatever the
server or tool does. For the built-in S3 client a timer shuts the connection down at the deadline: it covers the
body and the answer's headers and body. The TCP connect and the TLS handshake are each limited by the client's
60-second connect timeout; the name lookup has no limit of ours. For the command hook, the tool is stopped.
A download has a size limit: the read-back the size sent, `fetch` 16 GiB. The built-in S3 client stops a download
that goes past it. A copy command is not stopped for size: when the tool ends, the file is checked, and a file over
the limit is deleted and refused. Only the 30-minute stop limits what the tool writes before that. The Linux
units allow 2 hours for the dump and its copy. launchd has no such limit; it does not start the next night's backup
while one is still running, and the 30-minute limits end a stuck copy.

**Settings** (in `~/.config/ddra/ddra.env`):

| Setting | What |
|---|---|
| `DDRA_BACKUP_COPY_TO` | Where. `s3://bucket/prefix` for the built-in S3 client, or a destination your copy command understands. Blank: off. |
| `DDRA_BACKUP_COPY_COMMAND` | Optional. A copy tool run as `<command> SOURCE DESTINATION`, without a shell. |
| `DDRA_BACKUP_COPY_KEY_FILE` | Required when on. A file of 64 hex characters, mode 0600. |
| `DDRA_BACKUP_S3_ENDPOINT`, `DDRA_BACKUP_S3_REGION` | Built-in client only. Region default `us-east-1`. Blank endpoint: `https://s3.<region>.amazonaws.com`. A plain `http://` endpoint that is not this machine gets a warning with each copy. |
| `DDRA_BACKUP_S3_ACCESS_KEY_ID`, `DDRA_BACKUP_S3_SECRET_ACCESS_KEY` | Built-in client only. Never printed. On the Mac the secret sits in `ddra.env` (mode 0600); there is no Keychain option for it. |
| `DDRA_BACKUP_COPY_MAX_AGE_H` | Alert when the last good copy is older than this. Default 36 hours. |

**Two ways to copy.**

- *S3 bucket, built-in client.* AWS S3, Backblaze B2, Cloudflare R2 and MinIO take the same requests. The client
  sends one signed PUT and one GET over HTTPS (path-style URLs, `src/ddra/offhost/s3.py`). Nothing to install. One
  PUT holds up to 5 GiB. Endpoints: B2 `https://s3.<region>.backblazeb2.com`; R2
  `https://<account id>.r2.cloudflarestorage.com` with region `auto`.
- *Command hook.* `DDRA_BACKUP_COPY_COMMAND` is any tool that copies `SOURCE DESTINATION`, both ways. The copy runs
  `<command> <file> <DDRA_BACKUP_COPY_TO>/<name>`; the read-back runs `<command> <DDRA_BACKUP_COPY_TO>/<name> <file>`.
  For example `rclone copyto` with `myremote:bucket/ddra`, `aws s3 cp --only-show-errors` with `s3://bucket/ddra`,
  `scp -q -o BatchMode=yes` with `nas:/backups/ddra`, or `cp` with a mounted disk. The tool reads its own
  credentials (its config file, ssh keys). It gets a reduced environment, without the service's settings and
  secrets: only `PATH`, `HOME`, `USER`, `LOGNAME`, `LANG`, `LC_ALL`, `TMPDIR`, `XDG_CONFIG_HOME`, `SSH_AUTH_SOCK`,
  `HTTPS_PROXY`, `HTTP_PROXY`, `NO_PROXY` (either case), `SSL_CERT_FILE`, `CLOUDSDK_CONFIG`, and variables starting
  with `AWS_`, `RCLONE_`, `B2_`, `AZURE_` or `GOOGLE_APPLICATION_CREDENTIALS`. Its output goes nowhere, since a tool
  may print a secret; a failure gives the exit code, so run the same command by hand to see why. The launchd
  agent's `PATH` must find the tool.

**The key.** Make it once:

```sh
umask 077; openssl rand -hex 32 > ~/.config/ddra/backup-copy.key
```

Keep a second copy of the key somewhere off this Mac, for example in your password manager. Without it, no copy
can be opened. Anyone with the key can also make a copy that passes the check, so guard it like the database
([THREAT_MODEL.md](THREAT_MODEL.md), T33).

**Why encrypt and check.** The dump holds PR data, model transcripts and the DBOS workflow state, which DBOS stores
with Python pickle ([DECISIONS.md](DECISIONS.md), "DBOS state is trusted"). Restoring a changed dump could run code
in the service. So a copy is opened only by `ddra-offhost fetch` or `open`, which refuse it unless the key's
integrity check passes, and `ddra-mac restore` refuses an encrypted file. The copy's name is part of what is
checked, so an older copy put under a newer name is refused: by `fetch` always, and by `open` when the file has a
name we give copies (`ddra-<time>.dump.enc`). A file you renamed to something else opens under the name it
carries; `open` prints that name.

**Bucket rights.** Give the key put and get on the prefix only: no delete, no list. Turn on versioning or object
lock if your provider has it, so a stolen bucket key cannot remove old copies.

**Old copies are not deleted.** Set a lifecycle rule on the bucket, for example "delete objects under the prefix
after 30 days". With the command hook, clean the destination with your own tool.

**Alerts.** Once a copy is configured, `com.ddra.alert` sends "no off-host backup copy has been made yet" or "last
good off-host backup copy is N h old (limit 36 h)", with the last failure's reason.

**Tested** (2026-12-20): unit tests for each part; and on this Mac, a real `pg_dump` of a migrated database sent
with the built-in client to a local S3-compatible server (versitygw v1.12.0, pinned by digest; MinIO no longer
publishes images), read back, fetched, decrypted and restored into a new database with equal row counts; a copy
replaced in the bucket without the key was refused. The same with the command hook and `cp`
(`scripts/offhost_e2e.sh`). **Not tested:** real AWS S3, Backblaze B2 or Cloudflare R2; rclone, scp or the aws CLI
as the hook; a dump near the 5 GiB limit; the launchd agent running the copy at night.

Restore drill, 2026-12-14 (`results/ops/restore-drill-2026-12-14.json`): a copy of a database from the live
runs (5 runs, 1,651 workflow steps) was backed up with `ddra-mac drill`, restored into a new database
`ddra_restore_drill`, and every table counted. 22 tables, 1,748 rows, all equal. The schema (then applied at
every start, before numbered migrations) applied cleanly to the restored database, and `ddra-mac report` read it. The tools ran inside the compose Postgres 19
container, because this Mac has no Homebrew Postgres yet. Not yet done: a drill with Homebrew's `pg_dump` 17,
and a service run on a restored database.

## Schema migrations

Our tables are built by numbered SQL files in `src/ddra/storage/migrations/` (`0001_baseline.sql`, ...). The table
`schema_migrations` records each applied one: version, name, the sha256 of the file, and when.

How they apply. `ddra-serve`, `ddra-live` and `ddra-admin migrate` call `storage/migrate.py` at start-up:

1. Take a Postgres session advisory lock (key `hashtext('ddra:schema-migrations')`), not the instance lock.
   `ddra-serve` takes the instance lock before this step (see "One instance per database"), so a second
   `ddra-serve` is refused before it gets here. This lock is for `ddra-live` and `ddra-admin migrate` starting at
   the same time: a second starter waits for it, then finds nothing left to do. While it waits it logs
   "waiting for the schema-migration lock". After 5 minutes it stops with an error naming the lock. That is
   longer than the crash guard's 2-minute fast-failure window, so a stuck lock holder does not make the service
   give up: launchd (on the Mac) and systemd (on Linux) start it again after 60 s, and it waits again. It
   retries about every 6 minutes until the holder is gone.
2. A database built before migrations (our tables, no `schema_migrations` rows) is adopted, see below.
3. Check every recorded migration against its file, and look for versions this code does not know.
4. Run each pending file in its own transaction, together with its `schema_migrations` row. Each transaction
   sets `lock_timeout` to 10 s: a migration that would wait behind the running service's table locks fails
   instead of stalling the service. A failing file leaves nothing of itself; the ones before it stay applied.

`ddra-admin migrate` does the same by hand and lists the applied versions. Stop the service before you run it,
and start the new release after. A running older release keeps using the old layout, and a migration may need a
lock its queries hold. Normally you do not need it: the restart in the upgrade steps migrates.

Adoption of a database from before migrations. The baseline, `0001_baseline.sql`, holds the old `schema.sql`
statements unchanged. Adoption builds the baseline in a scratch schema (`ddra_adopt_probe`) inside a transaction
that is rolled back, and compares it with our tables. What is compared, per table
(`storage/schema_layout.py`):

- the table's kind and persistence, and whether row-level security is on and forced;
- each column's full type with length or precision, collation, NOT NULL, default, identity and generated;
- every index (its whole definition) and every constraint;
- every trigger that is not internal;
- the parameters of each sequence the table owns (start, step, minimum, maximum, cache, cycle).

Column order is not compared. Policies, grants, storage settings and comments are not compared. Anything extra
blocks adoption too: an index added by hand, or an invalid `*_ccnew` index that an interrupted
`REINDEX CONCURRENTLY` left behind. Drop it, then start again.

- The same: the baseline is recorded as applied and none of its statements run.
- Different, because an older release lacked a later column or index: the baseline runs, as that release's own
  start-up ran it every time (the statements are idempotent), and the layouts must then match.
- Still different, because a table was changed by hand: start-up stops with "cannot be adopted" and the list of
  differences. Nothing is recorded. Undo the change or restore a backup.

Database users and privileges:

- A fresh install or an adoption creates tables and the scratch schema. Use the database's owner, or a user with
  `CREATE` on the database and on schema `public`.
- Once migrated, the schema migrations pass with a user that has only `SELECT`, `INSERT`, `UPDATE` and `DELETE`
  on our tables (and `USAGE` on their sequences). A release that adds a migration needs the owner again for that
  start, or a `ddra-admin migrate` run as the owner.
- DBOS's own schema needs more: `USAGE` on schema `dbos` and rights on its tables, and `CREATE` when DBOS adds a
  migration of its own. A DML-only user is not tested with DBOS, so the service as a whole is not tested with one
  ([LINUX.md](LINUX.md#4-postgres)).
- A missing privilege stops start-up with a message that names the grant. A "must be owner" error needs the owner
  of the table it names.

How to add a migration:

1. Add `src/ddra/storage/migrations/NNNN_short_name.sql`, the next number, no gap.
2. Write plain SQL. It runs in one transaction, so no `CREATE INDEX CONCURRENTLY`. If rows can make it fail,
   check them in a `DO` block and `RAISE EXCEPTION` with a message that names them and a `HINT` that says what to
   do: it stops as `migration NNNN_name stopped: ...` and nothing of it is applied (`0004_repo_case.sql`).
3. Never edit a file once it is merged. Fix a mistake with a new file. `.gitattributes` keeps these files at LF
   line endings, so a checkout on Windows does not change their hashes.
4. Add an integration test that migrates a database holding rows, like `tests/integration/test_migrate_upgrade.py`.

What the errors mean:

| Message | Meaning | What to do |
|---|---|---|
| `migration NNNN_name was applied with sha256 ..., but its file now has ...` | A migration file changed after it ran here. | Restore the file from git. Put the change in a new migration. |
| `the database has schema version NNNN, newer than this code knows` | A newer release migrated this database. | Run that release or a newer one, or restore a backup taken before the upgrade. |
| `the database's tables differ from the baseline schema, so it cannot be adopted` | A table of ours was changed by hand. | Undo the change the list shows, or restore a backup. |
| `gave up after 300 s waiting for the schema-migration lock` | Another process holds the lock. | Find it in `pg_stat_activity` and `pg_locks` (locktype `advisory`). |
| `migration NNNN_name waited 10 s for a lock on table ...` | Another session holds a lock on that table. | Find it in `pg_stat_activity`: often an open `ddra-live` run, or a `psql` session left inside a transaction. End it and start again. If it is the service itself, stop the service and run `ddra-admin migrate`. |
| `migration 0004_repo_case stopped: pull requests with more than one active run, ...` | A PR has two active runs whose repo names differ only by case. Nothing of the migration was applied. | Start the older release again, let one of the named runs end, then upgrade again ([UPGRADING.md](UPGRADING.md#from-v030-to-v040)). |
| `migration NNNN_name stopped: a deadlock with another session` | A session of the running service held one table and waited for another the migration held. Nothing of the migration was applied. | Stop the service and run `ddra-admin migrate` again. |
| `the database user ... lacks a privilege` | See "Database users and privileges". | Use the owner, or grant what the message names. |
| `a schema named ddra_adopt_probe already exists` | Someone else made that schema. | Drop or rename it. |
| `the table schema_migrations has columns ...` | Another migration tool owns that table. | Give ddra its own database, or its own schema through the user's `search_path`. |

DBOS's own tables live in the `dbos` schema. DBOS creates and migrates them itself when it launches. Our migrations
never touch them.

## Retrying runs after an outage

`ddra-admin runs retry` gives the PRs of runs an outage ended a new run. The steps are in
[RUNBOOK.md](RUNBOOK.md#restart-the-runs-an-outage-ended-ddra-admin-runs-retry). How it works:

- **Which runs.** `FAILED` runs whose reason is an outage: `github_unavailable`, `model_unavailable`,
  `docker_unavailable`, `database_unavailable`, `service_unavailable`, `model_refused` (the model API refused the
  key, the account or the model id), or `workflow_version_retired` (an upgrade retired the run's workflow). By default
  those that ended in the last 24 hours (`--since`). A run
  that may have written to the PR's branch never ends `FAILED`, it ends `NEEDS_HUMAN`, and that stays a person's
  call. One `NEEDS_HUMAN` reason is retried too: `daily_cap`. A daily cap stopped that run before it pushed anything, and
  that says nothing about the PR. It counts toward the 3 runs per head, because it may have paid for calls. Never
  retried: a bug (`internal_error:*`), a cancelled workflow, and every other `NEEDS_HUMAN` reason. A crash
  loop (`workflow_max_recovery_attempts_exceeded`) is retried only with `--include-crashed`, with a warning: a
  database that kept dropping can cause it, but so can a bug that crashes the new run too. The list is
  `src/ddra/admin/retry_reasons.py`.
- **The service's rules.** The same as for a new head from a webhook: the repo must be on the list, the PR open and
  an update bot's, its head not a commit ddra pushed, and the PR's newest run must be the failed one. At most 3 runs
  per head, as for a reopen; runs an outage ended `FAILED` (the reasons above) are not counted. The PR is read from
  GitHub at the time, and the new run is for its head then. If that head is not the failed run's head and already
  had a run (the branch was force-pushed back to it), it is skipped: that run may have been rejected by a person.
- **The caps, as an early filter.** A model call is refused when what its cap's scope committed in the last 24
  hours plus the call's reservation passes the cap. The command applies the same rule to the new run's first call,
  for the service-wide, account and repo caps. It cannot know that call's input, so it uses a lower bound of its
  reservation: the model's full output allowance (both attempts with the refusal fallback, one with it off) and the fixed slack, at
  the price table's rates (`src/ddra/admin/retry_call_usd.py`). Each run it makes in the same go counts that much
  against its caps, so a batch does not pass a cap the first run already fills. A skipped run can be retried
  later. This only keeps it from making runs that could do no more than wait: the workflow still checks the
  caps before every call.
- **How the run starts.** The command makes a new run row that waits, as the inbox does, and starts no workflow.
  `ddra-serve`'s drain pass admits waiting runs whoever made them, under `DDRA_MAX_ACTIVE_RUNS` and its allowlist,
  and runs the workflow with its own settings: the repo's approvers, push policy and caps. So a retry cannot run
  with other settings than the service's. With the service stopped the run waits until it starts; with the sandbox
  engine down, until the engine is back. The old run's dead workflow is never resumed.
- **Once per run.** The new run and two audit events (`retried_as` on the old run, `retry_of` on the new one) are
  written in one transaction, under an advisory lock that also re-checks the PR's newest run. Running the command
  twice, or two at once, makes one run.
- **Dry run by default.** Without `--yes` it reads GitHub and the database and prints what it would do. It needs
  the service's settings and App key, and refuses to start without a repo list or `DDRA_BUDGET_USD_PER_DAY`, as
  `ddra-serve` does.

## Pruning

`ddra-admin prune` deletes old rows of runs that ended. Without `--apply` it only prints counts. It never
migrates: with migrations pending, or a database newer than the code, it refuses and changes nothing.

```
uv run ddra-admin prune                # dry run, retention 90 days
uv run ddra-admin prune --days 30      # dry run, another retention (at least 7 days)
uv run ddra-admin prune --apply        # delete; DBOS workflows, audit rows and evidence are kept, trace files go
uv run ddra-admin prune --apply --export-audit ~/ddra-audit-2026.jsonl   # export them, then delete them too
```

On the Linux VM, see [LINUX.md](LINUX.md#database-upkeep-ddra-admin).

Retention: 90 days by default. A run counts as ended when its `repair_runs` row is terminal and last changed before
the retention. Shorter than 7 days is refused: the successor reaper reads the audit rows of runs that ended in the
last 24 hours.

What goes, with `--apply`:

- only with `--export-audit FILE`: the DBOS workflows of those runs and their child workflows (the repair rounds),
  through DBOS's own client (`DBOSClient.delete_workflows`). Their step outputs hold the model turns, so each
  workflow is written to FILE before it goes (see the format below). Only when the run's workflow and every child
  are in a terminal DBOS status (`SUCCESS`, `ERROR`, `CANCELLED`, `MAX_RECOVERY_ATTEMPTS_EXCEEDED`). A run with
  any workflow still active is held back whole, and the output says how many. The statuses are read again before
  the export. After a run's workflows are written, they are read once more, right before the delete: if one is no
  longer terminal, or a workflow was added (a child started during the export), the run is kept whole and counted
  as held back. Its records already in FILE are copies; the next prune writes them again;
- for each deleted workflow, DBOS removes its rows in `workflow_status`, `workflow_input`, `workflow_output` and
  `operation_outputs`, and Postgres removes its rows in `notifications`, `workflow_events`,
  `workflow_events_history` and `streams` by foreign-key cascade (DBOS 3.9.0; `tests/integration/test_prune.py`
  checks that list). Those cascade rows are not in FILE. ddra writes only `notifications` there, and those are
  empty wake messages; it uses no events or streams;
- only with `--export-audit FILE`: `audit_events` and `evidence` rows of those runs, and `audit_events` rows with no
  run (`inbox_dead`, `reopen_refused`) older than the retention. Each batch is appended to FILE and fsynced before
  its delete commits. This includes the signed [approval records](#signed-approval-records). To take them out of FILE:
  `jq -c 'select(.table=="audit_events" and .row.kind=="attestation") | .row.data.envelope' FILE > records.jsonl`;
- processed `webhook_inbox` rows older than the retention. The drainer's sweeper already deletes these after 14
  days, so this count is usually 0;
- the trace files of those runs, with or without an export: `<run>.spans.jsonl` in `runs/traces` and `live/traces` under
  `DDRA_WORK_DIR`. Only regular files with the exact name of such a run; links are never followed. The output names the
  folders it read. A folder that is not there is named too: then the command ran on another host, in another folder (the
  default work folder is relative) or with other settings than the service. A file that cannot be deleted makes the
  exit code 1.

A run that was superseded started the PR's next run from its own workflow, and DBOS deletes such a child with its
parent. So it is held back until the next run is old enough too, and the output says how many wait for that.

<a id="a-run-that-is-always-held-back"></a>**A run that is always held back.** The output of prune and `purge-repo` names a few of the runs that an active workflow
holds. A run that ended days ago and is still listed was most likely left behind by a kill just before its workflow
returned, followed by an upgrade: no process of the new version takes that workflow up, so it never ends. Check that the
run has ended (`ddra-mac report` does not list it as in flight), then cancel its workflow and any `<run id>:notice:<n>`
with DBOS's own command, and run prune or `purge-repo` again:

```sh
uv run dbos workflow cancel '<run id>' --sys-db-url "$DDRA_DATABASE_URL"
```

Cancel only a run that has ended. Always give `--sys-db-url`: without it the command uses another database. The URL, with
its password, is visible in the process list while the command runs.

The export file. One JSON object per line, written as `{"table":"<table>","row":{...}}`; split lines on `\n` only,
because row text can hold other line-break characters. DBOS workflows are lines that start with
`{"table":"dbos_workflows","row":`: one per workflow, the run's own, its notices and each descendant. The row holds
the status fields `DBOSClient.list_workflows` returns (`input`, `output` and `error` among them), `run_id`, and
`steps`: what `DBOSClient.list_workflow_steps` returns for it, each step's `output` and `error` included. A value
DBOS cannot deserialise is stored as the string DBOS returns; a value JSON cannot hold is stored as text (an
exception as `{"exception", "message"}`, bytes as `{"base64"}`, other objects as their Python repr). One line holds
a whole workflow with its steps and can be several MB, so read it with tools that have no line-length limit. The
file then holds repository code and model replies: treat it like the database.

FILE must be a regular file of the user running prune with mode 0600 or tighter (a new one is created that way);
a symlink, a directory, or a file others can read (by its mode bits; a macOS ACL does not show there) is refused
before anything is deleted, and so is a file another prune has open (an exclusive lock). A dry run does not open
FILE.

A write that fails, for example on a full disk, is cut back, nothing it held is deleted, and prune stops. Rows
written before it are in the file and deleted, except the audit and evidence rows of the same batch (their
delete rolls back) and the DBOS workflows of the run it was on (a run with a notice has several trees, written
one at a time) or of a run held back: those are still in the database. The next prune writes them again. A crash between
a write and its delete can also leave rows in the file that are still in the database, and the next prune writes
them again. `(table, row.id)` identifies an `audit_events` or `evidence` row, `(table, row.workflow_id)` a
`dbos_workflows` row; a line that is not valid JSON can only be such a copy, so a reader may skip it. DBOS's
delete cannot share a transaction with the file: a run's workflows are written and fsynced, read again, and only
then deleted.

What is kept, always:

- without `--export-audit`, every DBOS workflow and every `audit_events` and `evidence` row. They are the audit
  trail; the output says how many of them are older than the retention. Move the export file off the host if you
  need it to survive the host;
- every `repair_runs` row: the run id is built from the PR's head, so the row stops a second run for the same head;
- `action_ledger`: the crash-safety ledger of GitHub writes. The router uses it to recognise our own commits;
- `usage_records`, `call_intents` and `spend_reservations`: spend;
- every row of a run that is not terminal, and every row newer than the retention;
- DBOS rows of workflows that are not one of our runs.

How it runs. Runs go in batches of 500. For each batch, with `--export-audit`, each run's DBOS workflows are
written to FILE, read again and deleted, then our rows go in one transaction. Run-less rows go 5,000 per
transaction. If a prune stops part-way, the next prune finishes it. A DBOS error stops it with a plain message:
nothing of the run it was on is deleted.

It is safe to run while the service runs: it takes row locks only, on rows of runs that ended, and the service
does not write those. Do not resume a DBOS workflow by hand while a prune runs: DBOS's delete does not check the
status, so the reads narrow that race but cannot close it. Take a backup before the initial large prune.

### Delete one repository's data

`ddra-admin purge-repo OWNER/NAME` deletes what is stored of one repository's ended runs, whatever their age. The name
matches in any letter case. Without `--apply` it only prints counts.

```
uv run ddra-admin purge-repo acme/widget                    # dry run
uv run ddra-admin purge-repo acme/widget --apply            # delete; no copy is made
uv run ddra-admin purge-repo acme/widget --apply --export-audit ~/widget.jsonl   # export, then delete
```

Its signed [approval records](#signed-approval-records) go too. To keep them, run `ddra-admin attest export --repo` before.

Take the repository off the service's list and restart the service before that. Otherwise new runs store new rows.

What goes: the DBOS workflows of its ended runs with their children and notices, their `audit_events` and `evidence`
rows, their trace files, the repository's processed `webhook_inbox` rows, and the events of a refused reopen or a dead
delivery that can still be tied to it. Unlike prune, this needs no export. The export file, if you ask for one, has
the format above; it does not get the `webhook_inbox` rows.

What is kept:

- `repair_runs` and `action_ledger`: they stop a second run for the same head and a second push, and tell the service
  which commits are its own. `usage_records`, `call_intents` and `spend_reservations`: the caps are counted from them.
  They hold the repository's name, PR numbers, commit hashes, states, costs and the error text of a failed write to
  GitHub, and no code;
- every row of a run that is held back whole:
  - it has not ended, or one of its DBOS workflows is still active;
  - it ended in the last 24 hours. For that long the service reads its audit rows. Without them a superseded run looks
    unfinished, and the PR would get one more run that costs money;
  - its notice on the PR is not posted yet, or its [status check](#the-status-check) did not get its last write. The
    service gives up on both after 7 days, and then the run may go;
  - a later run of the same PR, started from its workflow, is held back;
- deliveries not processed yet, processed in the last 24 hours, or of a run held back.

The output counts each of these. Run the command again later to delete the rest; that also finishes a purge that
stopped on an error. Prune's 7 days do not apply here: a purge is asked for by name, so it waits only where deleting
would do harm.

Not reached: database dumps, off-host copies, earlier export files and the service log ([DATA.md](DATA.md#deleting)). Runs
made before the repository was renamed are under the old name: purge that name too. If you purge between a run's end
and the next read of `/metrics`, `ddra_gate_findings_total` misses that run, and purged runs leave the
`until="proposal"` times.

## Monitoring

- `uv run ddra-mac report`: the last 24 hours. Service alive or down (from its heartbeat), runs by end state,
  runs in flight, spend against the daily cap, errors, and stuck runs.
- `com.ddra.notify` sends the same as one line, every day at 09:00.
- `com.ddra.alert` checks every 5 minutes and notifies at once on:
  - a stuck run: not finished, and no step recorded for 2 hours;
  - a run waiting to start for over 6 hours (`DDRA_ALERT_WAITING_H`): the service is not starting runs, or
    `DDRA_MAX_ACTIVE_RUNS` is too low for the load. `ddra-mac report` shows the oldest waiting run. A run whose
    repo left the allowlist is not counted; the report lists those apart;
  - a run a daily cap has held for as long: the text names the cap. Nothing is wrong with the service, and the run
    starts by itself when the cap has room ([RUNBOOK.md](RUNBOOK.md#runs-held-by-a-daily-cap));
  - a run that ended `model_refused` in the last 24 hours, with no model call answered since: check the key, the credit
    and `DDRA_MODEL` ([RUNBOOK](RUNBOOK.md#the-alert-says-the-model-api-refused-a-call));
  - the last 3 ended runs, of at least two PRs, all `FAILED` in the last 24 hours with an outage reason or an internal
    error ([RUNBOOK](RUNBOOK.md#the-alert-says-the-last-runs-ended-failed));
  - spend over 80% of `DDRA_BUDGET_USD_PER_DAY` in the last 24 hours (no cap set: no alert);
  - the service down: no heartbeat for over 30 minutes;
  - the database not reachable, or refusing our settings (a wrong password, database or role): checked without
    the database, so it is sent while Postgres is down (`db:unreachable` "database not reachable ... Start
    Postgres", or `db:error` "database error ... check DDRA_DATABASE_URL"). `ddra-mac notify` sends the same line,
    and `ddra-mac report` prints it and exits 1;
  - the database not answering in time (`db:timeout`): the alert agent gives it 10 seconds to connect, 10 seconds
    to wait for a lock, 25 seconds per query and 30 seconds in all. `ddra-mac report`, `notify` and `status` keep
    only the connect limit, so a slow database gives them a slow answer;
  - an off-host backup copy that is configured but missing, or older than 36 hours (Off-host backup copies, above).

  The same alert is repeated at most every 6 hours. An alert is recorded only once its notification was shown. A
  sent log that is not valid JSON is read as empty; one that cannot be written does not stop the pass: the alerts
  are shown, then one that says the log cannot be written, and the job exits 1.
- The service writes its heartbeat every minute to the `service_heartbeat` table.
- `GET /healthz` and `GET /metrics` on 127.0.0.1:8000: see "Health and metrics" below. The launchd alert agent
  does not read them yet; it still reads the database.
- Logs: `~/Library/Logs/ddra/serve.log` (rotates at 10 MB, 5 kept). Start-up errors go to
  `serve.launchd.log` in the same folder (rotated at 5 MB when the service starts, one old copy kept). The
  backup, notify and alert jobs each log one small file there.

## Why does a repo get no run?

Ask `ddra-admin doctor owner/repo`. It prints one line per check: OK, WARN or FAIL, why, and what to do. It exits
0 if the repo would get runs, 1 if not. `--json` prints the same as JSON.

```
uv run ddra-admin doctor acme/widget
```

It checks, for that one repo:

- the App is installed on the repo, not suspended, and names its account;
- the installation's permissions and events, against what the service needs (`src/ddra/live/setup_app.py`);
- the status check: off, or on with or without the permission it needs ([below](#the-status-check));
- the repo is listed (`DDRA_REPO_SETTINGS` or `DDRA_REPOS`, read by the service's own loader). A listed name in
  another letter case than GitHub's is fine: the service matches names ignoring case and works under GitHub's
  spelling. Doctor shows both;
- the lockfile kind on the default branch: npm, yarn v1, uv or pinned pip;
- the push policy and the approvers in effect, and whether each listed approver still has write access;
- the model has a price. Without one `ddra-serve` does not start
  ([below](#the-model-its-price-and-the-fallback));
- the per-run limits and the daily caps (all runs, the account, the repo) with what each spent in the last 24
  hours. A cap with less room left than a new run waits for (2.5 times what one model call reserves) is a FAIL: new runs are held;
- waiting and parked runs, and refused reopens;
- the open bump PRs the service would take, and the open PRs by other bots it ignores because of their author. A bot
  you want served goes in `extra_update_bots` ([SETTINGS.md](SETTINGS.md#update-bots)).

It is read-only. GitHub reads use the App's token scoped to the repo; the one POST is GitHub's token mint. The
database session is read-only (`SET default_transaction_read_only = on`), with short limits (a statement 10 s, a
lock wait 2 s, an idle transaction 30 s), so it never holds up the service. Without the database it
still runs, and says what it could not read. With migrations pending it reads no table and says to run
`ddra-admin migrate`.

It does not call Anthropic, unless you ask:

```
uv run ddra-admin doctor acme/widget --check-key
```

This adds the line `model_key`. Doctor sends one token count of one fixed word with the service's API key and
`DDRA_MODEL`. Anthropic documents token counting as [free](https://platform.claude.com/docs/en/build-with-claude/token-counting#pricing-and-rate-limits),
and no model answers. Nothing of the repo is sent. It waits at most 10 seconds for a connection or for the answer, and
does not try again.

| Line | Meaning |
|---|---|
| OK | The key and the model are accepted. It does not say that the account has credit, or room under its spend limit |
| FAIL | Refused (HTTP 400, 401, 402, 403 or 404), or there is no usable key. The line says what to check |
| WARN | Not checked: no connection, a rate limit, an error at Anthropic, or a proxy that answered in its place |

The line shows the error's type and status, never the API's text or the key. Use it after you set the service up, and
after you change the key or the model. `ddra-serve` makes no such call at start: an outage at Anthropic must not stop
the service from starting.

Run it as the service's user, with its settings, as for `ddra-live`: the settings file loader refuses a file the
running user can write. Host checks (settings, database, sandbox engine, TLS) are not doctor's job: the start-up
refusals, `GET /healthz` and `ddra-alert` cover them.

Each reason for giving a repo no run, at the places in the service's code the test reads, maps to one doctor line
(`src/ddra/admin/doctor/reasons.py`). The test fails on a new reason there without a doctor line, and on any
reason there it cannot read. Findings about a PR's own patch (an install script, a changed `.npmrc`) are not in
it: they come after a run starts, and the run hands them to a person.

## The status check

Off by default. With `DDRA_STATUS_CHECK=true`, `ddra-serve` shows each run's state as a check named `ddra repair run`
on the PR's Checks list, with a link to the proposal comment. With it off, the service makes no GitHub call for it.
How it works: [ARCHITECTURE.md](ARCHITECTURE.md#the-status-check).

It is not an approval and not a verdict. The check never shows a green mark: it is open while the run goes on, and
`neutral` when the run ended, whatever the ending. You still approve by replying to the proposal comment. The check
has no button for it.

**Turn it on:**

1. Give the App the permission. A new App: `ddra-setup-app owner/repo --status-check ...` asks for `checks: write`
   and writes `DDRA_STATUS_CHECK=true`. An App you have: GitHub > Settings > Developer settings > the App >
   Permissions > Checks: read and write. Read what it allows before you do ([THREAT_MODEL.md](THREAT_MODEL.md), T35).
2. Accept the new permission on each installation. GitHub asks the account's owner.
3. Set `DDRA_STATUS_CHECK=true` and restart the service.
4. Run `ddra-admin doctor owner/repo`. The `status_check` line says whether the installation has the permission.

Without the permission the runs go on as before. The log has one warning per account, and the service tries again
every hour, so accepting it later needs no restart.

**If you make it a required check,** the PR cannot be merged while the run is open. That can be long: a proposal
waits up to 7 days for a decision, CI up to 6 hours and a review up to 14 days. Ways out:

- while a proposal waits, reply `/ddra reject` on the PR: the run ends and the check turns `neutral`, which GitHub counts
  as passing;
- before there is a proposal, or after the push: take the check off the required list, or merge with an admin's bypass.

We advise against requiring it. A PR that gets no run has no check, so GitHub would wait for one that never comes: a
PR by a person, or a repo that is not listed. Automation that waits for every
check to finish (some automerge setups do) waits for this one too.

**Do not turn it on where automerge runs in a repo without CI.** Two effects on other tools:

- Our `neutral` check can count as passing CI. Read in Renovate's source on 2026-12-22 (commit `9183c43`,
  `getBranchStatus` in `lib/modules/platform/github/index.ts`): with no commit status and no check run, a branch is
  `yellow`, and Renovate's automerge waits. When there is
  at least one check run and all are `skipped`, `neutral` or `success`, it is `green`.
  So in a repo with no CI our check turns the branch green when the run ends, whatever the ending, and Renovate's
  automerge may then merge the PR. Renovate also refuses a branch it finds modified, so this is mostly about a run that
  ended without a commit of ours. Not tried live, and other tools were not checked.
- By default GitHub makes a check suite for an App with `checks: write` on every push
  ([GitHub's guide](https://docs.github.com/en/rest/guides/using-the-rest-api-to-interact-with-checks)), also on
  commits that get no run. The permission does this, not the setting. A tool that waits for every suite could wait for
  one that stays empty. Not tried live. GitHub's repository preferences for check suites can turn it off per App.

**Changing the App.** The new App cannot update the old App's checks. A check the old App left open stays open, and
counts as CI: a run on that commit waits for it. Let the open runs end before you change the App.

**Turning it off** leaves open checks open: with the setting off nothing writes to them. Take the check off any
required list, or wait for the open runs to end, and then turn it off.

**Limits:**

- A state that lasts less than 15 seconds may never show. The next one does.
- If you stop the service for good, or delete its database, the checks of open runs stay open on GitHub: nothing is
  left to close them. Seen on the scratch PR, where the test deletes its database at the end.
- GitHub marks a check that stays open for more than 14 days as `stale`. The service writes the check again when the
  run's state changes.
- A renamed or transferred repo: runs recorded under the old name get no more writes, so their open checks stay open.
- Two ddra installs with different Apps on one PR each take the other's check for CI. Each waits while the other's is
  open. Use one install per repo.
- At most 3 runs are written per pass, one pass every 15 seconds. After you turn it on, many runs take some minutes to
  show.
- When the proposal's comment id cannot be read, the check of an ended run is closed after 5 tries without the link.
- "Re-run" on the check does nothing.
- `ddra-live` writes no check itself. A running `ddra-serve` on the same database, with the setting on, shows its runs.
- A write that GitHub refuses 5 times is left until the state changes. Every refusal counts, a 404 or a 422 for example,
  but not a 401, a 403 for the missing permission, or a rate limit. If the write was to close a check that is still open
  (the run ended, or our commit made the old head's check out of date), closing it is tried again once an hour, and at
  once after a restart. The log says so once. That stops 7 days after the run's last state change, and the check then
  stays open. A run that ended and never had a check is looked at only for 24 hours.
- An ended run whose check v0.5.0 gave up on is not tried again. Its check stays open.
- If another session holds the lock for 8 passes in a row, the log says so once. The runs go on.
- `GET /healthz` does not watch this loop. Its errors are in the log.
- Run live on 22 Dec 2026 on one scratch PR with a real App and a scripted model. Not seen live: the states after
  green CI, and beside an automerge tool.

## Signed approval records

Off by default. With `DDRA_ATTEST_KEY_PATH` set, `ddra-serve` signs a record of each push a person approved: the patch, the
approver, the evidence and the commit. What it proves and what it does not: [ATTESTATION.md](ATTESTATION.md).

On a Mac:

```sh
uv run ddra-admin attest keygen ~/.config/ddra/attest.key > attest.pub
echo 'DDRA_ATTEST_KEY_PATH=~/.config/ddra/attest.key' >> ~/.config/ddra/ddra.env
launchctl kickstart -k gui/$(id -u)/com.ddra.serve
```

On Linux: [LINUX.md](LINUX.md#5-settings-and-secrets). With compose:
[deploy/compose/README.md](../deploy/compose/README.md#files). On a Mac this key is a file, not a Keychain entry, also with
`DDRA_SECRETS=keychain`.

- At the start the log names the key's id ("approval records are signed with the key sha256:..."). A missing file, a file
  that a group or others can read, or another kind of key stops the start with a message that names the file.
- Every 30 seconds the service signs the pushes of the last 7 days that have no record. It writes "approval record signed", or
  one warning "no approval record: <why>" for a run that lacks something. It does not try that run again by itself: use
  `ddra-admin attest sign RUN_ID`.
- One process signs at a time (a Postgres advisory lock). `attest sign` waits up to 30 seconds for it.
- `GET /healthz` and `ddra-alert` do not watch this. A failed pass is an error in the log, and the next one tries again.
- `ddra-admin attest export` reads only, and needs no key. Its exit code is 1 when there is no record to write.
- `attest sign` exits 1 when every run it looked at lacks something.

**The key.** Keep a copy off the host only if you want to go on with the same key after the host is lost. Old records stay
checkable with the public key alone, so a lost private key costs nothing but a new one. The dumps and off-host copies hold the
records, not the key.

**Change the key** once a year, or when someone who could read it leaves:

1. Make a new key in a new file (`keygen` never overwrites one) and keep the old public key.
2. Point `DDRA_ATTEST_KEY_PATH` at the new file and restart.
3. Give out the new public key and the date. Verifiers give both: `--key old.pub --key new.pub`.
4. Delete the old private key.

Old records are not signed again. `ddra-admin attest sign --repo owner/name` adds a second record with the new key to each
push whose rows are still there. That is only needed when the old key is not to be trusted any more.

## One instance per database

`ddra-serve` refuses to start when another `ddra-serve` already runs against the same database. At start it takes a
Postgres session advisory lock (key `hashtext('ddra:serve')`) on a connection of its own, kept open for the life of
the process (`src/ddra/app/instance_lock.py`). It takes the lock before any work: no schema step, no Docker sweep,
no DBOS launch, no drain loop, no poller, and no HTTP listener. If Postgres goes away while the lock is being taken,
start-up waits for it, as it does at the start.

A second start logs one line naming the holder, from `pg_locks` and `pg_stat_activity`:

```
another process holds the ddra-serve instance lock on this database (backend pid <pid>, application
ddra-serve-lock, state idle, last state change <n> s ago); refusing to start a second ddra-serve. ...
```

uvicorn then prints the same error with a traceback and stops with its start-up failure code, 3. Code 3 means any
failed start, not only this one. How the supervisor sees it:

- Started by hand, or by systemd (docs/LINUX.md): exit code 3, a failed start.
- Under launchd (`--crash-record`): the crash guard turns it into exit 1, a fast failure. A refusal counts as fast
  however long it waited for a stale holder (below). After 5 fast failures in 30 minutes it exits 0 and launchd
  leaves the service stopped.
- Under systemd, a refusal at once trips the unit's limit (5 failed starts in 10 minutes) after 5 tries. A refusal
  after the 5-minute wait for a stale holder does not: with `RestartSec=60`, starts come about every 6 minutes, so
  systemd keeps trying for as long as the stale holder lives. That is meant: each try takes the lock as soon as
  Postgres drops the old backend.

**A stale holder.** After a network break, the old process may be gone while Postgres still keeps its backend, and
the lock, until it notices. The lock connection asks the server to send keepalives on that session (30 s idle,
then 3 probes 10 s apart), so with a direct connection the server normally drops it in about a minute. Through a
pooler or proxy those keepalives apply to the pooler's own connection to Postgres, not to the path from the
service, so this does not hold there. PgBouncer also refuses the `options` startup parameter that carries them
(unless it is in `ignore_startup_parameters`); the service then connects once more without it and logs that the
server-side keepalives are off. Meanwhile a new start does not refuse
at once: if the holder looks stale, it waits up to 5 minutes, trying every 5 s and logging each try. A holder looks
stale when its backend has run no query for 45 s (a live holder's watch asks every 15 s), or, when that is not
visible to our database role, when there is no heartbeat newer than 150 s. A holder that looks alive is refused at
once.

If the service still will not start and you know the old process is gone, end its backend by hand:

```sql
SELECT a.pid, a.application_name, a.client_addr, a.state_change
FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid
WHERE l.locktype = 'advisory' AND l.objsubid = 1
  AND ((l.classid::bigint << 32) | l.objid::bigint) = hashtext('ddra:serve')::bigint;
SELECT pg_terminate_backend(<pid>);   -- only that pid
```

When the process ends, Postgres drops the lock with its connection, so the next start takes it. If the lock is lost
while the service runs (the connection drops, Postgres restarts, or someone ends that backend), the service exits at
once through the same hard exit as a lost executor slot, and the supervisor restarts it. It does not only stop
taking new work: with the lock gone, a second instance could start, and this process's workflows, reaper and
poller would still run next to it. The watch checks every 15 s, and a check that gets no answer within 30 s counts
as lost. Until then `/healthz` reports `instance_lock: not held`.

How fast a broken connection is noticed: on an idle connection, TCP keepalives notice a dead path in about a minute
on both ends. A query sent but never acknowledged is ended after 60 s by `tcp_user_timeout` on a Linux client
(libpq ignores it on macOS); the instance lock's 30 s check timeout covers it on every platform. The executor-slot
connection uses the same connection settings (`src/ddra/storage/lock_conn.py`), but its watch has no time bound
on a check. That is acceptable: both lock connections go to the same server over the same path, and the instance
lock's watch ends the whole process within about 45 s (a 15 s interval plus the 30 s timeout).

**Connect directly.** The instance lock, the executor slots, the schema-migration lock and the status check's lock
(`ddra:status-check`, application `ddra-status-check`) are session locks. A transaction-mode pooler (pgbouncer with
`pool_mode=transaction`) gives the session to other clients between statements, so the locks mean nothing through it.
Point `DDRA_DATABASE_URL` at Postgres itself, or at a session-mode pooler. The lock connections set
`idle_session_timeout=0` for their own session, so a server-wide idle timeout does not close them; a pooler or proxy
that closes idle connections still would. Any database role that can connect can also take the lock and block
start-up; such a role can already do worse to this database.

What the lock covers, and what it does not:

- It covers `ddra-serve`, and `uvicorn --factory ddra.app.main:create_app`: both start through the same start-up.
- It does not cover `ddra-live`. A `ddra-live` run on the same database still runs next to the service, as before:
  it takes its own DBOS executor slot (`src/ddra/workflows/dbos_setup.py`), and exits when it loses it (or cannot check it for 30 seconds). The service's
  reaper recovers that slot's workflows once the slot has been free for 2 minutes. While both run, either may pick up a run
  that a restart put back in the queue. If `ddra-live` ends first, the service goes on with that run after the 2 minutes. v0.8.0's service does not: let
  these runs end, or be picked up, before you go back to it.
  `ddra-bench` uses no database.
- It is per database. Two services on two databases of one Postgres server do not block each other.
- The executor slots stay. They keep a second DBOS process (a `ddra-live` run) from running the same workflows.
  The lock makes slot 0 the service's normal slot. A restart now waits for the old process to exit; it no longer
  overlaps with it.
- The inbox drain still claims rows with `SKIP LOCKED`, and a run id is still its workflow id. Those protections do
  not depend on the lock.

## Health and metrics

The service serves two read-only endpoints on its own HTTP server, on the same address as the webhook endpoint:
127.0.0.1:8000 by default (`--host`, `--port`). They are there in both ingest modes. Neither needs the webhook
secret. Neither returns secrets, settings, repository names, run ids or error texts: only check names with short
fixed reasons, counts, ages and money totals. Anyone with a shell on the host can read them, so they say nothing a
local user could not learn from `ddra-mac report`. The Linux Caddy file forwards only `/webhooks/github`, so they are
not reachable from the internet there. Keep `--host 127.0.0.1`.

Both answer only when the request's Host header is `127.0.0.1`, `localhost` or `[::1]` (any port); any other gets
403. A web page that points its own name at 127.0.0.1 (DNS rebinding) cannot read them. `DDRA_METRICS_HOSTS` adds
exact names for `/metrics` only ([below](#scrape-metrics-from-another-host-or-container)). Each answer is kept for a
short time (1 s for `/healthz`, 5 s for `/metrics`) and refreshed by one caller at a time, with a 5 s statement
timeout. A caller that asks while a refresh is running gets the previous answer without waiting. If there is none
yet, or it is older than 10 times its keep time (a refresh that hangs), the caller gets 503 with `"status": "busy"`,
so a hung refresh cannot keep showing an old "ok". So callers in a loop hold at most one worker thread and one connection per endpoint, and cannot starve
webhook intake, which uses the same thread pool.

```sh
curl -s http://127.0.0.1:8000/healthz
curl -s http://127.0.0.1:8000/metrics
```

### GET /healthz

200 when every check passes, 503 otherwise. The body is the same JSON in both cases:

```json
{"status": "ok", "failing": [], "checks": {"database": "ok", "instance_lock": "ok", "drain_loop": "ok",
 "poll_loop": "off", "sandbox_runtime": "off"}}
```

| Check | Passes when | `off` when |
|---|---|---|
| `database` | a new connection answers `SELECT 1` within 5 s | never |
| `instance_lock` | `pg_locks` shows the lock still held by this process's lock connection | never |
| `drain_loop` | the inbox drain loop ended a pass within 5 minutes (or 3 drain intervals, if longer) | never |
| `poll_loop` | the poller ended a pass within 2 poll intervals plus 5 minutes | no poller: webhook mode with the catch-up off |
| `sandbox_runtime` | `DDRA_REQUIRE_SANDBOX_RUNTIME` is set and Docker lists that runtime (asked at most once a minute) | the setting is unset (the Mac default) |

`drain_loop` and `poll_loop` show that the loop is alive, not that its passes work: a pass that failed (GitHub or
the database down for that pass) still counts as a pass, and its error is in the log. `database` covers the
database, and `github_contact_age_s` covers GitHub ([below](#contact-with-github)). On the Mac, with `sandbox_runtime` off, nothing here checks that Docker runs: the service starts Docker
when a run needs it.

The limits are design choices, not measured pass times: a drain pass that also runs the reaper touches every active
run, and a poll pass lists every repo. A failing check names a short reason, for example `"drain_loop": "last pass
412 s ago (limit 300 s)"` or `"database": "no answer"`.

The body also has `offhost_backup` and `warnings`. `offhost_backup` reads the off-host copy's record in the backups
folder (`DDRA_BACKUP_DIR`, else the Mac layout's): `"ok, last good copy 5 h ago"`, `"no off-host copy configured
(DDRA_BACKUP_COPY_TO)"`, the stale-copy text, a time in the future, or "off-host copy record unreadable".
Anything but ok is also listed in `warnings`, and so is a failed attempt after the last good copy, before the copy
is 36 hours old. It never makes `/healthz` fail: a stale copy does not stop the service, and the alert jobs send
their own alert for it. A broken record cannot break `/healthz` or `/metrics` either.

#### Contact with GitHub

`github_contact_age_s` in the body, and `ddra_github_last_contact_age_seconds` in `/metrics`, is the time since GitHub
last did what the service asked with an installation token, or since the start if it never did. A 2xx or a 304 counts.
An error does not, and neither do the App's own requests for a token. The field is not there when no repo is listed.

An idle service in webhook mode may not call GitHub for hours. So after 15 minutes without contact the service reads one
listed repo (`GET /repos/OWNER/NAME`), and again every minute until that works, with the next repo of the list each
time. After a rate limit it waits as long as GitHub says. A busy service, or one in poll mode, makes no such request.
The log says when it starts to fail and when GitHub answers again.

`/healthz` stays 200 while GitHub is out of reach or refuses the App: a restart does not help, and a supervisor that
restarts on 503 would only stop the runs in flight. `ddra-alert` (Linux and compose) sends an alert when the age is over
`DDRA_ALERT_GITHUB_H` hours (default 2, at least 1.5, since a rate limit can hold the service back for an hour). The
Mac's alert agent does not read `/healthz` and has no such alert. If the only listed repo was renamed or deleted, the
alert comes too.

### GET /metrics

Prometheus text format (0.0.4). A value that is not known yet (no heartbeat, no delivery) is left out, not shown as
0.

| Metric | Type | What it is |
|---|---|---|
| `ddra_runs_active{state}` | gauge | runs not finished, by state (every non-end state, 0 included) |
| `ddra_runs_ended_24h{state}` | gauge | runs that ended in the last 24 h, by end state |
| `ddra_runs_ended_by_reason_24h{reason}` | gauge | the same runs, by reason ([below](#ended-runs-by-reason-and-run-times)) |
| `ddra_run_duration_seconds_24h{until,quantile}` | gauge | seconds from a run's creation to its proposal (`until="proposal"`) or its end (`until="end"`), for those reached in the last 24 h; absent with none |
| `ddra_run_duration_runs_24h{until}` | gauge | how many runs those times are from |
| `ddra_runs_started_total` | counter | runs created since this process took its instance lock (from the database; `ddra-live` runs count too) |
| `ddra_runs_ended_total` | counter | runs that reached an end state since this process took its instance lock |
| `ddra_gate_findings_total{code,outcome}` | counter | runs a gate finding stopped or was shown on, since this process took its instance lock ([below](#gate-findings)) |
| `ddra_runs_stuck` | gauge | runs not finished with no step for 2 h, as in `ddra-mac report` |
| `ddra_spend_usd_24h` | gauge | paid model usage in the last 24 h, USD. The daily cap also counts the worst case of calls in flight, so the room left can be smaller than the cap minus this |
| `ddra_daily_cap_usd` | gauge | `DDRA_BUDGET_USD_PER_DAY` (absent when unset) |
| `ddra_runs_waiting` | gauge | runs made and not started: for `DDRA_MAX_ACTIVE_RUNS`, a daily cap, or a repo off the list (also counted in `ddra_runs_active`, as `RECEIVED`) |
| `ddra_runs_held_by_cap{cap}` | gauge | waiting runs a daily cap holds, by whose cap: `all`, `account` or `repo` (also counted in `ddra_runs_waiting`) |
| `ddra_inbox_unprocessed` | gauge | inbox rows stored and not processed yet |
| `ddra_last_delivery_age_seconds` | gauge | seconds since the newest inbox row (a webhook, or a poll pass's event) |
| `ddra_poll_pass_age_seconds` | gauge | seconds since the poller's last pass, failed or not (absent without a poller) |
| `ddra_drain_pass_age_seconds` | gauge | seconds since the drain loop's last pass, failed or not |
| `ddra_heartbeat_age_seconds` | gauge | seconds since the last `service_heartbeat` beat |
| `ddra_sandbox_slots_in_use` | gauge | check containers holding a sandbox slot now |
| `ddra_sandbox_slots` | gauge | `DDRA_MAX_CONCURRENT_CHECKS` |
| `ddra_install_slots_in_use` | gauge | installs holding an install slot now |
| `ddra_install_slots` | gauge | `DDRA_MAX_CONCURRENT_INSTALLS` |
| `ddra_database_up` | gauge | 1 if this refresh read the database, 0 if not (the process's own metrics are still served) |
| `ddra_build_info{version}` | gauge | always 1; `version` is the installed version, as `ddra-serve --version` prints it |
| `ddra_github_errors_total{kind}` | counter | failed requests to GitHub since the process started, by kind (below) |
| `ddra_model_errors_total{kind}` | counter | failed model calls since the process started, by kind; each retry that fails counts |
| `ddra_github_last_contact_age_seconds` | gauge | seconds since the last [contact with GitHub](#contact-with-github) (absent with no repo listed) |
| `process_start_time_seconds` | gauge | when the process started, Unix time |
| `ddra_backup_offhost_configured` | gauge | 1 when the last backup ran with an off-host copy configured, or the record is unreadable |
| `ddra_backup_offhost_record_unreadable` | gauge | 1 when `offhost-copy.json` is there but cannot be read or is malformed (an alert is sent too); `ddra_backup_offhost_configured` then stays 1 |
| `ddra_backup_offhost_last_ok_timestamp_seconds` | gauge | when the last off-host copy that was read back and matched was made, Unix time (absent when none) |

The counters start at the moment the lock was taken, by the database's clock, before any start-up work, so
runs the start-up itself creates count too.

The labels are `state`, a run state from `src/ddra/core/states.py` (13 fixed values), `code` and `outcome` on the gate
findings, from fixed lists too, `cap` on the held runs, `reason`, `until` and `quantile` on the ended runs and run times,
also fixed, `kind` on the error counters, and `version` on `ddra_build_info`. There are no repository, PR or run labels: they grow with every PR, and
they would put repository names on a localhost endpoint. Per-repo detail stays in `ddra-mac report` and the
database. Spend is the last 24 hours, not the calendar day, to match the daily cap.

`kind` is one of `auth` (a 401, or a 403 that is no rate limit), `rate_limit`, `server` (a 5xx), `network` (no answer
or a timeout) and `other`. For GitHub `other` includes answers that are part of normal work, such as a 404 for a branch
that is gone, so alert on `auth`, `server` and `network`, not on the sum.

#### Ended runs by reason, and run times

`reason` is one of a fixed set in `src/ddra/app/end_reasons.py`, 0 included. Anything else is folded:
`internal_error:<type>` counts as `internal_error`, an unknown `agent_*` as `agent_other`, a run without a reason as
`none`, and the rest as `other`. The exact text is in the run's `repair_runs` row. The reasons add up to
`ddra_runs_ended_24h` over all states.

`ddra_run_duration_seconds_24h` has the `quantile` values `0.5`, `0.9` and `1` (the longest). Each is a time that a run
really took. They are gauges over a moving window, not a histogram, so do not use `rate()` or
`histogram_quantile()` on them, and read them with `ddra_run_duration_runs_24h`: with a few runs a quantile says little.
Both times start when the run is made, so waiting for `DDRA_MAX_ACTIVE_RUNS` counts. The time to the end also holds
the wait for a person, CI and a review, and the runs that ended early, such as superseded ones.

Cost, measured on a Mac with Postgres 19 in Docker, on a seeded database of 200,000 ended runs and 2,000,000 audit
rows, 2,221 of the runs in the window: 22.5 ms for these reads alone, 67.1 ms for the whole database read (medians of
20). If only these reads fail, their metrics are left out and the others stay.

#### Gate findings

`ddra_gate_findings_total` counts runs, by finding code. A run counts once per code, however many files the code
names. `outcome` says what the finding did:

- `blocked`: the code is among the reasons that ended the run `NEEDS_HUMAN`. This includes the preflight's findings,
  the per-test check, and the test runs themselves (`still_failing`, `check_timed_out`, `base_already_red`,
  `nothing_to_fix`, `no_patch`).
- `warned`: the code was shown to the approver as a warning above the patch hash.
- `note`: a note for the approver that is not a finding (`declared_test_unknown`, `patch_edits_only_tests`,
  `patch_edits_test_helper`).

The codes are fixed lists in `src/ddra/app/gate_codes.py`. A code that is in none of them counts as `other`, so the
metric always has the same 83 series and never shows text from a repository or a model. All series are there from the
start, at 0. `increase()` sees a code's initial hit only if a scrape read that 0 before it.

What it does not count: a gate finding on a patch whose own tests failed (the run ended for `still_failing`), a
warning on a run that another finding stopped (the approver never saw it), and endings that are no gate's, such as a
failed CI or a person's reject. The run's `gate_findings` evidence row has every code.

It is a counter kept in the process, not a count of stored rows. Each refresh adds the runs' transitions recorded
since the refresh before it. So `ddra-admin prune --export-audit`, which deletes audit rows, never lowers it. It
starts again at 0 when the service restarts, as Prometheus expects of a counter. Two gaps: what ended after the last
scrape and before a restart is not seen, and after a prune, neither is what the prune deleted if nobody read
`/metrics` between the ending and the prune (prune keeps at least 7 days, `purge-repo` 24 hours). If the database's clock is set back, runs
recorded around then can be counted twice or missed. A transition whose transaction stayed open for more than a day is
missed too, and one open for more than 10 minutes under a database role that the service may not see in
`pg_stat_activity` (the service and `ddra-live` use one role).

One refresh reads at most one day, so after a long time without a scrape the counts catch up over several scrapes. If
only this read fails, such as on the 5 s statement timeout, the metric is left out of that answer and a warning is
logged; the other metrics stay and `ddra_database_up` stays 1.

Cost, measured on a Mac with Postgres 19 in Docker, on a seeded database of 200,000 ended runs over 90 days and
2,000,000 audit rows: the whole database read for `/metrics` took 46.5 ms (median of 20) with these counts and
34.3 ms without. With all 90 days still to read, the counts caught up in 91 refreshes, 34.7 ms each (median; the
slowest 48.2 ms), for this read alone.

#### Scrape /metrics from another host or container

A Prometheus server on the same host can scrape `127.0.0.1:8000` with no setting. Prometheus sends the target's name
as Host, so any other target, such as `ddra:8000`, gets 403 until that name is listed:

```sh
# comma list; restart the service after a change
DDRA_METRICS_HOSTS=ddra
```

In an env file keep a comment on its own line: systemd takes text after the value as part of it.

- An entry is one exact name or IP address, in any letter case, without a port: any port is accepted. An IPv6 address
  goes in brackets. `ddra` does not cover `ddra.example.com` or `ddra.` (trailing dot).
- A wildcard, a leading dot, a port, a URL or anything that is not a host name stops the start with an error that
  names the entry.
- It opens `/metrics` only. `/healthz` stays on the loopback names: a scraper does not need it, and the alert job sends
  `Host: 127.0.0.1` itself. The webhook endpoint has its signature check and is not affected.
- `X-Forwarded-Host` and `Forwarded` are never read. A request with two Host headers gets 403, on both endpoints.
- List only names that no outsider can point somewhere else in DNS. For a listed name the guard against rebinding is
  off ([THREAT_MODEL.md](THREAT_MODEL.md), T34).

The Host check is not access control: any client that reaches the port can write any Host. Keep the port on loopback
or a private network. The compose example is in
[deploy/compose/README.md](../deploy/compose/README.md#prometheus).

## Settings, the GitHub App and run behaviour (any host)

Moved here from the README on 2026-12-16. These apply to `ddra-serve` and `ddra-live` wherever they run, not only
on one Mac.

### Tests and benchmark runs

The test suite reads no settings and needs no `.env`. `DDRA_REQUIRE_DOCKER=1` makes a missing Docker daemon fail the
sandbox, e2e and kill tests instead of skipping them (CI sets it). `ddra-bench run` writes its records to
`.cache/bench-runs/<UTC timestamp>/` (or `--out <folder>`; `DDRA_WORK_DIR` moves `.cache`). Score them with
`uv run ddra-bench score <that folder>`. `uv run pytest` makes no network access by default: the tests that need the
real cases built skip unless `DDRA_REAL_CASES=1`, and the real cases are built under `DDRA_WORK_DIR` (default
`./.cache`). `ddra-bench run --suite real --cases <id>` builds only the named cases, so a mined-only run does not need
DepBench; a missing DepBench dataset names `ddra-bench cases fetch`. The benchmark CLIs read `ANTHROPIC_API_KEY` from the environment only.

A paid run refuses to start on uncommitted code: a changed tracked file, or an untracked file under `src/`,
`scripts/` or `benchmarks/` that `.gitignore` does not cover. It also refuses when git cannot read the checkout's
`.git`. This covers `ddra-bench run` and `ddra-bench injection` with a `claude-*` agent, `ddra-bench shadow repair`
(when paid repair is on), and the live e2e matrix with a real-model scenario. Commit the changes.
`--allow-dirty` runs anyway, prints a banner, and stamps each record with `dirty_diff`, a hash of the changes
([EVALUATION.md](EVALUATION.md#commands)). The $0 agents are not checked, and neither is an installed copy (no
`.git` above it, or under `site-packages`).

### Python projects: what the tests see

The project itself is never installed, because that would run its build code. Its tests import it from the checkout.
After the install the service adds the project's own name and version, so `importlib.metadata.version("<project>")`
works. There is nothing to set.

- It is done for a project that uv would install (`editable = "."` in `uv.lock`), or a pip project with a
  `[build-system]` table, whose `[project]` table has a name and a version.
- A version listed under `dynamic` shows as `0.0.0+ddra.unknown`. A test that checks the real number fails on the base
  branch too, and the run ends `base_already_red`.
- A project with a dynamic version whose code has a fallback (`except PackageNotFoundError: ...`) now gets the marker
  instead of its fallback. If its code cannot use the marker as a version, the base branch may fail and the run ends
  with a person.
- If the packages install but this write fails, the run ends `NEEDS_HUMAN` (`metadata_write_failed`).
- Entry points are not added. Console commands and plugins that the project declares are not found.
- Compiled or generated files (`_version.py`, a Rust or C extension) are not made.

### Settings

`ddra-serve` and `ddra-live` read one set of settings (`src/ddra/core/config.py`): the environment
variables, then `.env` in the working directory, then `~/.config/ddra/ddra.env`. With `DDRA_ENV_FILES=none`
(set by the Linux units and the compose file) only the environment is read: the service's user owns both files there.
`.env.example` lists these settings with their defaults; a blank value means the default. `ANTHROPIC_API_KEY` may sit in
`.env`: it is read as a secret and passed to the SDK, never logged.

Both refuse to start when a `DDRA_*` name is unknown, in the environment or in one of those files. The error names it,
where it was found and the closest known name, never the value. A blank value passes. The names other ddra commands,
the compose file and the tests use are known too (`src/ddra/core/setting_names.py`).

`ddra-serve` refuses to start, with one error naming each missing setting, until it has:

- the App's id, slug and private key (`DDRA_GITHUB_APP_ID`, `DDRA_GITHUB_APP_SLUG`, `DDRA_GITHUB_PRIVATE_KEY_PATH`, or
  the key in the Keychain), and `ANTHROPIC_API_KEY`;
- `DDRA_WEBHOOK_SECRET`, in webhook mode only. Poll mode (`DDRA_INGEST=poll`) does not need it;
- a repo list: `DDRA_REPOS` or `DDRA_REPO_SETTINGS`;
- `DDRA_BUDGET_USD_PER_DAY`. It has no default.

#### The model, its price and the fallback

`ddra-serve` and `ddra-live` refuse to start when `DDRA_MODEL` (or `--model`) has no price in ddra's price file
(`src/ddra/pricing/`). The error names the model and the models that have a price. Set one of those: without a price ddra
cannot hold the calls to your caps. A price for another model comes with a new ddra release. The check reads that file
only and calls nothing.

When the service refuses to start, runs in flight stay where they are in the database. Nothing is ended, pushed or
lost: correct the setting, start again, and they go on from their recorded steps. Meanwhile no approval, CI result or
reject is read, and a deadline that passes in that time counts.

`DDRA_MODEL_FALLBACK` (default `true`): when the model declines a call, the API may answer with another Anthropic model.
This is a beta of the API. With `false`:

- neither the beta header nor the `fallbacks` field is sent, and only `DDRA_MODEL` answers;
- a declined call stays declined, so more runs can end with a person (`agent_refusal`);
- each call reserves one attempt against the caps, not two.

You can change it while runs are in flight. A call reserved before the restart makes no more attempts than were reserved
for it. A run whose recorded conversation holds a fallback model's answer goes on without the model's recorded thinking,
which the API would refuse. Do not turn it off and on again while such a run is in flight: the API may refuse the
run's next call, and the run then ends `internal_error:BadRequestError`. This was tested with a scripted API, not with
the real one. `ddra-shadow` and the benchmarks do not read this setting.

These variables are not in `.env.example`. Set them in the environment of the command: they are not read from `.env`.

| Variable | Read by | What it does |
|---|---|---|
| `DDRA_ENV_FILES` | every command that reads the settings | `none`: read no env file, only the environment. Unset: both files are read. |
| `DDRA_DATABASE_URL_FILE` | `ddra-serve`, `ddra-admin`, `ddra-alert`, `ddra-offhost` | A file that holds `DDRA_DATABASE_URL`. Set one of the two, not both. The same works for `ANTHROPIC_API_KEY_FILE`, `DDRA_WEBHOOK_SECRET_FILE` and `DDRA_BACKUP_S3_SECRET_ACCESS_KEY_FILE`. |
| `DDRA_BACKUP_DIR` | `ddra-serve`, `ddra-alert`, `ddra-offhost` | The backups folder. Unset: `ddra-alert` does not check backups; the other two use the Mac's folder. |
| `DDRA_ALERT_COMMAND` | `ddra-alert` | A command that gets the alert text on stdin. It is run without a shell. `ddra-alert` needs this or the webhook URL. |
| `DDRA_ALERT_WEBHOOK_URL` | `ddra-alert` | Gets a POST of `{"text": ...}`. |
| `DDRA_ALERT_TITLE` | your alert command | Not a setting: `ddra-alert` sets it to the alert's title for `DDRA_ALERT_COMMAND`. |
| `DDRA_ALERT_HEARTBEAT_URL` | `ddra-alert` | A dead-man URL, called at the end of each pass, except when an alert could not be sent or recorded ([LINUX.md](LINUX.md#alerts)). |
| `DDRA_ALERT_STATE` | `ddra-alert` | The file that remembers sent alerts. Default `/var/lib/ddra/alerts-sent.json`. |
| `DDRA_ALERT_DISK_PATHS` | `ddra-alert` | Paths separated by colons: an alert when one has less than 10% free. Unset: no check. |
| `DDRA_HEALTHZ_URL` | `ddra-alert` | Default `http://127.0.0.1:8000/healthz`. |
| `DDRA_OTLP_ENDPOINT` | `python -m ddra.core.trace_export` | The OTLP/HTTP collector that span files are sent to. Or pass `--endpoint`. |
| `DDRA_OTLP_HEADERS` | the same | Extra headers, as `name=value,name=value`. |

`DDRA_ANTHROPIC_API_KEY` is read as another name for `ANTHROPIC_API_KEY`. Some variables are for tests and benchmarks
only: `DDRA_FAILPOINT` (the kill tests), `DDRA_DEPBENCH_DIR` ([DEPBENCH.md](DEPBENCH.md)), and `DDRA_SHADOW_PAID`,
`DDRA_SHADOW_NIGHT_USD` and `DDRA_SHADOW_CASE_USD` ([SHADOW.md](SHADOW.md)).

**1. Create the GitHub App** (once; two clicks in the browser):

```sh
uv run ddra-setup-app owner/repo --webhook-url https://<your host>/webhooks/github
```

With `--webhook-url` (or `DDRA_WEBHOOK_URL`) the App gets a webhook subscribed to the events the service routes:
`check_run`, `check_suite`, `issue_comment`, `pull_request`, `pull_request_review`, `workflow_run`. Its permissions
are contents and pull requests write, and issues, checks, statuses, actions and metadata read. Issues read is
needed to receive the approval comment (`issue_comment`); the PR comments are posted and edited under pull
requests write. This is tested on the fake GitHub only and is unproven live with a real App. An App created
earlier keeps its old permission (issues write) until you change it in the App's settings. GitHub generates the webhook secret; the command writes `DDRA_GITHUB_APP_ID`,
`DDRA_GITHUB_APP_SLUG`, `DDRA_GITHUB_PRIVATE_KEY_PATH` and `DDRA_WEBHOOK_SECRET` to `~/.config/ddra/ddra.env`
(mode 0600; the key itself goes to `~/.config/ddra/app.pem`) and never prints the secret or the key. With `--status-check` it also asks
for checks write ([The status check](#the-status-check)); without it the permissions are the ones above. Without
`--webhook-url` the App has no webhook, which is enough for `ddra-live`. Then install the App on that one repo only
(the command prints the link).

**2a. One PR, polling** (as in the live runs in [RESULTS.md](RESULTS.md#live-real-dependency-prs-on-github); no public URL needed):

```sh
DDRA_REPOS=ivgenich/ddra-scratch uv run ddra-live ivgenich/ddra-scratch 1
```

`ddra-live` works only on a listed repo, like the service: `DDRA_REPOS` (here on the command line, or in
`ddra.env`) or the settings file. It refuses any other repo before it calls GitHub, and it does not start with
neither set. A listed repo's approvers, push policy and daily caps apply ([SETTINGS.md](SETTINGS.md)).
Set the list inline or with `export` only on a trial host with no list in `ddra.env`; otherwise use the service's settings ([RUNBOOK.md](RUNBOOK.md#start-a-run-by-hand-with-ddra-live)). An inline list replaces the one in `ddra.env` for that command: the pending runs of other repos it recovers are then unlisted, and nobody can approve them until they are listed again.

**2b. The webhook service:**

```sh
uv run ddra-serve --port 8000    # GitHub must reach POST /webhooks/github (a reverse proxy or a relay)
```

The service works only on the repos you list, in both modes: `DDRA_REPOS`, or the per-repository settings file
`DDRA_REPO_SETTINGS` with a push policy and daily budgets per repo and per account ([SETTINGS.md](SETTINGS.md)).
It refuses to start with neither. GitHub does not send a failed delivery again on its own. The webhook service also
lists the open PRs of the allowed repos at start and then every `DDRA_WEBHOOK_CATCH_UP_S` seconds (default 900; 0 turns it off),
so a lost delivery that would start a run still starts it. A head delivered both ways starts one run. A lost
comment was caught up live (see "Catch-up after sleep"); a lost run-starting delivery is tested on the fake GitHub
only.

Both resume unfinished runs after a restart, and both honour the same settings: model, `DDRA_MODEL_FALLBACK` and `DDRA_EFFORT`,
`DDRA_PUSH_POLICY` (`approve_first`, the default, or `auto`; a repo in the settings file can narrow it, never widen it; `auto` is turned off for
every ecosystem, so every run still waits for an approval, because a test file can forge the per-test results
([THREAT_MODEL.md](THREAT_MODEL.md#auto-is-off)); a run that recorded `auto` before this change keeps that route),
`DDRA_AUTO_RULE` (`off`, the default; leave it off: `pristine_canary` is a rule still under review, with a known
limit, [THREAT_MODEL.md](THREAT_MODEL.md#the-auto-rule-off)),
the per-run limits
`DDRA_BUDGET_USD_PER_RUN`, `DDRA_MAX_LLM_CALLS` and `DDRA_MAX_TOOL_CALLS` (defaults $2, 25, 60), the
`DDRA_BUDGET_USD_PER_DAY` (all runs together over the last 24 hours, required by `ddra-serve`; the settings file
adds caps per account and per repo under it), the repo list or settings file, and `DDRA_WORK_DIR`. `ddra-live` falls back
to an older `~/.config/ddra/app.json` when no `DDRA_GITHUB_APP_ID` is set.

**What the PR sees.** A proposal comment with the diff and its hash (approve-first), our one commit after a
writer approves, and, when the run ends, an outcome section added on top of the same comment (end state, reason
code, our commit; approvals no longer read), with the proposal kept below it. A run that ends `NEEDS_HUMAN` (or `FAILED` from a bug) after checkout but
before posting a proposal posts one hand-over comment instead: state, reason, next step, and the patch it made
folded under "not pushed", with no approve line. If the agent could change no JS or TS file because the search of the
test configs reached a limit ([THREAT_MODEL.md](THREAT_MODEL.md), "Config files"), a note in it names the limit. Endings before checkout and outages post nothing; their reason
code is in `repair_runs` and the run's audit events. A run checks again when it loads the PR that the PR is not
from a fork and was opened by an update bot (Dependabot, Renovate or one listed for the repo,
[SETTINGS.md](SETTINGS.md#update-bots)); if not, it ends `NEEDS_HUMAN fork_pr` or `not_a_bump_pr`
before any work. Under `approve_first` the PR is read again before the proposal: a PR closed or merged during the
repair ends `CANCELLED pr_closed_during_repair`, and a moved head ends the run as superseded
(`head_moved_during_repair`); neither gets a proposal.

Under `approve_first`, two findings become a warning instead of a block: a changed expected value in an existing
test assertion (`expected_value_changed`) and a file that uses the bumped package left as it was
(`untouched_importer`). The warning is shown above the patch hash in the proposal and names each file and its
lines; the patch can still be approved. A third alert, "This patch edits only files that look like tests, by folder
or name", is a note and never blocks. If none of them is shipped code, the code runs as it did before the patch, so
check that the tests did not become weaker. The warning is not part of the hashed patch. Every other finding blocks
(`NEEDS_HUMAN`). Under `auto` all findings would block, but `auto` is off for every ecosystem, so every run takes
the approval route and these two findings are warnings.

**npm test results, one by one** (since 2026-12-16). For an npm repo whose `scripts.test` starts jest, vitest, mocha
or node:test directly, every check runs `npm test` with a reporter and a guard of ours added (npm runs the repo's
own script, with npm's own environment), and the verify checks compare each test's result on base, head and head +
patch. The approver may see new findings (`test_outcome_regressed`, `target_test_not_passing`, `test_count_reduced`,
`test_runner_tampered`), and, next to a clean comparison, `test_skip_added`, `test_file_deleted` and
`process_exit_added` as warnings instead of blocks (as for Python). The check's evidence rows (`check_output`) keep
each report and `results_from_workers`: true means the results came from worker or child processes, which the guard
does not check. The check never changes the tests' own pass or fail (the exit code): with no report it runs plain
`npm test` again and takes its exit code. That costs a second run of the suite (up to twice the check time limit)
once per run: after a check with no report, later checks of the same run in the same process run plain `npm test`
only. A report on base but not after the bump or the patch is a warning
(`npm_report_missing`), not a block. Colour codes are taken out of the test output the agent and the approver read.
Other npm repos keep the old check, and the proposal says why: a script, chain or workspace
(`not_available_script_runner`), a coverage tool such as nyc or c8 (`not_available_coverage_wrapper`), or no report
from our reporter on the base branch (`not_available_no_base_report`, for example an older runner). This is evidence
for the approver only ([THREAT_MODEL.md](THREAT_MODEL.md#the-npm-per-test-check-is-evidence-only)); it never allows
a push.

An approval (or a reject) counts only if it was posted after the proposal comment of this run. A run never takes
an older proposal as its own, even one with the same run id and hash (a new run on a fresh database gets the same
id): it posts its own, and replies to the old one do not count. So after a database is lost or reset, a writer
approves again. A crash and resume of the same run keeps its proposal, so an approval given before the crash still
counts. A review ends the run approved only if GitHub dated it after this run's proposal.

Right before the push, the approval is read again: the same hash, the approver's write access, the same head, and
posted after this run's proposal. The PR's author is checked just before that: if its bot left the list, the run
ends `NEEDS_HUMAN not_a_bump_pr`.
If it was withdrawn, the run ends `NEEDS_HUMAN approval_withdrawn` (a `/ddra reject` ends it `rejected_by_human`).
Since ddra-11 each retry after an unclear write reads it again too, before it writes: a reject, or an approval that
no longer counts, stops the retries and ends the run `NEEDS_HUMAN approval_withdrawn_during_publish` (the earlier
write may have landed, so check the PR's commits); a moved head does not stop them, since the publisher reconciles
it and never writes on a moved branch. A crash between a read and the write replays the recorded read. If GitHub's answer to our write is lost and the branch is back on the expected head, the retry
first reads the repo's activity log for force pushes on the branch: a commit of ours that was pushed away ends
`NEEDS_HUMAN publish_commit_removed`, and a log that cannot be read ends `NEEDS_HUMAN publish_reconcile_unavailable`
instead of pushing. The activity-log check is tested on the fake
GitHub only and is unproven against the real API.

If GitHub auto-merge is armed on the PR, the run
does not push: it ends `NEEDS_HUMAN auto_merge_enabled`. Armed after our push, the CI or review wait sees it at its
next poll and ends the same way, but GitHub may already have merged a PR whose CI was green. A repo with no CI for
our commit ends `NEEDS_HUMAN no_ci` after a 120 s pause. A PR with merge conflicts gets no CI from GitHub: the run
reads that before the push (and in the CI wait) and ends `NEEDS_HUMAN merge_conflict`. Every outcome also gives one
fixed next step for its reason, written in code (`src/ddra/approval/next_steps.py`), never by the model.

**Endings.** An outage is waited out: a model or GitHub read that keeps failing is retried after durable sleeps for
about 27 minutes, then the run ends `FAILED model_unavailable` or `github_unavailable`. A model call refused for the
key, the credit, a spend limit or the model id is not waited out: the run ends `FAILED model_refused` at once, with no
hand-over comment (`src/ddra/workflows/model_refusal.py`). A lost database connection
in a step that cannot be run twice (the proposal post) ends the run `FAILED database_unavailable`, with no hand-over
that blames an internal error. An unexpected error ends a
run so a bug never blocks its PR: `FAILED` with reason `internal_error:<type>` if nothing reached the branch (or
`checkout_refused`, `github_refused`, `repo_moved` or `sandbox_failed`, when the repo or the setup caused it),
`NEEDS_HUMAN` if the ledger shows a commit was pushed or attempted (with the commit sha when known), because
`FAILED` would free the PR for a second write. A lost database connection inside a step is waited out; after 120 s
the process exits and the step runs again on restart ([ARCHITECTURE.md](ARCHITECTURE.md), replay rule 7). A failed run's head does not get a second run from a webhook: a
new head, a close and reopen, or `ddra-live` starts one.

**Upgrades.** `APPLICATION_VERSION` (`src/ddra/workflows/dbos_setup.py`, now `ddra-11`) changes when a workflow's
steps change. After such a deploy the new process ends every run still in flight under the old version, including
runs waiting for an approval, as `FAILED workflow_version_retired` ([ARCHITECTURE.md](ARCHITECTURE.md#the-app-version-pin)).
Each such PR is told so on GitHub, once (see "Upgrade"). Deploy a version change when no run is waiting, or nudge
those PRs afterwards.

**The database is trusted.** DBOS stores workflow state with Python pickle: whoever can write to the database can
run code in the service. Keep Postgres reachable by the service only, and change the default password outside a
laptop ([DECISIONS.md](DECISIONS.md), "DBOS state is trusted").
