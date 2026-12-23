"""`ddra-admin prune`: choose what may go, print the counts, and delete only when asked.

Our old terminal runs (storage/prune.py) go in batches of storage/prune.RUN_BATCH through admin/run_delete.py, which
holds a run back whole while one of its workflows is active. A prune interrupted half-way is finished by the next one.

DBOS workflows (their step outputs hold the model turns), audit and evidence rows are the audit trail: they are
deleted only when an export is given (`--export-audit FILE`, admin/audit_export.py). Our rows are in the file
before their delete commits. DBOS's delete cannot share our transaction, so its workflows are written and fsynced
before the delete call. A write that fails stops the prune: nothing of that run is deleted, earlier runs of the
batch have their DBOS workflows deleted (and in the file) but keep our rows until the next prune. A run whose
workflows changed during the export (one resumed, a child started) is kept whole. A crash between the write and
the delete leaves the workflows in both the file and DBOS (the next prune writes them again, with the same key).
Without an export, only processed webhook_inbox rows and the runs' trace files go (admin/trace_files.py).
"""

import contextlib
from dataclasses import dataclass

from ddra.admin import run_delete
from ddra.admin.trace_files import TraceFiles
from ddra.storage import prune
from ddra.storage.db import Conn


@dataclass(frozen=True)
class _OldRows:
    days: float

    def not_yet(self, conn: Conn, workflow_ids: list[str]) -> list[str]:
        return prune.newer_runs(conn, workflow_ids, self.days)

    def count(self, conn: Conn, run_ids: list[str]) -> prune.Counts:
        return prune.count_runs(conn, run_ids, self.days)

    def delete(self, conn: Conn, run_ids: list[str], export: prune.Export) -> prune.Counts:
        return prune.delete_runs(conn, run_ids, self.days, export)


def run(
    conn: Conn,
    database_url: str,
    *,
    days: float,
    apply: bool,
    traces: TraceFiles,
    export: prune.Export | None = None,
    dbos_client: run_delete.ClientFactory = run_delete.dbos_client,
) -> list[str]:
    prune.check_days(days)
    with conn.transaction():
        old = prune.old_terminal_runs(conn, days)
        has_dbos = run_delete.has_dbos(conn)
    t = run_delete.Totals()
    with contextlib.ExitStack() as stack:
        client = stack.enter_context(dbos_client(database_url)) if has_dbos and old else None
        for i in range(0, len(old), prune.RUN_BATCH):
            chosen = old[i : i + prune.RUN_BATCH]
            run_delete.batch(conn, client, chosen, _OldRows(days), traces, t, apply=apply, export=export)
    loose = prune.delete_loose(conn, days, export=export) if apply else prune.count_loose(conn, days)
    t.counts += loose
    if apply and export is None:
        t.counts += prune.Counts(audit_events_no_run=prune.count_loose(conn, days).audit_events_no_run)
    verb = "deleted" if apply else "would delete"
    later = f"; with a later run of the same PR that is newer: {t.held_later}" if t.held_later else ""
    lines = [
        f"retention: {days:g} days",
        f"runs ended before the retention: {len(old)}; held back, a DBOS workflow still active: {t.held}{later}",
        *t.held_lines(),
    ]
    if export is not None:
        lines.append(
            f"{verb}: {t.dbos_text()}, audit_events {t.counts.audit_events}, evidence {t.counts.evidence},"
            f" audit_events with no run {t.counts.audit_events_no_run} (all in the export file),"
            f" processed webhook_inbox {t.counts.webhook_inbox}"
        )
    else:
        lines.append(f"{verb}: processed webhook_inbox {t.counts.webhook_inbox}")
    lines += traces.lines(verb)
    lines.append("kept: every repair_runs, action_ledger, usage_records, call_intents and spend_reservations row")
    if export is None:
        lines.append(
            f"kept, the audit trail: {t.dbos_text()}, audit_events {t.counts.audit_events}, evidence"
            f" {t.counts.evidence} and"
            f" audit_events with no run {t.counts.audit_events_no_run} older than the retention."
            " Pass --export-audit FILE to export them to the file and then delete them."
        )
    if not has_dbos:
        lines.append("no DBOS tables in this database (dbos.workflow_status): DBOS rows not checked")
    if not apply:
        lines.append("dry run: nothing deleted. Run again with --apply to delete.")
    return lines
