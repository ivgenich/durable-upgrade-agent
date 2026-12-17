"""`ddra-admin prune`: choose what may go, print the counts, and delete only when asked.

The order: our old terminal runs (storage/prune.py), then DBOS's view of their workflows (admin/dbos_prune.py). A
run whose workflow or a child is still active is held back whole. Runs go in batches of
storage/prune.RUN_BATCH. With --apply and an export, per batch: DBOS's view is read again; per run, its DBOS
workflows are written to the export file (admin/dbos_export.py), read again, and deleted only if unchanged; then
our rows go in one transaction. A prune interrupted half-way is finished by the next one.

DBOS workflows (their step outputs hold the model turns), audit and evidence rows are the audit trail: they are
deleted only when an export is given (`--export-audit FILE`, admin/audit_export.py). Our rows are in the file
before their delete commits. DBOS's delete cannot share our transaction, so its workflows are written and fsynced
before the delete call. A write that fails stops the prune: nothing of that run is deleted, earlier runs of the
batch have their DBOS workflows deleted (and in the file) but keep our rows until the next prune. A run whose
workflows changed during the export (one resumed, a child started) is kept whole. A crash between the write and
the delete leaves the workflows in both the file and DBOS (the next prune writes them again, with the same key).
Without an export, only processed webhook_inbox rows go.
"""

import contextlib
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field

from dbos import DBOSClient

from ddra.admin import dbos_export, dbos_prune
from ddra.storage import prune
from ddra.storage.db import Conn
from ddra.workflows.notice_ids import run_of

ClientFactory = Callable[[str], AbstractContextManager[DBOSClient]]


@contextmanager
def dbos_client(database_url: str) -> Iterator[DBOSClient]:
    client = DBOSClient(system_database_url=database_url)
    try:
        yield client
    finally:
        client.destroy()


def run(
    conn: Conn,
    database_url: str,
    *,
    days: float,
    apply: bool,
    export: prune.Export | None = None,
    dbos_client: ClientFactory = dbos_client,
) -> list[str]:
    prune.check_days(days)
    with conn.transaction():
        old = prune.old_terminal_runs(conn, days)
        has_dbos = conn.execute("SELECT to_regclass('dbos.workflow_status')").fetchone() not in (None, (None,))
    with contextlib.ExitStack() as stack:
        client = stack.enter_context(dbos_client(database_url)) if has_dbos and old else None
        t = _Totals()
        for i in range(0, len(old), prune.RUN_BATCH):
            _batch(conn, client, old[i : i + prune.RUN_BATCH], days, apply, export, t)
    loose = prune.delete_loose(conn, days, export=export) if apply else prune.count_loose(conn, days)
    t.counts += loose
    if apply and export is None:
        t.counts += prune.Counts(audit_events_no_run=prune.count_loose(conn, days).audit_events_no_run)
    verb = "deleted" if apply else "would delete"
    dbos = f"DBOS workflows {t.workflows} (and {t.descendants} child workflows)"
    lines = [
        f"retention: {days:g} days",
        f"runs ended before the retention: {len(old)}; held back, a DBOS workflow still active: {t.held}",
    ]
    if export is not None:
        lines.append(
            f"{verb}: {dbos}, audit_events {t.counts.audit_events}, evidence {t.counts.evidence},"
            f" audit_events with no run {t.counts.audit_events_no_run} (all in the export file),"
            f" processed webhook_inbox {t.counts.webhook_inbox}"
        )
    else:
        lines.append(f"{verb}: processed webhook_inbox {t.counts.webhook_inbox}")
    lines.append("kept: every repair_runs, action_ledger, usage_records, call_intents and spend_reservations row")
    if export is None:
        lines.append(
            f"kept, the audit trail: {dbos}, audit_events {t.counts.audit_events}, evidence {t.counts.evidence} and"
            f" audit_events with no run {t.counts.audit_events_no_run} older than the retention."
            " Pass --export-audit FILE to export them to the file and then delete them."
        )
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


def _batch(
    conn: Conn,
    client: DBOSClient | None,
    runs: list[str],
    days: float,
    apply: bool,
    export: prune.Export | None,
    t: _Totals,
) -> None:
    """One batch of runs: DBOS's view, then (with apply and an export) the DBOS export and delete, then our rows.
    Without an export nothing of the batch is deleted: its DBOS workflows and audit rows are only counted."""
    p = dbos_prune.plan(client, runs) if client is not None else dbos_prune.Plan(runs, [], [], {})
    keep_runs, workflows = p.runs, p.workflows
    if apply and export is not None and client is not None:
        workflows = dbos_prune.recheck(client, p.workflows)
        dropped = {run_of(w) for w in set(p.workflows) - set(workflows)}  # runs, not workflow ids
        keep_runs = [r for r in p.runs if r not in dropped]
        workflows = [w for w in workflows if run_of(w) not in dropped]  # a held run keeps all of its workflows
        t.held += len(dropped)
        changed = _export_and_delete(client, workflows, export, t)
        keep_runs = [r for r in keep_runs if r not in changed]
    else:
        t.workflows += len(workflows)
        t.descendants += sum(p.descendants[w] for w in workflows)
    t.held += len(p.held)
    if apply and export is not None:
        t.counts += prune.delete_runs(conn, keep_runs, days, export)
    else:
        t.counts += prune.count_runs(conn, keep_runs, days)


def _export_and_delete(client: DBOSClient, workflows: list[str], export: prune.Export, t: _Totals) -> set[str]:
    """Per run: write its workflows (fsynced; a failed write raises before any delete), read them again, and delete
    them only if they are unchanged. Returns the runs kept because a workflow changed during the export: their
    rows already in the file are duplicates the next prune writes again."""
    by_run: dict[str, list[str]] = {}
    for w in workflows:
        by_run.setdefault(run_of(w), []).append(w)
    changed: set[str] = set()
    for run_id, roots in by_run.items():
        written = dbos_export.export(client, roots, export)
        if not dbos_prune.unchanged(client, roots, set(written)):
            changed.add(run_id)
            continue
        dbos_prune.delete(client, roots)
        t.workflows += len(roots)
        t.descendants += len(written) - len(roots)
    t.held += len(changed)
    return changed
