"""Which runs of one repository `ddra-admin purge-repo` may delete the data of, and the delete of our rows.

A run may go once it is terminal and the service has no more use for its rows:

- it ended more than 24 hours ago. Until then the drainer's reaper reads the run's audit rows (app/drainer.py,
  SUCCESSOR_WINDOW_S): a superseded run without its `successor` row looks unsettled, and the reaper would give the PR
  another run, which costs money. The status check's loop and the 24-hour metrics read the same day;
- its notice on the PR is settled. A notice that is not is started again by its id for up to 7 days, and it reads the
  run's audit rows to know what to say;
- its status check on GitHub, if it has one, got its last write. The audit rows hold the check's id; without them the
  check would stay open. After 7 days the service gives up on it too, and the rows may go.

`prune` keeps every run for at least 7 days instead. A purge is asked for by name, to get data removed, so it waits
only as long as deleting would do harm.

Repository names are compared without letter case, as everywhere (storage/runs.py).
"""

from dataclasses import dataclass

from psycopg import sql

from ddra.status_check import records
from ddra.storage import prune
from ddra.storage.db import Conn
from ddra.workflows import notice_ids

RECENT_S = 24 * 3600.0  # equal to the drainer's and the status check's windows: tests/unit/admin/test_purge_rows.py

# Why a run is held back; FREE: it may go.
FREE, NOT_ENDED, RECENT, IN_USE = "free", "not ended", "recent", "in use"

_WHY = """CASE
  WHEN NOT r.terminal THEN 'not ended'
  WHEN r.updated_at > now() - make_interval(secs => %(recent)s) THEN 'recent'
  WHEN EXISTS (SELECT 1 FROM action_ledger l WHERE l.op_key = r.run_id || %(notice)s
                AND l.status IN ('INTENT', 'UNKNOWN')) THEN 'in use'
  WHEN r.updated_at > now() - make_interval(secs => %(open)s)
       AND EXISTS (SELECT 1 FROM audit_events a WHERE a.run_id = r.run_id AND a.kind = %(check)s)
       AND NOT EXISTS (SELECT 1 FROM audit_events a WHERE a.run_id = r.run_id AND a.kind = %(check)s
                        AND a.data->>'final' = 'true') THEN 'in use'
  ELSE 'free' END"""
_OF_RUNS = (
    f"run_id = ANY(%(runs)s) AND run_id IN (SELECT r.run_id FROM repair_runs r"  # noqa: S608 - our own constants
    f" WHERE lower(r.repo) = lower(%(repo)s) AND {_WHY} = 'free')"
)
# Processed over 24 hours ago, and of no run that is held back.
_INBOX = (
    "lower(repo) = lower(%(repo)s) AND processed_at < now() - make_interval(secs => %(recent)s)"
    " AND (run_id IS NULL OR NOT run_id = ANY(%(held)s))"
)
# Events without a run: a refused reopen names the repo, a dead delivery only its id.
_LOOSE_AUDIT = (
    "run_id IS NULL AND created_at < now() - make_interval(secs => %(recent)s) AND (lower(data->>'repo') ="  # noqa: S608
    f" lower(%(repo)s) OR data->>'delivery_id' IN (SELECT delivery_id FROM webhook_inbox WHERE {_INBOX}))"
)
_RUN_TABLES = ("audit_events", "evidence")


@dataclass(frozen=True)
class RepoRows:
    """run_delete.Rows for one repository."""

    repo: str

    def runs(self, conn: Conn) -> dict[str, str]:
        """Every run of the repository, and FREE or why it is held back."""
        with conn.transaction():
            rows = conn.execute(
                f"SELECT r.run_id, {_WHY} FROM repair_runs r WHERE lower(r.repo) = lower(%(repo)s) ORDER BY r.run_id",  # noqa: S608
                self._args(),
            ).fetchall()
        return {str(run_id): str(why) for run_id, why in rows}

    def known(self, conn: Conn) -> bool:
        """Is there any run or delivery of this repository?"""
        with conn.transaction():
            row = conn.execute(
                "SELECT EXISTS (SELECT 1 FROM repair_runs WHERE lower(repo) = lower(%(repo)s))"
                " OR EXISTS (SELECT 1 FROM webhook_inbox WHERE lower(repo) = lower(%(repo)s))",
                self._args(),
            ).fetchone()
        return bool(row and row[0])

    def not_yet(self, conn: Conn, workflow_ids: list[str]) -> list[str]:
        with conn.transaction():
            rows = conn.execute(
                f"SELECT r.run_id FROM repair_runs r WHERE r.run_id = ANY(%(runs)s) AND {_WHY} <> 'free'",  # noqa: S608
                self._args(runs=workflow_ids),
            ).fetchall()
        return [str(r[0]) for r in rows]

    def count(self, conn: Conn, run_ids: list[str]) -> prune.Counts:
        with conn.transaction():
            audit, evidence = (_count(conn, t, _OF_RUNS, self._args(runs=run_ids)) for t in _RUN_TABLES)
        return prune.Counts(audit_events=audit, evidence=evidence)

    def delete(self, conn: Conn, run_ids: list[str], export: prune.Export) -> prune.Counts:
        with conn.transaction():
            audit, evidence = (_delete(conn, t, _OF_RUNS, self._args(runs=run_ids), export) for t in _RUN_TABLES)
        return prune.Counts(audit_events=audit, evidence=evidence)

    def count_loose(self, conn: Conn, held: list[str]) -> prune.Counts:
        with conn.transaction():
            audit = _count(conn, "audit_events", _LOOSE_AUDIT, self._args(held=held))
            inbox = _count(conn, "webhook_inbox", _INBOX, self._args(held=held))
        return prune.Counts(audit_events_no_run=audit, webhook_inbox=inbox)

    def delete_loose(self, conn: Conn, held: list[str], export: prune.Export) -> prune.Counts:
        """The events before the deliveries: a dead delivery's event is found through its delivery's row."""
        with conn.transaction():
            audit = _delete(conn, "audit_events", _LOOSE_AUDIT, self._args(held=held), export)
            inbox = conn.execute(sql.SQL("DELETE FROM webhook_inbox WHERE ") + sql.SQL(_INBOX), self._args(held=held))
        return prune.Counts(audit_events_no_run=audit, webhook_inbox=max(inbox.rowcount, 0))

    def _args(self, **more: list[str]) -> dict[str, object]:
        return {
            "repo": self.repo,
            "recent": RECENT_S,
            "open": records.OPEN_WINDOW_S,
            "check": records.AUDIT,
            "notice": notice_ids.SUFFIX,
            **more,
        }


def _count(conn: Conn, table: str, where: str, args: dict[str, object]) -> int:
    query = sql.SQL("SELECT count(*) FROM {} WHERE ").format(sql.Identifier(table)) + sql.SQL(where)
    row = conn.execute(query, args).fetchone()
    return int(str(row[0])) if row else 0


def _delete(conn: Conn, table: str, where: str, args: dict[str, object], export: prune.Export) -> int:
    query = sql.SQL("DELETE FROM {} WHERE ").format(sql.Identifier(table)) + sql.SQL(where)
    return prune.delete_exported(conn, query, table, args, export)
