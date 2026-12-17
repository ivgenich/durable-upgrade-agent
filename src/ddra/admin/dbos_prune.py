"""DBOS's side of `ddra-admin prune`, through DBOS's own client API (DBOSClient.list_workflows, delete_workflows).

A run's workflow id is its run id (app/engine.py); its repair rounds are child workflows. A run's workflows are
deleted only when the run's workflow and every descendant are in a terminal DBOS status. One that is still active
(PENDING, ENQUEUED, DELAYED, SUSPENDED) holds the whole run back: its ddra rows are kept too. DBOS's delete removes
the workflow's status row and the rows that hang off it (inputs, outputs, step outputs); which tables those are is
DBOS's business, so no DBOS table is touched with our own SQL.
"""

from dataclasses import dataclass

from dbos import DBOSClient

TERMINAL = frozenset({"SUCCESS", "ERROR", "CANCELLED", "MAX_RECOVERY_ATTEMPTS_EXCEEDED"})


@dataclass(frozen=True)
class Plan:
    runs: list[str]  # runs whose DBOS rows (if any) may go, and so their ddra rows too
    held: list[str]  # runs kept: their workflow or a child is still active
    workflows: list[str]  # top-level workflow ids to delete (with their children)
    descendants: int  # child workflows that go with them


def plan(client: DBOSClient, run_ids: list[str]) -> Plan:
    if not run_ids:
        return Plan([], [], [], 0)
    found = {
        s.workflow_id: s.status
        for s in client.list_workflows(workflow_ids=run_ids, load_input=False, load_output=False)
    }
    held = {r for r, status in found.items() if status not in TERMINAL}
    descendants: dict[str, int] = {}
    for root in sorted(set(found) - held):
        statuses = _descendant_statuses(client, root)
        if any(s not in TERMINAL for s in statuses):
            held.add(root)
        else:
            descendants[root] = len(statuses)
    runs = [r for r in run_ids if r not in held]
    workflows = [r for r in runs if r in found]
    return Plan(runs, sorted(held), workflows, sum(descendants.get(w, 0) for w in workflows))


def delete(client: DBOSClient, p: Plan) -> None:
    if p.workflows:
        client.delete_workflows(p.workflows, delete_children=True)


def _descendant_statuses(client: DBOSClient, root: str) -> list[str]:
    out: list[str] = []
    level = [root]
    seen = {root}
    while level:
        listed = client.list_workflows(parent_workflow_id=level, load_input=False, load_output=False)
        children = [s for s in listed if s.workflow_id not in seen]
        seen.update(s.workflow_id for s in children)
        out += [s.status for s in children]
        level = [s.workflow_id for s in children]
    return out
