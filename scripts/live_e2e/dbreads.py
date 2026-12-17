"""Database reads scripts/live_bc/reads.database does not make: the audit's transition data and the spend.

Read-only. The rest of the snapshot's database part comes from scripts.live_bc.reads.database.
"""

from decimal import Decimal
from typing import Any

from ddra.storage.db import connect


def audit(database_url: str, repo: str, pr: int) -> list[dict[str, Any]]:
    """Every audit row of the PR's runs, with its data (transition data holds to, reason, policy_route, failing)."""
    with connect(database_url) as conn:
        rows = conn.execute(
            "SELECT a.run_id, a.kind, a.created_at, a.data FROM audit_events a"
            " JOIN repair_runs r ON r.run_id = a.run_id WHERE r.repo = %s AND r.pr_number = %s ORDER BY a.id",
            (repo, pr),
        ).fetchall()
    return [{"run_id": r[0], "kind": r[1], "at": str(r[2]), "data": r[3]} for r in rows]


def instance(database_url: str, run_id: str) -> str | None:
    """The run row's random instance id (repair_runs.instance_id): the proposal marker names it."""
    with connect(database_url) as conn:
        row = conn.execute("SELECT instance_id FROM repair_runs WHERE run_id = %s", (run_id,)).fetchone()
    return str(row[0]) if row else None


def commit_sha(database_url: str, run_id: str) -> str | None:
    """The commit id of the run's newest COMMIT ledger row, once it has one."""
    with connect(database_url) as conn:
        row = conn.execute(
            "SELECT result_sha FROM action_ledger WHERE run_id = %s AND kind = 'COMMIT' ORDER BY created_at DESC",
            (run_id,),
        ).fetchone()
    return str(row[0]) if row and row[0] else None


def deliveries(database_url: str, repo: str, pr: int, actions: tuple[str, ...], after_ts: float) -> int:
    """How many pull_request deliveries with one of `actions` for the PR reached the service after `after_ts`."""
    with connect(database_url) as conn:
        row = conn.execute(
            "SELECT count(*) FROM webhook_inbox WHERE event = 'pull_request' AND repo = %s AND pr_number = %s"
            " AND action = ANY(%s) AND received_at > to_timestamp(%s)",
            (repo, pr, list(actions), after_ts),
        ).fetchone()
    return int(_num(row[0])) if row else 0


def spend(database_url: str) -> dict[str, Any]:
    """What this database's runs spent: paid usage rows, plus calls killed or in flight at their worst case
    (call_intents not settled, and their orphaned attempts). Each scenario has a fresh database, so all of it is
    this scenario's."""
    with connect(database_url) as conn:
        paid = conn.execute("SELECT coalesce(sum(usd), 0), count(*) FROM usage_records").fetchone()
        held = conn.execute(
            "SELECT coalesce(sum(orphaned_usd), 0) + coalesce(sum(usd) FILTER (WHERE state <> 'settled'), 0)"
            " FROM call_intents"
        ).fetchone()
    return {
        "usage_usd": _num(paid[0]) if paid else 0.0,
        "paid_calls": int(_num(paid[1])) if paid else 0,
        "held_usd": _num(held[0]) if held else 0.0,
    }


def _num(value: object) -> float:
    return float(value) if isinstance(value, (Decimal, int, float)) else 0.0
