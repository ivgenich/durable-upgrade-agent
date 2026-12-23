"""`ddra-admin purge-repo OWNER/NAME`: delete what the database and the trace folders hold of one repository's ended
runs. Counts only, unless `apply`.

It deletes as prune does (admin/run_delete.py), with two differences. The runs are chosen by repository, not by age
(admin/purge_rows.py says which ones wait). And the DBOS workflows, audit and evidence rows go without an export too:
the point is that they are gone. With an export they are written to it before they go.

Kept: the repair_runs, action_ledger, usage_records, call_intents and spend_reservations rows. The two in front stop a
second run for the same head and a second push, and let the service know its own commits. The others are the spend the
caps are counted from. All hold names, numbers, hashes, states, costs and error texts of a write, and no code.
A purge that stops half-way is finished by the next one.
"""

import contextlib
from collections import Counter

from ddra.admin import run_delete
from ddra.admin.purge_rows import FREE, IN_USE, NOT_ENDED, RECENT, RepoRows
from ddra.admin.trace_files import TraceFiles
from ddra.storage import prune
from ddra.storage.db import Conn


class UnknownRepoError(Exception):
    """No run and no delivery of this repository is recorded."""


def _no_export(table: str, rows: list[str]) -> None:
    """The rows go without a copy."""


def run(
    conn: Conn,
    database_url: str,
    repo: str,
    *,
    apply: bool,
    traces: TraceFiles,
    export: prune.Export | None = None,
    dbos_client: run_delete.ClientFactory = run_delete.dbos_client,
) -> list[str]:
    rows = RepoRows(repo)
    if not rows.known(conn):
        raise UnknownRepoError(f"no run and no delivery of {repo} is recorded; check the name")
    why = rows.runs(conn)
    free = [run_id for run_id, reason in why.items() if reason == FREE]
    with conn.transaction():
        has_dbos = run_delete.has_dbos(conn)
    sink = export or _no_export
    t = run_delete.Totals()
    gone: set[str] = set()
    with contextlib.ExitStack() as stack:
        client = stack.enter_context(dbos_client(database_url)) if has_dbos and free else None
        for i in range(0, len(free), prune.RUN_BATCH):
            chosen = free[i : i + prune.RUN_BATCH]
            gone.update(run_delete.batch(conn, client, chosen, rows, traces, t, apply=apply, export=sink))
    held = [run_id for run_id in why if run_id not in gone]
    t.counts += rows.delete_loose(conn, held, sink) if apply else rows.count_loose(conn, held)
    lines = _lines(repo, why, len(gone), t, traces, apply=apply, exported=export is not None)
    if not has_dbos:
        lines.append("no DBOS tables in this database (dbos.workflow_status): DBOS rows not checked")
    if not apply:
        lines.append("dry run: nothing deleted. Run again with --apply to delete.")
    return lines


def _lines(
    repo: str, why: dict[str, str], gone: int, t: run_delete.Totals, traces: TraceFiles, *, apply: bool, exported: bool
) -> list[str]:
    verb = "deleted" if apply else "would delete"
    n = Counter(why.values())
    copy = "all in the export file" if exported else "no copy is made"
    lines = [
        f"repository: {repo}, in any letter case. Runs recorded: {len(why)}; may go: {gone}",
        f"held back whole: not ended {n[NOT_ENDED]}, ended in the last 24 hours {n[RECENT]}, a notice or status check"
        f" on GitHub not finished {n[IN_USE]}, a DBOS workflow still active {t.held}, a later run of the same PR"
        f" held back {t.held_later}",
        *t.held_lines(),
        f"{verb}: {t.dbos_text()}, audit_events {t.counts.audit_events}, evidence {t.counts.evidence},"
        f" audit_events with no run {t.counts.audit_events_no_run} ({copy}),"
        f" processed webhook_inbox {t.counts.webhook_inbox}",
        *traces.lines(verb),
        "kept: this repository's repair_runs and action_ledger rows (they stop a second run and a second push) and its"
        " usage_records, call_intents and spend_reservations rows (spend). They hold no code.",
        "kept: deliveries not processed yet or processed in the last 24 hours",
    ]
    if gone < len(why):
        lines.append("to finish: run this again when the runs held back have ended and 24 hours have passed")
    lines += [
        "not reached: database dumps, off-host copies and earlier export files still hold these rows (docs/DATA.md)",
        "a repository still on the service's list gets new runs and new rows: take it off the list before a purge",
    ]
    return lines
