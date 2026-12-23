"""The active-run limit in the database: which runs wait, how many do work, and moving the oldest from one to the other.

A run made from an inbox delivery is created waiting (repair_runs.waiting, migration 0003): its row exists, its
workflow does not. admit() takes the oldest waiting runs, by creation time, while fewer than the limit are doing
work, and marks them not waiting in one transaction. The caller starts their workflows after the commit. A crash
between the two leaves runs that are not waiting and have no workflow: the drainer's resume pass starts those, as it
always did for a crash between a run's commit and its start. Starting twice attaches to the existing workflow.

"Doing work" is a run that is not waiting, not ended, and in a state before the proposal: RECEIVED, PREFLIGHT,
REPAIRING or VERIFYING. A run that waits for approval, CI or a review does no sandbox or model work, so it holds no
place. The work state comes from the run row, which the workflow moves itself: no workflow code reads the limit.

A waiting run whose repo is off the allowlist is parked, not late. Each change is an audit event: `waiting_unlisted`
when admit() first finds its repo unlisted (or `waiting_again` from wait_again), `waiting_listed` when the repo is
listed again. The alert jobs read them (mac/report.py) to tell a parked run from a stalled one, and to count a wait
from when the run could start. admit() reads the audit table only when a waiting run is left over.

A waiting run whose daily cap has no room for a whole run is held (storage/cap_room.py says which cap). It takes no
place, so runs behind it whose caps have room start before it, and it keeps its own place in the order. It is a waiting
run like any other: nothing but the admission starts it, and when it starts, its workflow reads the PR then (closed,
head moved). Its audit events are `waiting_capped` (which cap, and since when a cap has held it) and `waiting_uncapped`
(room again, but no place under the limit yet).
"""

import json
import logging
from collections.abc import Callable

from ddra.core.states import State
from ddra.storage.cap_room import CapGate, Room
from ddra.storage.db import Conn
from ddra.storage.spend_scope import Cap

log = logging.getLogger(__name__)
WORK_STATES = (State.RECEIVED, State.PREFLIGHT, State.REPAIRING, State.VERIFYING)
UNLISTED = ("waiting_again", "waiting_unlisted")  # the latest of PARKING is one of these: parked, repo unlisted
CAPPED = "waiting_capped"  # the latest of PARKING is this: held by a daily cap
UNCAPPED = "waiting_uncapped"
PARKING = ("admitted", *UNLISTED, "waiting_listed", CAPPED, UNCAPPED)
SETTLE_S = 600.0  # a hold, a release or a change of cap is recorded only when the one before is this old
SAME_WAIT_S = 6 * 3600.0  # a hold that returns this soon after a release is the same wait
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


def admit(
    conn: Conn, limit: int | None, allowed: Callable[[str], bool] | None = None, gate: CapGate | None = None
) -> list[str]:
    """Mark the oldest waiting runs not waiting, so at most `limit` do work (None: no limit), and commit. Returns
    their ids, oldest at the front; the caller starts their workflows. A waiting run whose repo `allowed` refuses stays
    waiting and takes no place: it starts if the repo is listed again. So does a run held by a daily cap (`gate`; None:
    no cap holds a run), until the cap has room."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (LOCK,))
        chosen = _choose(conn, limit, allowed, gate)
        if chosen:
            conn.execute("UPDATE repair_runs SET waiting = false WHERE run_id = ANY(%s)", (chosen,))
            for run_id in chosen:
                conn.execute(
                    "INSERT INTO audit_events (run_id, kind, data) VALUES (%s, 'admitted', %s)",
                    (run_id, json.dumps({"limit": limit})),
                )
    conn.commit()  # also ends a transaction the caller had open, so the lock never outlives this call
    return chosen


def _choose(conn: Conn, limit: int | None, allowed: Callable[[str], bool] | None, gate: CapGate | None) -> list[str]:
    found = waiting(conn)
    if not found:
        return []
    free = None if limit is None else limit - working(conn)
    room = Room(conn, gate) if gate is not None else None
    chosen: list[str] = []
    left: list[tuple[str, bool, Cap | None]] = []  # (run id, repo listed, the cap that holds it): keeps waiting
    for run_id, repo in found:
        listed = allowed is None or allowed(repo)
        cap = room.full(repo) if room is not None and listed else None
        if listed and cap is None and (free is None or len(chosen) < free):
            chosen.append(run_id)
            if room is not None:
                room.take(repo)
        else:
            left.append((run_id, listed, cap))
    _mark_parked(conn, left)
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


def _mark_parked(conn: Conn, left: list[tuple[str, bool, Cap | None]]) -> None:
    """Record when what keeps a run waiting changes: its repo left or rejoined the allowlist, or a daily cap holds it
    or has room again (module docstring). One read for all runs, and a write only on a change. Spend moves with every
    call, so near a full cap a hold can come and go from pass to pass: a change is recorded only when the
    one before is SETTLE_S old, and a hold that returns within SAME_WAIT_S keeps the time it began."""
    if not left:
        return
    rows = conn.execute(
        "SELECT DISTINCT ON (run_id) run_id, kind, data->>'cap', coalesce(data->>'since', created_at::text),"
        " extract(epoch FROM now() - created_at)"
        " FROM audit_events WHERE run_id = ANY(%s) AND kind = ANY(%s) ORDER BY run_id, id DESC",
        ([r for r, _, _ in left], list(PARKING)),
    ).fetchall()
    last = {str(r): (str(kind), cap, str(since), float(str(age))) for r, kind, cap, since, age in rows}
    for run_id, listed, cap in left:
        kind, label, since, age = last.get(run_id, ("", None, "", 0.0))
        if not listed:
            if kind not in UNLISTED:
                _event(conn, run_id, "waiting_unlisted")
        elif cap is not None:
            if kind in (CAPPED, UNCAPPED) and age < SETTLE_S:
                continue
            if kind != CAPPED or label != cap.label:
                data = {"cap": cap.label, "kind": cap.kind}
                if kind == CAPPED or (kind == UNCAPPED and age < SAME_WAIT_S):  # the same wait goes on
                    data["since"] = since
                _event(conn, run_id, CAPPED, data)
                log.info("run %s: waits for the daily cap of %s ($%.2f)", run_id, cap.label, cap.usd)
        elif kind in UNLISTED:
            _event(conn, run_id, "waiting_listed")
        elif kind == CAPPED and age >= SETTLE_S:
            _event(conn, run_id, UNCAPPED, {"since": since})


def _event(conn: Conn, run_id: str, kind: str, data: dict[str, str] | None = None) -> None:
    conn.execute(
        "INSERT INTO audit_events (run_id, kind, data) VALUES (%s, %s, %s)", (run_id, kind, json.dumps(data or {}))
    )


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
