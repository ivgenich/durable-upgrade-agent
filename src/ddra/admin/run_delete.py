"""The delete that `ddra-admin prune` and `ddra-admin purge-repo` share: one batch of ended runs, whole or not at all.

The caller chooses the runs and says, through `Rows`, which of our rows go and which runs may go. The order, per
batch: DBOS's view of the runs' workflows (admin/dbos_prune.py), and with `apply` that view again; per run, its
workflows are handed to the export, read again, and deleted only if unchanged; then our rows go in one transaction;
then the runs' trace files.

A run is held back whole when one of its workflows is active or changed meanwhile, or when a later run may not go
yet. That last rule is needed because a run that was superseded starts the PR's next run from its own workflow. DBOS
records the next run as its child, and its delete takes the children too.
"""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from typing import Protocol

from dbos import DBOSClient

from ddra.admin import dbos_export, dbos_prune
from ddra.admin.trace_files import TraceFiles
from ddra.storage import prune
from ddra.storage.db import Conn
from ddra.workflows.notice_ids import run_of

HELD_SHOWN = 5
ClientFactory = Callable[[str], AbstractContextManager[DBOSClient]]


@contextmanager
def dbos_client(database_url: str) -> Iterator[DBOSClient]:
    client = DBOSClient(system_database_url=database_url)
    try:
        yield client
    finally:
        client.destroy()


def has_dbos(conn: Conn) -> bool:
    return conn.execute("SELECT to_regclass('dbos.workflow_status')").fetchone() not in (None, (None,))


class Rows(Protocol):
    """Our rows of the chosen runs. Both `count` and `delete` test again that each run may go."""

    def not_yet(self, conn: Conn, workflow_ids: list[str]) -> list[str]:
        """Those of `workflow_ids` that are runs which may not go."""
        ...

    def count(self, conn: Conn, run_ids: list[str]) -> prune.Counts: ...

    def delete(self, conn: Conn, run_ids: list[str], export: prune.Export) -> prune.Counts: ...


@dataclass
class Totals:
    held_runs: set[str] = field(default_factory=set)  # a DBOS workflow still active, or changed or gone meanwhile
    held_later: int = 0  # a later run of the same PR may not go yet
    roots: set[str] = field(default_factory=set)  # the runs' own workflows and their notices
    workflows: set[str] = field(default_factory=set)  # those deleted (or to delete), with every child
    counts: prune.Counts = field(default_factory=prune.Counts)

    @property
    def held(self) -> int:
        return len(self.held_runs)

    def held_lines(self) -> list[str]:
        """Which runs an active workflow holds: a few ids, and what to do about one that never ends."""
        if not self.held_runs:
            return []
        shown = ", ".join(sorted(self.held_runs)[:HELD_SHOWN]) + (", ..." if self.held > HELD_SHOWN else "")
        return [
            f"with a workflow still active, or changed or deleted meanwhile: {shown}. Still listed days after the run"
            " ended: see docs/OPERATIONS.md, A run that is always held back"
        ]

    def dbos_text(self) -> str:
        children = len(self.workflows - self.roots)
        return f"DBOS workflows {len(self.workflows) - children} (and {children} child workflows)"


def batch(
    conn: Conn,
    client: DBOSClient | None,
    runs: list[str],
    rows: Rows,
    traces: TraceFiles,
    t: Totals,
    *,
    apply: bool,
    export: prune.Export | None,
) -> list[str]:
    """Count or delete one batch of runs. Returns the runs not held back. Without an export nothing in the database
    goes, with `apply` too: the workflows and rows are only counted, and the trace files go."""
    p = dbos_prune.plan(client, runs) if client is not None else dbos_prune.Plan(runs, [], [], {})
    t.held_runs.update(p.held)
    later = _with_a_later_run(conn, p, rows)
    t.held_later += len(later)
    keep = [r for r in p.runs if r not in later]
    workflows = [w for w in p.workflows if run_of(w) not in later]
    t.roots.update(workflows)
    if apply and export is not None:
        if client is not None:
            still = dbos_prune.recheck(client, workflows)
            dropped = {run_of(w) for w in set(workflows) - set(still)}  # runs, not workflow ids
            t.held_runs |= dropped
            changed = _export_and_delete(client, [w for w in still if run_of(w) not in dropped], export, t)
            keep = [r for r in keep if r not in dropped | changed]
        t.counts += rows.delete(conn, keep, export)
    else:
        for w in workflows:
            t.workflows |= {w} | p.descendants[w]
        t.counts += rows.count(conn, keep)
    traces.remove(keep, apply=apply)
    return keep


def _with_a_later_run(conn: Conn, p: dbos_prune.Plan, rows: Rows) -> set[str]:
    children = sorted(set().union(*p.descendants.values()))
    not_yet = set(rows.not_yet(conn, children)) if children else set()
    return {run_of(w) for w, below in p.descendants.items() if below & not_yet}


def _export_and_delete(client: DBOSClient, workflows: list[str], export: prune.Export, t: Totals) -> set[str]:
    """Per run: write its workflows (fsynced; a failed write raises before any delete), read them again, and delete
    them only if they are unchanged. Returns the runs kept because a workflow changed during the export: their
    rows already in the file are duplicates the next prune writes again. A run whose workflow went as the child of an
    earlier one of this batch needs nothing more."""
    by_run: dict[str, list[str]] = {}
    for w in workflows:
        by_run.setdefault(run_of(w), []).append(w)
    changed: set[str] = set()
    for run_id, of_run in by_run.items():
        roots = [w for w in of_run if w not in t.workflows]
        if not roots:
            continue
        written = dbos_export.export(client, roots, export)
        if not dbos_prune.unchanged(client, roots, set(written)):
            changed.add(run_id)
            continue
        dbos_prune.delete(client, roots)
        t.workflows.update(written)
    t.held_runs |= changed
    return changed
