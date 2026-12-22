"""What the gates decided, read back from the runs' audit trail for /metrics (app/gate_counts.py).

The workflow already records it on a run's `transition` events: an ending has the codes that stopped the run
(`findings` from the preflight, `reasons` from the verdict, or one code as `reason`), and the move to
AWAITING_APPROVAL has the `warnings` shown in the proposal. Only the codes are selected: a warning also holds paths
and the agent's words, and those never leave the database here.

A transition sets its run's updated_at in the same transaction, so the runs changed since a time lead to every
transition since then, through the index on (run_id, kind). A run made after the window has none inside it.
audit_events, the large table, is never scanned.
"""

from dataclasses import dataclass
from datetime import datetime

from ddra.storage.db import Conn

# OFFSET 0 keeps one index lookup per run: the planner may not turn it into a join that scans audit_events.
SQL = """
SELECT e.id, e.created_at, e.reason, e.blocked, e.warned FROM repair_runs r CROSS JOIN LATERAL (
  SELECT a.id, a.created_at, a.data->>'reason' AS reason,
         jsonb_path_query_array(a.data, '$.findings[*]') || jsonb_path_query_array(a.data, '$.reasons[*]') AS blocked,
         jsonb_path_query_array(a.data, '$.warnings[*].code') AS warned
  FROM audit_events a
  WHERE a.run_id = r.run_id AND a.kind = 'transition' AND a.created_at >= %(since)s AND a.created_at < %(until)s
    AND (a.data ?| ARRAY['findings', 'reasons', 'warnings'] OR a.data->>'reason' = ANY(%(single)s)) OFFSET 0) e
WHERE r.updated_at >= %(since)s AND r.created_at < %(until)s
"""


@dataclass(frozen=True)
class GateEvent:
    id: int
    at: datetime
    blocked: frozenset[str]
    warned: frozenset[str]


def between(conn: Conn, since: datetime, until: datetime, single: list[str]) -> list[GateEvent]:
    """The transitions from `since` up to, not including, `until` (the database's clock) that name a gate's codes.
    `single`: the codes that count when an ending has only its `reason`; any other lone reason (a CI failure, a
    human's reject) is no gate's."""
    rows = conn.execute(SQL, {"since": since, "until": until, "single": single}).fetchall()
    out = []
    for event_id, created_at, reason, blocked, warned in rows:
        assert isinstance(created_at, datetime)
        codes = _codes(blocked) or (frozenset({str(reason)}) if reason in single else frozenset())
        out.append(GateEvent(int(str(event_id)), created_at, codes, _codes(warned)))
    return out


def now(conn: Conn) -> datetime:
    row = conn.execute("SELECT now()").fetchone()
    assert row is not None
    assert isinstance(row[0], datetime)
    return row[0]


def oldest_open(conn: Conn) -> datetime | None:
    """When the oldest transaction now open in this database, besides our own, began. Postgres shows it for sessions of
    our own role, which the service and `ddra-live` use, and of others only to a role with pg_read_all_stats."""
    row = conn.execute(
        "SELECT min(xact_start) FROM pg_stat_activity"
        " WHERE datname = current_database() AND backend_type = 'client backend' AND pid <> pg_backend_pid()"
    ).fetchone()
    return row[0] if row and isinstance(row[0], datetime) else None


def _codes(value: object) -> frozenset[str]:
    return frozenset(str(v) for v in value) if isinstance(value, list) else frozenset()
