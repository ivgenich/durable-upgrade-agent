"""Ids of a run's notice (workflows/notice_workflow.py): its DBOS workflow ids and its ledger row's op key.

One ledger row per run, `<run id>:notice`. Its `attempts` column numbers the notice workflow: `<run id>:notice:<n>`.
A start of the same n attaches to that workflow. The drainer moves to n + 1 only when workflow n can no longer
finish (dead, cancelled, left under a retired version) or ended unclear. A run id ends with a head sha or `:g<n>`,
so none of these ids is another run's id.
"""

SUFFIX = ":notice"


def op_key(run_id: str) -> str:
    """The notice's action_ledger row (kind COMMENT): INTENT when the drainer ends the run, settled by the notice."""
    return run_id + SUFFIX


def prefix(run_id: str) -> str:
    """What every notice workflow id of the run starts with."""
    return f"{run_id}{SUFFIX}:"


def notice_id(run_id: str, attempt: int = 0) -> str:
    """The DBOS id of the run's notice workflow number `attempt`."""
    return f"{prefix(run_id)}{attempt}"


def run_of(workflow_id: str) -> str:
    """The run a workflow id belongs to: the run's own workflow, or one of its notices."""
    head, sep, tail = workflow_id.rpartition(f"{SUFFIX}:")
    return head if sep and tail.isdigit() else workflow_id
