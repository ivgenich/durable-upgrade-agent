"""Kill -9 inside the admission, then restart: no waiting run is lost or started twice, and the waiting runs keep
their order. Real DBOS and Postgres; the workflow is a small stand-in for pr_run (tests/faults/admission_worker.py).
No Docker, no GitHub, $0."""

import os
import signal
import subprocess
import sys

import pytest

from ddra.core.states import State
from ddra.storage import admission, runs
from ddra.storage.db import Conn
from tests.helpers import db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"
LIMIT = 2


def _worker(conn: Conn, failpoint: str | None = None) -> int:
    env = {k: v for k, v in os.environ.items() if k != "DDRA_FAILPOINT"}
    if failpoint:
        env["DDRA_FAILPOINT"] = failpoint
    argv = [sys.executable, "-m", "tests.faults.admission_worker", db_url(conn), str(LIMIT)]
    done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=180, check=False)
    if failpoint is None:
        assert done.returncode == 0, done.stderr[-2000:]
    return done.returncode


def _starts(conn: Conn) -> set[str]:
    rows = conn.execute("SELECT run_id FROM admission_starts").fetchall()
    conn.commit()
    return {str(r[0]) for r in rows}


def _workflows(conn: Conn) -> dict[str, str]:
    """run id -> DBOS status of its one workflow (the run id is the workflow id, so a run has at most one)."""
    rows = conn.execute("SELECT workflow_uuid, status FROM dbos.workflow_status").fetchall()
    conn.commit()
    return {str(w): str(s) for w, s in rows}


def _waiting(conn: Conn) -> list[str]:
    found = [r for r, _ in admission.waiting(conn)]
    conn.commit()
    return found


def test_a_kill_in_the_admission_loses_no_run_and_starts_none_twice(conn: Conn) -> None:
    conn.execute("CREATE TABLE admission_starts (run_id text PRIMARY KEY, at timestamptz NOT NULL DEFAULT now())")
    ids = []
    for pr in range(1, 7):
        run = runs.create(conn, repo=REPO, pr_number=pr, head_sha=f"h{pr}", base_sha="b", waiting=True)
        assert run is not None
        ids.append(run.run_id)
    conn.commit()

    # Killed after the admission committed, before any start: two runs admitted, none started.
    assert _worker(conn, "admission.after_commit") == -signal.SIGKILL
    assert _waiting(conn) == ids[2:]
    assert _starts(conn) == set()
    assert _workflows(conn) == {}
    # The restart starts both (they are not waiting and have no workflow) and admits no one else.
    _worker(conn)
    assert _starts(conn) == {ids[0], ids[1]}
    assert _workflows(conn) == {ids[0]: "SUCCESS", ids[1]: "SUCCESS"}
    assert _waiting(conn) == ids[2:]

    # Two places free up: one run reaches its proposal, one ends.
    for state in (State.PREFLIGHT, State.REPAIRING, State.VERIFYING, State.AWAITING_APPROVAL):
        runs.transition(conn, ids[0], state)
    runs.transition(conn, ids[1], State.CANCELLED, reason="pr_closed")
    conn.commit()
    # Killed after one of the two starts: the restart attaches to that one and starts the other.
    assert _worker(conn, "admission.after_start") == -signal.SIGKILL
    between = _workflows(conn)
    assert ids[2] in between  # started before the kill
    assert ids[3] not in between  # never started
    assert _waiting(conn) == ids[4:]  # both were admitted before the kill
    _worker(conn)
    assert _starts(conn) == {ids[0], ids[1], ids[2], ids[3]}
    assert _workflows(conn) == {i: "SUCCESS" for i in ids[:4]}  # one workflow per run, each finished
    assert _waiting(conn) == ids[4:]
