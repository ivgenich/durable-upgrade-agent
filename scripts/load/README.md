# Burst test

Measures how the service behaves when many failing bot PRs arrive at once. It costs $0: the model is scripted
and GitHub is the fake from `tests/fakes`. Nothing is written to real GitHub.

## What runs

- **The service**: `scripts/load/service.py`. It is the real app factory (`ddra.app.main.create_app`), the real
  DBOS engine, uvicorn and Postgres, in webhook mode, as `ddra-serve` runs it. Only the outside world is swapped:
  the fake GitHub over HTTP, and the scripted model (`scripts/load/script.py`, the `rename_api` case from
  `tests/e2e/test_pr_flow.py`). The webhook catch-up poller is on (15 min) and lists the fake too.
- **The sandbox**: the real Docker sandbox by default. `--sandbox stub` swaps it for
  `scripts/load/stub_sandbox.py`: no Docker; each check holds a check slot for `--stub-check-s` seconds
  (default 0.5) and each install sleeps as long without a slot, as the real install takes none. Stub numbers
  measure the service around the sandbox, not sandbox work.
- **The fake GitHub**: `tests/fakes/serve.py`, in its own process. Its journal times every request.
- **The driver**: `scripts/load/burst.py`. It makes a fresh database, starts the fake and the service, seeds the
  PRs, and sends one signed `pull_request` `opened` delivery per PR to `/webhooks/github`, spread over
  `--window-s`. Then it sends the leading `--repeats` deliveries again with the same delivery id, as GitHub does on
  a redelivery. It waits until every run has posted its proposal, samples for `--steady-s` more, collects, stops
  everything and drops the database.

A run with no human ends at `AWAITING_APPROVAL`: the proposal comment is posted and the run waits for
`/ddra approve`. That is the end state the test expects for every PR.

## What it records

`results/load/<date>-burst-<label>.json`:

- `summary.stages`: per-PR seconds from the delivery's send to: stored in the inbox, run row created, workflow
  started, `REPAIRING`, proposal (`AWAITING_APPROVAL`).
- `summary.slots`: every check-slot hold (`scripts/load/slot_log.py` wraps `check_limits.slot`): the wait for a
  slot and the hold, per check and summed per run.
- `summary.drain`: earliest send to last proposal, and proposals per minute.
- `summary.resources`: service RSS before, peak and steady (after the drain), the service's Postgres connections
  to the burst's database (the harness's own, named `ddra-load-harness`, are left out), service threads, peak
  PENDING workflows, peak slots in use (from `/metrics`), and with the real sandbox the Docker networks and
  running containers labelled `ddra=1`. One sample a second.
- `summary.api`: GitHub requests the fake saw, by route and outcome, peak per second and per minute, and the
  writes by kind.
- `summary.end_states`: whether every PR ended as one PR alone does: one run, `AWAITING_APPROVAL`, one proposal
  comment, no commit, every delivery stored once and processed, no dead inbox row, every webhook answered 202.
  `problems` lists each break.
- `summary.runs_not_as_expected`: each run not at `AWAITING_APPROVAL`, with its reason, the states it reached,
  its DBOS recovery attempts and the marker line of each comment on its PR.
- `summary.workflows`, `summary.ledger`, `summary.log` (warnings and errors from the service log, masked),
  `summary.docker_leftovers_after_stop` (real sandbox only), and `machine` (Mac model, CPU, RAM, Docker and
  Postgres versions).
- `summary.proposals_by`: how many PRs had their proposal within 60, 120, 180, 240, 300, 480 and 900 seconds.

Work files go to `.cache/load/<stamp>-<label>/` (named in `work_dir`): the service log, the fake's log, the slot
log, and `raw.json` with every send, every run's timestamps and every sample. They are not committed: thousands of
ids would trip `tests/unit/test_results_no_third_party.py`'s size rules.

## Run it

Postgres must be up and, for the real sandbox, Docker. The repo's own Postgres (`compose.yaml`) works; give a URL
that may create and drop databases. The driver never prints it.

```sh
docker compose up -d   # Postgres 19 on 127.0.0.1:55432 (user postgres, password ddra)
export DDRA_LOAD_ADMIN_URL=postgresql://postgres:ddra@127.0.0.1:55432/postgres

# The runs in docs/RESULTS-burst-1.md (each label once; -b is the same run again)
uv run python -m scripts.load.burst --prs 10 --repos 10 --label 10pr-real
uv run python -m scripts.load.burst --prs 50 --repos 10 --label 50pr-real
uv run python -m scripts.load.burst --prs 50 --repos 10 --label 50pr-real-b
uv run python -m scripts.load.burst --prs 50 --repos 10 --slots 4 --label 50pr-real-4slots
uv run python -m scripts.load.burst --prs 50 --repos 10 --slots 4 --label 50pr-real-4slots-b
uv run python -m scripts.load.burst --prs 50 --repos 10 --sandbox stub --label 50pr-stub
uv run python -m scripts.load.burst --prs 200 --repos 20 --sandbox stub --label 200pr-stub
# With the load limits (the service's defaults: 5 active runs per slot, 4 installs)
uv run python -m scripts.load.burst --prs 50 --repos 10 --label 50pr-real-limits
uv run python -m scripts.load.burst --prs 50 --repos 10 --slots 4 --label 50pr-real-4slots-limits
```

Other flags: `--window-s` (default 60; 0 sends all at once), `--repeats` (default 5), `--port` (service, default
8041), `--fake-port` (default 8042), `--timeout-s`, `--baseline-s`, `--steady-s`. `--slots` sets
`DDRA_MAX_CONCURRENT_CHECKS`, `--active-runs` sets `DDRA_MAX_ACTIVE_RUNS` and `--installs` sets
`DDRA_MAX_CONCURRENT_INSTALLS` (unset: the service's defaults, recorded under `config`).

After the stop, the driver removes the Docker volumes of the burst's own runs (a run waiting for approval keeps
its deps volume). It touches no other container or volume.

The summariser has unit tests: `uv run pytest tests/unit/load -q`.
