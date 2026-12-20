"""The active-run limit in the database: which runs wait, how many do work, and moving the oldest from one to the other.

A run made from an inbox delivery is created waiting (repair_runs.waiting, migration 0003): its row exists, its
workflow does not. admit() takes the oldest waiting runs, by creation time, while fewer than the limit are doing
work, and marks them not waiting in one transaction. The caller starts their workflows after the commit. A crash
between the two leaves runs that are not waiting and have no workflow: the drainer's resume pass starts those, as it
always did for a crash between a run's commit and its start. Starting twice attaches to the existing workflow.

"Doing work" is a run that is not waiting, not ended, and in a state before the proposal: RECEIVED, PREFLIGHT,
REPAIRING or VERIFYING. A run that waits for approval, CI or a review does no sandbox or model work, so it holds no
place. The work state comes from the run row, which the workflow moves itself: no workflow code reads the limit.
"""

import json
from collections.abc import Callable

from ddra.core.states import State
from ddra.storage.db import Conn

WORK_STATES = (State.RECEIVED, State.PREFLIGHT, State.REPAIRING, State.VERIFYING)
LOCK = "ddra:admission"  # hashtext() of this: one admission pass at a time, across processes


def working(conn: Conn) -> int:
    """Runs doing work now (see the module docstring)."""
    row = conn.execute(
        "SELECT count(*) FROM repair_runs WHERE NOT terminal AND NOT waiting AND state = ANY(%s)",
        ([s.value for s in WORK_STATES],),
    ).fetchone()
    return int(str(row[0])) if row else 0


def waiting(conn: Conn) -> list[tuple[str, str]]:
    """(run id, repo) of every waiting run, oldest at the front."""
    rows = conn.execute(
        "SELECT run_id, repo FROM repair_runs WHERE waiting AND NOT terminal ORDER BY created_at, run_id"
    ).fetchall()
    return [(str(r[0]), str(r[1])) for r in rows]


def admit(conn: Conn, limit: int | None, allowed: Callable[[str], bool] | None = None) -> list[str]:
    """Mark the oldest waiting runs not waiting, so at most `limit` do work (None: no limit), and commit. Returns
    their ids, oldest at the front; the caller starts their workflows. A waiting run whose repo `allowed` refuses stays
    waiting and takes no place: it starts if the repo is listed again."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (LOCK,))
        chosen = _choose(conn, limit, allowed)
        if chosen:
            conn.execute("UPDATE repair_runs SET waiting = false WHERE run_id = ANY(%s)", (chosen,))
            for run_id in chosen:
                conn.execute(
                    "INSERT INTO audit_events (run_id, kind, data) VALUES (%s, 'admitted', %s)",
                    (run_id, json.dumps({"limit": limit})),
                )
    conn.commit()  # also ends a transaction the caller had open, so the lock never outlives this call
    return chosen


def _choose(conn: Conn, limit: int | None, allowed: Callable[[str], bool] | None) -> list[str]:
    free = None if limit is None else limit - working(conn)
    chosen: list[str] = []
    for run_id, repo in waiting(conn):
        if free is not None and len(chosen) >= free:
            break
        if allowed is None or allowed(repo):
            chosen.append(run_id)
    return chosen


def take(conn: Conn, run_id: str) -> bool:
    """Mark a waiting run not waiting because a process starts its workflow itself (ddra-live), and commit. Under the
    admission lock, so it counts as doing work before the next admission pass. True if it changed; else a no-op."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (LOCK,))
        row = conn.execute(
            "UPDATE repair_runs SET waiting = false WHERE run_id = %s AND waiting AND NOT terminal RETURNING run_id",
            (run_id,),
        ).fetchone()
        if row is not None:
            conn.execute(
                "INSERT INTO audit_events (run_id, kind, data) VALUES (%s, 'admitted', %s)",
                (run_id, json.dumps({"by": "ddra-live"})),
            )
    conn.commit()
    return row is not None


def wait_again(conn: Conn, run_id: str) -> bool:
    """Put an admitted run whose workflow never started back to waiting, and commit. For a run whose repo left the
    allowlist: it would otherwise count as doing work for good. True if it changed. The caller has checked that no
    workflow exists; a run that moved past RECEIVED has one, so only RECEIVED rows change."""
    with conn.transaction():
        row = conn.execute(
            "UPDATE repair_runs SET waiting = true WHERE run_id = %s AND NOT waiting AND NOT terminal AND state = %s"
            " RETURNING run_id",
            (run_id, State.RECEIVED.value),
        ).fetchone()
        if row is not None:
            conn.execute(
                "INSERT INTO audit_events (run_id, kind, data) VALUES (%s, 'waiting_again', %s)",
                (run_id, json.dumps({"why": "repo_not_allowed"})),
            )
    conn.commit()
    return row is not None


def is_waiting(conn: Conn, run_id: str) -> bool:
    row = conn.execute("SELECT waiting FROM repair_runs WHERE run_id = %s", (run_id,)).fetchone()
    return bool(row and row[0])
