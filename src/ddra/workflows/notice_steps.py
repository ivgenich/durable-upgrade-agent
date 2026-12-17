"""The steps of the drainer's notice (notice_workflow.py): what the ended run left on record, a lost proposal found
again on GitHub, and the notice's ledger row settled.

What the run posted is read from records, never from the old workflow's memory: the run row and its audit trail
(the states it entered, its ending's data), the action ledger (COMMIT rows: a push started), and the proposal
comment id that DBOS recorded as the output of the run's `post_proposal_step`. That output is in the database, so
it is there for a run any version started.
"""

import logging
from typing import Any

from dbos import DBOS

from ddra.approval import proposal
from ddra.core.states import TERMINAL, State
from ddra.github.retry import transient_retry
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows import runtime
from ddra.workflows.db_retry import with_db
from ddra.workflows.notice_ids import op_key
from ddra.workflows.step_trace import annotate, traced

log = logging.getLogger(__name__)
PROPOSAL_STEP = "post_proposal_step"


def record_due(conn: Conn, run_id: str, repo: str) -> None:
    """The notice's ledger row, INTENT. The drainer writes it in the transaction that ends the run, so a crash
    before the notice workflow starts leaves a row the next pass finds (ledger.unsettled_comments)."""
    ledger.record_comment_intent(conn, op_key=op_key(run_id), run_id=run_id, repo=repo)


@DBOS.step()
@traced
def notice_facts_step(run_id: str) -> dict[str, Any] | None:
    """None if the run is missing or has not ended (nothing to tell yet). The reads are run again across a lost
    connection (db_retry.with_db): they only read."""
    found = with_db(runtime.current().database_url, lambda conn: _records(conn, run_id))
    if found is None:
        return None
    run, entered, ending, commits = found
    pushed = next((e.result_sha for e in commits if e.status is Status.CONFIRMED and e.result_sha), None)
    facts = {
        "repo": run.repo,
        "pr": run.pr_number,
        "state": run.state.value,
        "reason": run.reason_code or "",
        "commit": ending.get("commit") or pushed,
        "proposed": State.AWAITING_APPROVAL.value in entered,
        "checked_out": State.REPAIRING.value in entered,  # both trees were checked out before REPAIRING
        "publishing": State.PUBLISHING.value in entered or bool(commits),
        "comment_id": recorded_proposal_id(run_id),
    }
    annotate(state=facts["state"], proposed=facts["proposed"], comment_id=facts["comment_id"])
    return facts


def _records(conn: Conn, run_id: str) -> tuple[runs.Run, frozenset[str], dict[str, Any], list[ledger.Entry]] | None:
    run = runs.get(conn, run_id)
    if run is None or run.state not in TERMINAL:
        return None
    return run, runs.states_entered(conn, run_id), runs.last_transition(conn, run_id), ledger.for_run(conn, run_id)


def recorded_proposal_id(run_id: str) -> int | None:
    """The comment id the run's workflow recorded for its proposal post, or None (no post, or not recorded). A
    recorded attempt that raised is skipped and the search goes on."""
    steps = DBOS.list_workflow_steps(run_id, load_output=False)
    for i, step in enumerate(steps):
        if step["function_name"].rsplit(".", 1)[-1] != PROPOSAL_STEP:
            continue
        loaded = DBOS.list_workflow_steps(run_id, load_output=True, offset=i, limit=1)
        if not loaded or loaded[0]["error"] is not None:
            continue
        output = loaded[0]["output"]
        if isinstance(output, int) and not isinstance(output, bool):
            return output
    return None


@DBOS.step()
@traced
@transient_retry
def find_proposal_step(run_id: str, repo: str, pr: int) -> int | None:
    """The run entered AWAITING_APPROVAL but its post's output is not on record (a crash between the post and the
    record): look for its proposal on GitHub by our marker and bot login."""
    rt = runtime.current()
    instance = with_db(rt.database_url, lambda conn: runs.instance_id(conn, run_id))  # a read
    found = proposal.find_run_proposal(rt.github(repo), repo, pr, run_id, author=rt.bot_login, instance=instance)
    annotate(found=found is not None)
    return None if found is None else int(found["id"])


@DBOS.step()
@traced
def settle_notice_step(run_id: str, kind: str, status: str) -> str:
    """Close the notice's ledger row: CONFIRMED (posted, edited, or nothing due), REJECTED (the PR or comment is
    gone or locked), UNKNOWN (GitHub stayed unclear). The drainer starts a new notice for an UNKNOWN row (up to its
    attempt cap), never for a CONFIRMED or REJECTED one. The row is the drainer's (record_due); with none, nothing
    is written. The update sets the same values when run again, so it is safe across a lost connection."""
    final = {"CONFIRMED": Status.CONFIRMED, "REJECTED": Status.REJECTED}.get(status, Status.UNKNOWN)
    with_db(
        runtime.current().database_url,
        lambda conn: ledger.settle_comment(conn, op_key(run_id), final, error=f"{kind}: {status}"),
    )
    annotate(kind=kind, status=final.value)
    return final.value
