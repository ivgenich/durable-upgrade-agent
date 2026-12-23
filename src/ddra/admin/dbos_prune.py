"""DBOS's side of `ddra-admin prune` and `purge-repo`, through DBOS's own client API (DBOSClient.list_workflows,
delete_workflows).

A run's workflow id is its run id (app/engine.py); its repair rounds are child workflows. A run the drainer ended
may also have notice workflows, `<run id>:notice:<n>` (workflows/notice_ids.py): they belong to the run, hold it back
and are deleted with it. A run's workflows are deleted only when each of them and every descendant are in a terminal
DBOS status. One that is still active (PENDING, ENQUEUED, DELAYED, SUSPENDED) holds the whole run back: its ddra
rows are kept too. DBOS's delete removes
the workflow's status, input, output and step-output rows; its notifications, events, event history and streams go
by foreign-key cascade (tests/integration/test_prune.py pins that list). No DBOS table is touched with our own SQL.
recheck() reads the workflows again before the export, so one resumed by hand meanwhile is kept.
delete() runs per run, only after admin/dbos_export.py has written the run's workflows to the export file, and
only if unchanged() then finds every one of them still terminal and no workflow beyond those written (a child
started during the export). Otherwise the run is kept whole (admin/run_delete.py). The export and the delete cannot
share one transaction: a crash between them leaves the workflows both in the file and in DBOS, and DBOS's delete
does not filter by status, so a workflow resumed between the last read and the delete call still goes.
"""

from collections.abc import Collection
from dataclasses import dataclass

from dbos import DBOSClient

from ddra.workflows import notice_ids

TERMINAL = frozenset({"SUCCESS", "ERROR", "CANCELLED", "MAX_RECOVERY_ATTEMPTS_EXCEEDED"})


@dataclass(frozen=True)
class Plan:
    runs: list[str]  # runs whose DBOS rows (if any) may go, and so their ddra rows too
    held: list[str]  # runs kept: their workflow or a child is still active
    workflows: list[str]  # top-level workflow ids to delete (with their children), notice workflows included
    descendants: dict[str, frozenset[str]]  # per workflow to delete: the child workflows that go with it


def plan(client: DBOSClient, run_ids: list[str]) -> Plan:
    if not run_ids:
        return Plan([], [], [], {})
    listed = [
        *client.list_workflows(workflow_ids=run_ids, load_input=False, load_output=False),
        *client.list_workflows(
            workflow_id_prefix=[notice_ids.prefix(r) for r in run_ids], load_input=False, load_output=False
        ),
    ]
    found = {s.workflow_id: s.status for s in listed}
    owner = {w: notice_ids.run_of(w) for w in found}
    held = {owner[w] for w, status in found.items() if status not in TERMINAL}
    descendants: dict[str, frozenset[str]] = {}
    for root in sorted(w for w in found if owner[w] not in held):
        below = _descendants(client, root)
        if any(s not in TERMINAL for s in below.values()) or _notice_active(client, below):
            held.add(owner[root])
        else:
            descendants[root] = frozenset(below)
    runs = [r for r in run_ids if r not in held]
    workflows = sorted((w for w in found if owner[w] in set(runs)), key=lambda w: (owner[w], w != owner[w], w))
    return Plan(runs, sorted(held), workflows, {w: descendants[w] for w in workflows})


def recheck(client: DBOSClient, workflows: list[str]) -> list[str]:
    """Read the workflows again right before the delete: those still terminal, with every descendant terminal too.
    One resumed by hand since plan() drops out (its run is then kept whole)."""
    if not workflows:
        return []
    listed = client.list_workflows(workflow_ids=workflows, status=sorted(TERMINAL), load_input=False, load_output=False)
    still = {s.workflow_id for s in listed}
    out: list[str] = []
    for w in workflows:
        below = _descendants(client, w) if w in still else {}
        if w in still and all(x in TERMINAL for x in below.values()) and not _notice_active(client, below):
            out.append(w)
    return out


def unchanged(client: DBOSClient, roots: list[str], written: set[str]) -> bool:
    """After the export: are `roots` and all their descendants still terminal, and exactly the workflows written?"""
    listed = client.list_workflows(workflow_ids=roots, load_input=False, load_output=False)
    found: dict[str, str] = {s.workflow_id: s.status for s in listed}
    for root in roots:
        found.update(_descendants(client, root))
    if set(found) != written or not set(roots) <= written or any(s not in TERMINAL for s in found.values()):
        return False
    return not _notice_active(client, set(found) - set(roots))


def delete(client: DBOSClient, workflows: list[str]) -> None:
    if workflows:
        client.delete_workflows(workflows, delete_children=True)


def _notice_active(client: DBOSClient, below: Collection[str]) -> bool:
    """Is a notice of a run among these descendants still active? A descendant may be the PR's next run. Its notices
    are not descendants, but they hold that run back, so its workflow must not go with the run that started it."""
    if not below:
        return False
    listed = client.list_workflows(
        workflow_id_prefix=[notice_ids.prefix(w) for w in sorted(below)], load_input=False, load_output=False
    )
    return any(s.status not in TERMINAL for s in listed)


def _descendants(client: DBOSClient, root: str) -> dict[str, str]:
    """Every descendant of `root` (by parent_workflow_id, as DBOS's delete_children follows) and its status."""
    out: dict[str, str] = {}
    level = [root]
    seen = {root}
    while level:
        listed = client.list_workflows(parent_workflow_id=level, load_input=False, load_output=False)
        children = [s for s in listed if s.workflow_id not in seen]
        seen.update(s.workflow_id for s in children)
        out.update((s.workflow_id, s.status) for s in children)
        level = [s.workflow_id for s in children]
    return out
