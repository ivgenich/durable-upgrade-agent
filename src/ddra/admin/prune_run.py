"""`ddra-admin prune`: choose what may go, print the counts, and delete only when asked.

The order: our old terminal runs (storage/prune.py), then DBOS's view of their workflows (admin/dbos_prune.py). A
run whose workflow or a child is still active is held back whole. Runs go in batches of
storage/prune.RUN_BATCH. With --apply, per batch: DBOS's view is read again, the DBOS workflows are deleted, then
our rows in one transaction. A prune interrupted half-way is finished by the next one.
"""

import contextlib
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field

from dbos import DBOSClient

from ddra.admin import dbos_prune
from ddra.storage import prune
from ddra.storage.db import Conn

ClientFactory = Callable[[str], AbstractContextManager[DBOSClient]]


@contextmanager
def dbos_client(database_url: str) -> Iterator[DBOSClient]:
    client = DBOSClient(system_database_url=database_url)
    try:
        yield client
    finally:
        client.destroy()


def run(
    conn: Conn, database_url: str, *, days: float, apply: bool, dbos_client: ClientFactory = dbos_client
) -> list[str]:
    prune.check_days(days)
    with conn.transaction():
        old = prune.old_terminal_runs(conn, days)
        has_dbos = conn.execute("SELECT to_regclass('dbos.workflow_status')").fetchone() not in (None, (None,))
    with contextlib.ExitStack() as stack:
        client = stack.enter_context(dbos_client(database_url)) if has_dbos and old else None
        t = _Totals()
        for i in range(0, len(old), prune.RUN_BATCH):
            _batch(conn, client, old[i : i + prune.RUN_BATCH], days, apply, t)
    t.counts += prune.delete_loose(conn, days) if apply else prune.count_loose(conn, days)
    verb = "deleted" if apply else "would delete"
    lines = [
        f"retention: {days:g} days",
        f"runs ended before the retention: {len(old)}; held back, a DBOS workflow still active: {t.held}",
        f"{verb}: DBOS workflows {t.workflows} (and {t.descendants} child workflows),"
        f" audit_events {t.counts.audit_events}, evidence {t.counts.evidence},"
        f" audit_events with no run {t.counts.audit_events_no_run}, processed webhook_inbox {t.counts.webhook_inbox}",
        "kept: every repair_runs, action_ledger, usage_records, call_intents and spend_reservations row",
    ]
    if not has_dbos:
        lines.append("no DBOS tables in this database (dbos.workflow_status): DBOS rows not checked")
    if not apply:
        lines.append("dry run: nothing deleted. Run again with --apply to delete.")
    return lines


@dataclass
class _Totals:
    held: int = 0
    workflows: int = 0
    descendants: int = 0
    counts: prune.Counts = field(default_factory=prune.Counts)


def _batch(conn: Conn, client: DBOSClient | None, runs: list[str], days: float, apply: bool, t: _Totals) -> None:
    """One batch of runs: DBOS's view, then (with apply) the DBOS delete and our rows, each its own transaction."""
    p = dbos_prune.plan(client, runs) if client is not None else dbos_prune.Plan(runs, [], [], {})
    keep_runs, workflows = p.runs, p.workflows
    if apply and client is not None:
        workflows = dbos_prune.recheck(client, p.workflows)
        dropped = set(p.workflows) - set(workflows)
        keep_runs = [r for r in p.runs if r not in dropped]
        t.held += len(dropped)
        dbos_prune.delete(client, workflows)
    t.held += len(p.held)
    t.workflows += len(workflows)
    t.descendants += sum(p.descendants[w] for w in workflows)
    t.counts += prune.delete_runs(conn, keep_runs, days) if apply else prune.count_runs(conn, keep_runs, days)
