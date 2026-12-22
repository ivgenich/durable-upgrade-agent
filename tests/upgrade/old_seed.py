"""Run with a release's own Python, code and tests: fill its database the way that release does.

    python old_seed.py <database_url> <fake_url_a> <fake_url_b> <work_dir>

- A whole run by the release's real workflow, approved and pushed, on fake GitHub A.
- The run in flight: the same pull request at another head, on fake GitHub B, stopped (SIGKILL) while it waits for
  approval.
- Webhook deliveries through the release's inbox: a run waiting for a place, one an outage ended, one a person must
  look at, and a delivery not processed yet.
- A model call the outage cut off between its reservation and its intent, and the service's heartbeat.

No SQL here: every row comes from a function of the release. Prints the run ids as JSON.
"""

import json
import sys
from pathlib import Path
from typing import Any

import psycopg

from ddra.core.states import State
from ddra.storage import heartbeat, inbox, runs, spend
from ddra.storage.db import Conn
from ddra.storage.inbox_processor import drain
from ddra.workflows.dbos_setup import APPLICATION_VERSION
from tests.faults.humans import Maintainer
from tests.integration import upgrade_worker as w

REPO = "acme/gadget"


def _opened(conn: Conn, number: int) -> None:
    head = f"{number:040x}"
    pull = {"number": number, "user": {"login": "dependabot[bot]"}, "base": {"sha": "b" * 40}}
    pull["head"] = {"sha": head, "repo": {"full_name": REPO}}
    payload: dict[str, Any] = {"action": "opened", "repository": {"full_name": REPO}, "pull_request": pull}
    assert inbox.store(conn, delivery_id=f"delivery-{number}", event="pull_request", payload=payload)


def _deliveries(conn: Conn) -> dict[str, str]:
    for number in (1, 2, 3):
        _opened(conn, number)
    drain(conn, lambda _run_id: None, lambda _run_id: None)
    conn.commit()
    ids = []
    for number in (1, 2, 3):
        run = runs.active_for(conn, REPO, number)
        assert run is not None
        ids.append(run.run_id)
    waiting, outage, person = ids
    assert spend.reserve(conn, call_key=f"{outage}:1:1", run_id=outage, usd=0.25, caps=()).allowed
    runs.transition(conn, outage, State.FAILED, reason="github_unavailable")
    runs.transition(conn, person, State.NEEDS_HUMAN, reason="no_ci")
    _opened(conn, 4)  # stored, not processed: the service stopped
    conn.commit()
    return {"waiting": waiting, "outage": outage, "person": person}


def main() -> None:
    url, fake_a, fake_b, work_dir = sys.argv[1:5]
    work = Path(work_dir)
    with psycopg.connect(url) as conn:
        heartbeat.beat(conn, version=APPLICATION_VERSION, ingest="webhook", started=True)
        ids = _deliveries(conn)

        done, pr = w.seed_run(conn, fake_a)
        proc = w.spawn(conn, fake_a, done, work, APPLICATION_VERSION, "seed-done")
        w.finish(proc, Maintainer(fake_a, w.PR), pr["head"], work, "seed-done")

        flight, pr = w.seed_run(conn, fake_b)
        proc = w.spawn(conn, fake_b, flight, work, APPLICATION_VERSION, "seed-flight")
        w.kill_while_awaiting_approval(conn, flight, proc, work, "seed-flight")
    print(json.dumps({**ids, "done": done, "flight": flight, "head": pr["head"]}))


if __name__ == "__main__":
    main()
