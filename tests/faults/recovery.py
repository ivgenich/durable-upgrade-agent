"""How long a kill-matrix restart takes to recover, read from durable records only (never from log text).

The harness takes `Restart.now()` just before it spawns the restarted process. After that process exits, `measure`
reads two times:

- recovery latency: restart -> the first DBOS step of the interrupted workflow that completed after the restart
  (`DBOSClient.list_workflow_steps`, `completed_at_epoch_ms`). Replayed steps keep their old record, so the first
  new completion is the first real work the new process did. The publisher kills run no workflow, so it does not
  apply to them.
- end-to-end recovery: restart -> the interrupted action is settled. What "settled" means per kill point is
  SETTLED below (also in docs/EVALUATION.md).

DBOS step times come from the worker's clock (the same host as the harness). Ledger and audit times come from
Postgres's clock (`now()`), which runs in a container: they are moved onto the host clock by the offset read with
`clock_timestamp()` at measure time. A value below 0 or above the restarted process's lifetime (plus 1 s for that
offset) is recorded as None, so a clock problem shows as "unmeasured" in the summary, never as a fake time.

These are times against the fake GitHub on one machine. Real GitHub adds network time to every call.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
from dbos import DBOSClient

from tests.faults.timing import MEASURES, times_log_path

Recorder = Callable[..., dict[str, Any]]  # the recovery_times fixture: measure, then record
SLACK_S = 1.0  # the clock-offset tolerance of the sanity bound


@dataclass(frozen=True)
class Settle:
    """Where a kill point's settling is recorded: an action-ledger row reaching CONFIRMED (`ledger`, key is the op
    key's suffix after the run id), a DBOS step completing (`step`, key is the step name), or a run transition
    (`transition`, key is the target state)."""

    source: str
    key: str
    what: str


_COMMIT = Settle("ledger", ":commit:1", "commit ledger row CONFIRMED (the write reconciled with the fake GitHub)")
_TURN = Settle("step", "model_turn_step", "the interrupted round's turn-1 model step recorded by DBOS")

SETTLED: dict[str, Settle] = {
    "publisher:publish.after_intent": _COMMIT,
    "publisher:publish.before_write": _COMMIT,
    "publisher:publish.after_write_before_ledger": _COMMIT,
    "publisher:publish.response_hang": _COMMIT,
    "round:round.after_first_check": _TURN,
    "round:round.before_usage_recorded": _TURN,
    "round:round.after_model_call": _TURN,
    "pr:pr.after_proposal_post": Settle(
        "step", "post_proposal_step", "proposal post reconciled by its marker, step output recorded by DBOS"
    ),
    "pr:publish.after_write_before_ledger": _COMMIT,
    "pr:pr.waiting_ci": Settle("transition", "AWAITING_REVIEW", "the run's next state (AWAITING_REVIEW) recorded"),
    "pr:pr.after_outcome_edit": Settle("ledger", ":outcome", "outcome-edit ledger row CONFIRMED"),
}


@dataclass(frozen=True)
class Restart:
    wall_s: float  # host wall clock, just before the restarted process is spawned
    mono_s: float  # host monotonic clock, same moment

    @classmethod
    def now(cls) -> Restart:
        return cls(time.time(), time.monotonic())


def _db_offset(conn: psycopg.Connection[Any]) -> float:
    """Host clock minus Postgres clock, from the midpoint of one round trip."""
    before = time.time()
    row = conn.execute("SELECT extract(epoch FROM clock_timestamp())::float8").fetchone()
    after = time.time()
    assert row is not None
    return (before + after) / 2 - float(row[0])


def _first_step_after(database_url: str, workflow_id: str, after_s: float, name: str | None = None) -> float | None:
    client = DBOSClient(system_database_url=database_url)
    try:
        steps = client.list_workflow_steps(workflow_id, load_output=False)
    finally:
        client.destroy()
    done = [
        s["completed_at_epoch_ms"] / 1000
        for s in steps
        if s["completed_at_epoch_ms"] is not None
        and s["completed_at_epoch_ms"] / 1000 >= after_s
        and (name is None or s["function_name"].rsplit(".", 1)[-1] == name)
    ]
    return min(done, default=None)


def _settled_at(
    conn: psycopg.Connection[Any], database_url: str, settle: Settle, ids: dict[str, str], after_s: float
) -> float | None:
    """The host-clock time `settle` happened, or None when no such record exists."""
    if settle.source == "step":
        return _first_step_after(database_url, ids["workflow_id"], after_s, settle.key)
    if settle.source == "ledger":
        row = conn.execute(
            "SELECT extract(epoch FROM updated_at)::float8 FROM action_ledger"
            " WHERE op_key = %s AND status = 'CONFIRMED'",
            (ids["run_id"] + settle.key,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT extract(epoch FROM min(created_at))::float8 FROM audit_events"
            " WHERE run_id = %s AND kind = 'transition' AND data->>'to' = %s",
            (ids["run_id"], settle.key),
        ).fetchone()
    if row is None or row[0] is None:
        return None
    return float(row[0]) + _db_offset(conn)


def _bounded(at: float | None, restart: Restart, lifetime_s: float) -> float | None:
    if at is None:
        return None
    elapsed = at - restart.wall_s
    return round(elapsed, 3) if -SLACK_S < elapsed <= lifetime_s + SLACK_S else None


def measure(
    database_url: str, kill_point: str, restart: Restart, *, run_id: str, workflow_id: str | None
) -> dict[str, Any]:
    """Call right after the restarted process exited. `workflow_id` is None for the publisher (no workflow)."""
    lifetime_s = time.monotonic() - restart.mono_s
    settle = SETTLED[kill_point]
    ids = {"run_id": run_id, "workflow_id": workflow_id or ""}
    with psycopg.connect(database_url, autocommit=True) as conn:
        settled = _settled_at(conn, database_url, settle, ids, restart.wall_s)
    first = _first_step_after(database_url, workflow_id, restart.wall_s) if workflow_id else None
    return {
        "kill_point": kill_point,
        "settled_by": settle.what,
        "applies": list(MEASURES.values()) if workflow_id else ["end_to_end_s"],
        "recovery_latency_s": _bounded(first, restart, lifetime_s),
        "end_to_end_s": _bounded(settled, restart, lifetime_s),
        "restart_process_s": round(lifetime_s, 3),
    }


def record(writes_log: str | None, test: str, row: dict[str, Any]) -> None:
    """Append one line to the times log next to DDRA_KILL_WRITES_LOG; nothing when that log is not set."""
    if writes_log is None:
        return
    with times_log_path(Path(writes_log)).open("a") as f:
        f.write(json.dumps({"test": test, **row}) + "\n")
