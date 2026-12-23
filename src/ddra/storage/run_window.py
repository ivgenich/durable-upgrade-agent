"""How long the runs of the last hours took, and why they ended, for /metrics (app/run_metrics.py).

Two reads, each one row per run of the window. The numbers are worked out in Python, so repair_runs is read once for
the reasons and the times together. repair_runs has one row per run and no index on updated_at; the 24-hour report
reads it the same way. audit_events, the large table, is only read by index, one lookup per run changed in the
window: a transition sets its run's updated_at in the same transaction, so no proposal of the window is missed.
"""

from dataclasses import dataclass

from ddra.core.states import State
from ddra.storage.db import Conn

ENDED_SQL = """
SELECT reason_code, EXTRACT(EPOCH FROM updated_at - created_at) FROM repair_runs
WHERE terminal AND updated_at > now() - make_interval(secs => %(window)s)
"""
# OFFSET 0 keeps one index lookup per run: the planner may not turn it into a join that scans audit_events.
PROPOSED_SQL = """
SELECT EXTRACT(EPOCH FROM e.at - r.created_at) FROM repair_runs r CROSS JOIN LATERAL (
  SELECT a.created_at AS at FROM audit_events a
  WHERE a.run_id = r.run_id AND a.kind = 'transition' AND a.data->>'to' = %(state)s
  ORDER BY a.id LIMIT 1 OFFSET 0) e
WHERE r.updated_at > now() - make_interval(secs => %(window)s)
  AND e.at > now() - make_interval(secs => %(window)s)
"""


@dataclass(frozen=True)
class Ended:
    reason: str | None
    seconds: float  # from the run's creation to its end


def ended(conn: Conn, window_s: float) -> list[Ended]:
    """The runs that ended in the window. A run's row does not change after its end, so updated_at is the end."""
    rows = conn.execute(ENDED_SQL, {"window": window_s}).fetchall()
    return [Ended(None if reason is None else str(reason), _seconds(s)) for reason, s in rows]


def proposed(conn: Conn, window_s: float) -> list[float]:
    """Seconds from creation to the proposal, for the runs whose proposal was made in the window."""
    params = {"window": window_s, "state": State.AWAITING_APPROVAL.value}
    return [_seconds(s) for (s,) in conn.execute(PROPOSED_SQL, params).fetchall()]


def _seconds(value: object) -> float:
    return max(float(str(value)), 0.0)  # a database clock set back must not give a negative time
