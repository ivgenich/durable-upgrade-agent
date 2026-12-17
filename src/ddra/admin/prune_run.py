"""`ddra-admin prune`: choose what may go, print the counts, and delete only when asked.

The order: our old terminal runs (storage/prune.py), then DBOS's view of their workflows (admin/dbos_prune.py). A
run whose workflow or a child is still active is held back whole. With --apply the DBOS workflows are deleted before
our rows, which go in one transaction; a run interrupted half-way is finished by the next prune.
"""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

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
    with conn.transaction():
        old = prune.old_terminal_runs(conn, days)
        has_dbos = conn.execute("SELECT to_regclass('dbos.workflow_status')").fetchone() not in (None, (None,))
    if has_dbos and old:
        with dbos_client(database_url) as client:
            p = dbos_prune.plan(client, old)
            if apply:
                dbos_prune.delete(client, p)
    else:
        p = dbos_prune.Plan(old, [], [], 0)
    if apply:
        counts = prune.delete(conn, p.runs, days)
    else:
        with conn.transaction():
            counts = prune.count(conn, p.runs, days)
    verb = "deleted" if apply else "would delete"
    lines = [
        f"retention: {days:g} days",
        f"runs ended before the retention: {len(old)}; held back, a DBOS workflow still active: {len(p.held)}",
        f"{verb}: DBOS workflows {len(p.workflows)} (and {p.descendants} child workflows),"
        f" audit_events {counts.audit_events}, evidence {counts.evidence},"
        f" audit_events with no run {counts.audit_events_no_run}, processed webhook_inbox {counts.webhook_inbox}",
        "kept: every repair_runs, action_ledger, usage_records, call_intents and spend_reservations row",
    ]
    if not has_dbos:
        lines.append("no DBOS tables in this database (dbos.workflow_status): DBOS rows not checked")
    if not apply:
        lines.append("dry run: nothing deleted. Run again with --apply to delete.")
    return lines
