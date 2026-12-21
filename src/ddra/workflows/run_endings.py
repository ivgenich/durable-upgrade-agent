"""Ending a run after an unexpected error: FAILED only if the run never touched the branch, else a human.

Lives outside storage/runs.py because it reads the action ledger: storage does not import publish.
"""

from ddra.core.states import TERMINAL, State
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage import runs
from ddra.storage.db import Conn


def end_after_error(conn: Conn, run_id: str, reason: str, detail: str) -> tuple[State, str] | None:
    """End a run that hit an unexpected error. FAILED frees the PR for a fresh run, so it is only used when the run
    never touched GitHub's branch: with any ledger row (a confirmed, unknown or attempted commit) the run hands over
    to a human instead. Returns (state, reason), or None if the run had already ended.

    The run row is locked first (in the caller's transaction, released at its commit): a publisher's PUBLISHING
    move or ledger write in flight is seen, or waits for this ending. No DBOS step is added or moved."""
    conn.execute("SELECT 1 FROM repair_runs WHERE run_id = %s FOR UPDATE", (run_id,))
    run = runs.get(conn, run_id)
    if run is None or run.state in TERMINAL:
        return None
    entries = ledger.for_run(conn, run_id)
    confirmed = next((e.result_sha for e in entries if e.status is Status.CONFIRMED and e.result_sha), None)
    if confirmed is not None:
        target, why, data = State.NEEDS_HUMAN, "internal_error_after_push", {"commit": confirmed}
    elif entries or run.state is State.PUBLISHING:
        target, why, data = State.NEEDS_HUMAN, "internal_error_during_publish", {}
    else:
        target, why, data = State.FAILED, reason, {}
    runs.transition(conn, run_id, target, reason=why, data={"error": reason, "detail": detail, **data})
    return target, why
