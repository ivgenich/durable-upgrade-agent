"""The DBOS workflows `ddra-admin prune --export-audit` writes to the export file before DBOS deletes them.

Their step outputs hold the model turns, so they are part of the audit trail. One record per workflow, the
top-level one and every descendant: {"table":"dbos_workflows","row":{...}}. The row holds the status fields
DBOSClient.list_workflows gives (input, output and error included), "run_id" (the run the workflow belongs to) and
"steps": the step rows DBOSClient.list_workflow_steps gives, each with its output and error. (table,
row.workflow_id) identifies a record.

DBOS hands back input and outputs deserialised; a value it cannot deserialise comes back as the stored string, and
that string goes in the file. A value JSON cannot hold is written as text: an exception as its type and message,
bytes as base64, anything else as its repr. So building a record never fails on a value.

DBOS's delete and our file cannot share one transaction. So the order is, per run: export, read again, delete
(admin/run_delete.py). A write that fails leaves the run's workflows in DBOS; a run whose workflows changed during
the export is kept whole; a crash after the write but before the delete leaves them both in the file and in DBOS.
The next prune writes them again: a duplicate with the same key. A workflow's DBOS notifications (empty wake
messages) go with it by cascade and are not written.
Read through DBOS's client only; no DBOS table is touched with our own SQL.
"""

import base64
import contextlib
import dataclasses
import datetime
import json
from collections.abc import Callable, Mapping

from dbos import DBOSClient, WorkflowStatus

from ddra.workflows.notice_ids import run_of

TABLE = "dbos_workflows"
RUN_WORKFLOW = "pr_run"  # workflows/pr_workflow.py: a run's own workflow, as DBOS names it

Write = Callable[[str, list[str]], None]


def export(client: DBOSClient, workflows: list[str], write: Write) -> list[str]:
    """Hand every workflow in `workflows` and each descendant to `write`, one top-level tree per call, so only one
    tree's step outputs are in memory at a time. Returns the ids written."""
    written: list[str] = []
    for root in workflows:
        tree = records(client, root)
        if tree:
            write(TABLE, [row for _, row in tree])
        written += [wid for wid, _ in tree]
    return written


def records(client: DBOSClient, root: str) -> list[tuple[str, str]]:
    """The workflow `root` and every descendant (parents before children): (workflow id, JSON text)."""
    run = {root: run_of(root)}
    out: list[tuple[str, str]] = []
    seen = {root}
    level = client.list_workflows(workflow_ids=[root], load_input=True, load_output=True)
    while level:
        out += [(s.workflow_id, _record(client, s, run[s.workflow_id])) for s in level]
        listed = client.list_workflows(
            parent_workflow_id=[s.workflow_id for s in level], load_input=True, load_output=True
        )
        level = [s for s in listed if s.workflow_id not in seen]
        for s in level:  # the PR's next run is a child too, with the workflow name of a run; a round is its run's
            own = s.name == RUN_WORKFLOW
            run[s.workflow_id] = s.workflow_id if own else run[s.parent_workflow_id or root]
        seen.update(s.workflow_id for s in level)
    return out


def _record(client: DBOSClient, status: WorkflowStatus, run: str) -> str:
    steps = client.list_workflow_steps(status.workflow_id, load_output=True)
    fields = {**vars(status), "run_id": run}
    body = ",".join(f"{json.dumps(k)}:{_value(v)}" for k, v in fields.items())
    return "{" + body + ',"steps":[' + ",".join(_object(step) for step in steps) + "]}"


def _object(fields: Mapping[str, object]) -> str:
    return "{" + ",".join(f"{json.dumps(str(k))}:{_value(v)}" for k, v in fields.items()) + "}"


def _value(value: object) -> str:
    """One field as JSON. A field that still cannot be written (a cycle, NaN, an object whose attributes raise) is
    written as its repr, so building a record never fails on a value."""
    try:
        return json.dumps(value, default=_plain, allow_nan=False)
    except Exception:
        return json.dumps(_repr(value))


def _plain(value: object) -> object:
    if isinstance(value, BaseException):
        return {"exception": type(value).__qualname__, "message": _text(value)}
    if isinstance(value, bytes | bytearray | memoryview):
        return {"base64": base64.b64encode(bytes(value)).decode()}
    if isinstance(value, set | frozenset):
        return list(value)
    if isinstance(value, datetime.date | datetime.time):
        return value.isoformat()
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: getattr(value, f.name, None) for f in dataclasses.fields(value)}
    dump = getattr(value, "model_dump", None)  # a pydantic model
    if callable(dump):
        with contextlib.suppress(Exception):  # its repr below is still a record
            return dump(mode="json")
    return _repr(value)


def _text(value: BaseException) -> str:
    try:
        return str(value)
    except Exception:
        return _repr(value)


def _repr(value: object) -> str:
    try:
        return repr(value)
    except Exception:
        return f"<{type(value).__qualname__}: unprintable>"
