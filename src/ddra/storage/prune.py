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

from dataclasses import dataclass

from psycopg import sql

from ddra.storage.db import Conn

DEFAULT_RETENTION_DAYS = 90.0
# The successor reaper reads the audit rows of runs that ended in the last 24 hours (app/drainer.py); a week leaves
# room. A shorter retention is refused.
MIN_RETENTION_DAYS = 7.0


@dataclass(frozen=True)
class Counts:
    audit_events: int
    evidence: int
    audit_events_no_run: int
    webhook_inbox: int


def old_terminal_runs(conn: Conn, days: float) -> list[str]:
    rows = conn.execute(
        "SELECT run_id FROM repair_runs WHERE terminal AND updated_at < now() - make_interval(secs => %s)"
        " ORDER BY run_id",
        (_secs(days),),
    ).fetchall()
    return [str(r[0]) for r in rows]


def count(conn: Conn, run_ids: list[str], days: float) -> Counts:
    return Counts(*(_one(conn, _query("SELECT count(*) FROM", t, w), args) for t, w, args in _targets(run_ids, days)))


def delete(conn: Conn, run_ids: list[str], days: float) -> Counts:
    """One transaction. The terminal and age tests are applied again here, not only when the ids were chosen."""
    with conn.transaction():
        return Counts(
            *(
                max(conn.execute(_query("DELETE FROM", t, w), args).rowcount, 0)
                for t, w, args in _targets(run_ids, days)
            )
        )


def _targets(run_ids: list[str], days: float) -> list[tuple[str, str, tuple[object, ...]]]:
    """(table, condition, its arguments): fixed strings, only the values are parameters."""
    secs = _secs(days)
    of_old_runs = (
        "run_id = ANY(%s) AND run_id IN (SELECT run_id FROM repair_runs"
        " WHERE terminal AND updated_at < now() - make_interval(secs => %s))"
    )
    return [
        ("audit_events", of_old_runs, (run_ids, secs)),
        ("evidence", of_old_runs, (run_ids, secs)),
        ("audit_events", "run_id IS NULL AND created_at < now() - make_interval(secs => %s)", (secs,)),
        ("webhook_inbox", "processed_at < now() - make_interval(secs => %s)", (secs,)),
    ]


def _query(verb: str, table: str, where: str) -> sql.Composed:
    return sql.SQL(verb) + sql.SQL(" ") + sql.Identifier(table) + sql.SQL(" WHERE ") + sql.SQL(where)


def _one(conn: Conn, query: sql.Composed, args: tuple[object, ...]) -> int:
    row = conn.execute(query, args).fetchone()
    return int(str(row[0])) if row else 0


def _secs(days: float) -> float:
    if days < MIN_RETENTION_DAYS:
        raise ValueError(f"retention {days:g} days is shorter than the minimum, {MIN_RETENTION_DAYS:g} days")
    return days * 86400.0
