"""Run with v0.3.0's own Python, code and tests: fill its database the way v0.3.0 does. Frozen: v0.3.0 never
changes, so an update of from_last_release/seed.py for a newer release does not belong here.

    python seed.py <database_url> <fake_url_a> <fake_url_b> <work_dir>

- A whole run by the release's real workflow, approved and pushed, on fake GitHub A.
- Two runs in flight on fake GitHub B, their process stopped (SIGKILL): `pushed` waits for CI on the commit it
  pushed; `flight` waits for approval (the same pull request as the whole run, at another head).
- Webhook deliveries through the release's inbox: a run waiting for a place, one an outage ended, one a person must
  look at, a delivery that failed, one given up as dead, and one not processed yet.
- On the run the outage ended: an account id above 32 bits, a paid call, a call killed and tried again, and a
  reservation, with amounts that are not zero.
- The service's heartbeat.

No SQL here: every row comes from a function of the release. Prints the run ids and heads as JSON.
"""

import dataclasses
import json
import signal
import sys
import time
from pathlib import Path
from typing import Any
from unittest import mock

import psycopg

from ddra.agent.provider import Usage
from ddra.core.states import State
from ddra.storage import call_intents, heartbeat, inbox, runs, spend
from ddra.storage.db import Conn
from ddra.storage.inbox_processor import drain
from ddra.storage.inbox_sweep import sweep
from ddra.workflows.dbos_setup import APPLICATION_VERSION
from ddra.workflows.usage import record_usage
from tests.faults import humans, test_pr_kill
from tests.faults.humans import Maintainer
from tests.faults.round_worker import SCRIPT
from tests.integration import upgrade_worker as w

REPO = "acme/gadget"
PUSHED_REPO = "acme/pushed"
ACCOUNT = 5_000_000_001


def _opened(conn: Conn, number: int, base: dict[str, str] | None) -> None:
    """A delivery of an opened pull request. GitHub always sends a base; without one its processing fails."""
    head = {"sha": f"{number:040x}", "repo": {"full_name": REPO}}
    pull = {"number": number, "user": {"login": "dependabot[bot]"}, "base": base, "head": head}
    payload: dict[str, Any] = {"action": "opened", "repository": {"full_name": REPO}, "pull_request": pull}
    assert inbox.store(conn, delivery_id=f"delivery-{number}", event="pull_request", payload=payload)


def _process(conn: Conn) -> list[str]:
    done = drain(conn, lambda _run_id: None, lambda _run_id: None)
    conn.commit()
    return [d.action for d in done]


def _deliveries(conn: Conn) -> dict[str, str]:
    base = {"sha": "b" * 40}
    _opened(conn, 5, None)
    assert _process(conn) == ["failed"]
    assert sweep(conn, max_attempts=1, lease_s=0.0).dead == ["delivery-5"]
    for number in (1, 2, 3):
        _opened(conn, number, base)
    _opened(conn, 6, None)
    assert sorted(_process(conn)) == ["failed", "start_run", "start_run", "start_run"]
    ids = []
    for number in (1, 2, 3):
        run = runs.active_for(conn, REPO, number)
        assert run is not None
        ids.append(run.run_id)
    waiting, outage, person = ids
    _spend(conn, outage)
    runs.transition(conn, outage, State.FAILED, reason="github_unavailable")
    runs.transition(conn, person, State.NEEDS_HUMAN, reason="no_ci")
    _opened(conn, 4, base)  # stored, not processed: the service stopped
    conn.commit()
    return {"waiting": waiting, "outage": outage, "person": person}


def _spend(conn: Conn, run_id: str) -> None:
    assert runs.record_account(conn, run_id, ACCOUNT) == ACCOUNT
    paid, killed, reserved = (f"{run_id}:1:{turn}" for turn in (1, 2, 3))
    call_intents.begin_attempt(conn, call_key=paid, run_id=run_id, attempt="a", usd=0.654321)
    turn = dataclasses.replace(SCRIPT[0], usage=Usage(1200, 340, 56, 78))
    record_usage(
        conn, call_key=paid, request_id="req-1", run_id=run_id, turn=turn, usd=0.123456, pricing_version="seed"
    )
    call_intents.settle(conn, call_key=paid, attempt="a")
    for attempt in ("a", "b"):
        call_intents.begin_attempt(conn, call_key=killed, run_id=run_id, attempt=attempt, usd=0.234567)
    assert spend.reserve(conn, call_key=reserved, run_id=run_id, usd=0.345678, caps=()).allowed


def _whole_run(conn: Conn, fake_url: str, work: Path) -> str:
    run_id, pr = w.seed_run(conn, fake_url)
    proc = w.spawn(conn, fake_url, run_id, work, APPLICATION_VERSION, "seed-done")
    w.finish(proc, Maintainer(fake_url, w.PR), pr["head"], work, "seed-done")
    return run_id


def _pushed(conn: Conn, fake_url: str, work: Path) -> tuple[str, str]:
    """Approved and pushed, then stopped while it waits for CI. In a repo of its own: a pull request has one active
    run. The release's helpers name their repo in a constant."""
    with (
        mock.patch.object(humans, "REPO", PUSHED_REPO),
        mock.patch.object(test_pr_kill, "REPO", PUSHED_REPO),
        mock.patch.object(w, "REPO", PUSHED_REPO),
    ):
        run_id, pr = w.seed_run(conn, fake_url)
        human = Maintainer(fake_url, w.PR, done={"ci"})  # approves the proposal, leaves CI and the review alone
        proc = w.spawn(conn, fake_url, run_id, work, APPLICATION_VERSION, "seed-pushed")
        deadline = time.time() + 120
        while w.state(conn, run_id) != "AWAITING_CI":
            if proc.poll() is not None or time.time() > deadline:
                proc.kill()
                raise AssertionError(f"no push:\n{w.logs(work, 'seed-pushed')}")
            human.step(pr["head"])
            time.sleep(0.2)
    time.sleep(1.5)  # a CI poll or two: the run is parked in its durable wait
    proc.send_signal(signal.SIGKILL)
    assert proc.wait(10) == -signal.SIGKILL
    return run_id, pr["head"]


def main() -> None:
    url, fake_a, fake_b, work_dir = sys.argv[1:5]
    work = Path(work_dir)
    with psycopg.connect(url) as conn:
        heartbeat.beat(conn, version=APPLICATION_VERSION, ingest="webhook", started=True)
        ids = _deliveries(conn)
        done = _whole_run(conn, fake_a, work)
        pushed, pushed_head = _pushed(conn, fake_b, work)
        flight, pr = w.seed_run(conn, fake_b)
        proc = w.spawn(conn, fake_b, flight, work, APPLICATION_VERSION, "seed-flight")
        w.kill_while_awaiting_approval(conn, flight, proc, work, "seed-flight")
        assert w.state(conn, pushed) == "AWAITING_CI"  # the last process recovered it into the same wait
    ids |= {"done": done, "pushed": pushed, "pushed_repo": PUSHED_REPO, "pushed_head": pushed_head}
    print(json.dumps(ids | {"flight": flight, "head": pr["head"]}))


if __name__ == "__main__":
    main()
