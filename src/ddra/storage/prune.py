"""Which of our rows `ddra-admin prune` may delete, and the delete itself. DBOS's rows: admin/dbos_prune.py.

Deleted, when older than the retention:
- audit_events and evidence of a run that is terminal and last changed before the retention, and whose DBOS
  workflow (with its children) is no longer active: the caller passes those run ids;
- audit_events with no run (inbox_dead, reopen_refused);
- webhook_inbox rows that were processed (the drainer's sweeper already deletes these after 14 days).

Kept, always: repair_runs (its deterministic run id stops a second run for the same head), action_ledger (our
commits, which the router must keep recognising), usage_records and call_intents (spend), spend_reservations and
service_heartbeat. A non-terminal run's rows are never selected.
"""

import math
from dataclasses import dataclass

from psycopg import sql

from ddra.storage.db import Conn

DEFAULT_RETENTION_DAYS = 90.0
# The successor reaper reads the audit rows of runs that ended in the last 24 hours (app/drainer.py); a week leaves
# room. A shorter retention is refused.
MIN_RETENTION_DAYS = 7.0


RUN_BATCH = 500  # runs per transaction (and per DBOS delete call, admin/prune_run.py)
ROW_BATCH = 5000  # run-less rows per transaction


@dataclass(frozen=True)
class Counts:
    audit_events: int = 0
    evidence: int = 0
    audit_events_no_run: int = 0
    webhook_inbox: int = 0

    def __add__(self, other: Counts) -> Counts:
        return Counts(
            self.audit_events + other.audit_events,
            self.evidence + other.evidence,
            self.audit_events_no_run + other.audit_events_no_run,
            self.webhook_inbox + other.webhook_inbox,
        )


def check_days(days: float) -> None:
    if not math.isfinite(days) or days < MIN_RETENTION_DAYS:
        raise ValueError(f"the retention must be a number of days, at least {MIN_RETENTION_DAYS:g}; got {days!r}")


def old_terminal_runs(conn: Conn, days: float) -> list[str]:
    rows = conn.execute(
        "SELECT run_id FROM repair_runs WHERE terminal AND updated_at < now() - make_interval(secs => %s)"
        " ORDER BY run_id",
        (_secs(days),),
    ).fetchall()
    return [str(r[0]) for r in rows]


def count_runs(conn: Conn, run_ids: list[str], days: float) -> Counts:
    with conn.transaction():
        audit, evidence = (
            _one(conn, _query("SELECT count(*) FROM", t, _OF_OLD_RUNS), (run_ids, _secs(days))) for t in _RUN_TABLES
        )
    return Counts(audit_events=audit, evidence=evidence)


def delete_runs(conn: Conn, run_ids: list[str], days: float) -> Counts:
    """One transaction for these runs (callers pass at most RUN_BATCH). The terminal and age tests are applied
    again here, not only when the ids were chosen."""
    with conn.transaction():
        audit, evidence = (
            max(conn.execute(_query("DELETE FROM", t, _OF_OLD_RUNS), (run_ids, _secs(days))).rowcount, 0)
            for t in _RUN_TABLES
        )
    return Counts(audit_events=audit, evidence=evidence)


def count_loose(conn: Conn, days: float) -> Counts:
    with conn.transaction():
        audit = _one(conn, sql.SQL("SELECT count(*) FROM audit_events WHERE ") + sql.SQL(_LOOSE_AUDIT), (_secs(days),))
        inbox = _one(conn, sql.SQL("SELECT count(*) FROM webhook_inbox WHERE ") + sql.SQL(_LOOSE_INBOX), (_secs(days),))
    return Counts(audit_events_no_run=audit, webhook_inbox=inbox)


def delete_loose(conn: Conn, days: float, *, batch: int | None = None) -> Counts:
    """Run-less audit rows and processed inbox rows, `batch` rows per transaction."""
    secs, size = _secs(days), batch or ROW_BATCH
    audit = _drain(conn, _DELETE_LOOSE_AUDIT, secs, size)
    inbox = _drain(conn, _DELETE_LOOSE_INBOX, secs, size)
    return Counts(audit_events_no_run=audit, webhook_inbox=inbox)


_RUN_TABLES = ("audit_events", "evidence")
_OF_OLD_RUNS = (
    "run_id = ANY(%s) AND run_id IN (SELECT run_id FROM repair_runs"
    " WHERE terminal AND updated_at < now() - make_interval(secs => %s))"
)
_LOOSE_AUDIT = "run_id IS NULL AND created_at < now() - make_interval(secs => %s)"
_LOOSE_INBOX = "processed_at < now() - make_interval(secs => %s)"
_DELETE_LOOSE_AUDIT = (
    "DELETE FROM audit_events WHERE id IN (SELECT id FROM audit_events"
    " WHERE run_id IS NULL AND created_at < now() - make_interval(secs => %s) LIMIT %s)"
)
_DELETE_LOOSE_INBOX = (
    "DELETE FROM webhook_inbox WHERE delivery_id IN (SELECT delivery_id FROM webhook_inbox"
    " WHERE processed_at < now() - make_interval(secs => %s) LIMIT %s)"
)


def _drain(conn: Conn, statement: str, secs: float, batch: int) -> int:
    total = 0
    while True:
        with conn.transaction():
            n = max(conn.execute(sql.SQL(statement), (secs, batch)).rowcount, 0)
        total += n
        if n < batch:
            return total


def _query(verb: str, table: str, where: str) -> sql.Composed:
    return sql.SQL(verb) + sql.SQL(" ") + sql.Identifier(table) + sql.SQL(" WHERE ") + sql.SQL(where)


def _one(conn: Conn, query: sql.Composed, args: tuple[object, ...]) -> int:
    row = conn.execute(query, args).fetchone()
    return int(str(row[0])) if row else 0


def _secs(days: float) -> float:
    check_days(days)
    return days * 86400.0
