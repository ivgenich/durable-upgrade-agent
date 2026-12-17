"""Ids of a run's notice (workflows/notice_workflow.py): its DBOS workflow id and its ledger row's op key.

Both derive from the run id alone, so a later start attaches to the same workflow and a later intent is the
same row. A run id ends with a head sha or `:g<n>`, so `<run id>:notice` is never another run's id.
"""

SUFFIX = ":notice"


def notice_id(run_id: str) -> str:
    """The notice workflow's DBOS id."""
    return run_id + SUFFIX


def op_key(run_id: str) -> str:
    """The notice's action_ledger row (kind COMMENT): INTENT when the drainer ends the run, settled by the notice."""
    return run_id + SUFFIX
