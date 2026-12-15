"""Tell the PR how the run ended: edit our proposal comment: at most one edit per op key,
reconciled against GitHub's state.

The edit puts the outcome section on top and keeps the whole proposal (diff and hash) below it, so the PR still
shows what was proposed and approved. Only a proposal too long for GitHub's comment limit loses its tail.

Order, every time (including after a restart): the ledger row says CONFIRMED -> done. Otherwise read the comment:
if it already carries the outcome (an edit whose ledger update was lost) -> CONFIRMED without writing. Otherwise
edit it and record CONFIRMED. The edit is idempotent anyway; the read keeps the write count at one.

A failure here never changes the run's ending: GitHub trouble is retried briefly in the step, then recorded on the
ledger row (UNKNOWN or REJECTED). The workflow calls the step again after durable sleeps while it says UNKNOWN.
"""

import logging

import psycopg
from dbos import DBOS

from ddra.approval import outcome
from ddra.core import failpoints
from ddra.github.errors import GitHubError, RequestRejectedError
from ddra.github.retry import transient_retry
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage.db import connect
from ddra.workflows import runtime
from ddra.workflows.step_trace import annotate, traced

log = logging.getLogger(__name__)


COMMENT_MAX_CHARS = 65_536  # GitHub rejects a longer comment body
_SEPARATOR = "\n---\n\n"
_CUT_NOTE = "\n\n(proposal cut here to fit GitHub's comment limit)\n"


def op_key(run_id: str) -> str:
    return f"{run_id}:outcome"


def with_outcome(section: str, proposal: str) -> str:
    """The outcome section, then the original proposal unchanged (its tail cut only past GitHub's limit)."""
    room = COMMENT_MAX_CHARS - len(section) - len(_SEPARATOR)
    if len(proposal) > room:
        proposal = proposal[: room - len(_CUT_NOTE)] + _CUT_NOTE
    return section + _SEPARATOR + proposal


@DBOS.step()
@traced
def outcome_comment_step(
    run_id: str, repo: str, comment_id: int, state: str, reason: str, commit: str | None = None
) -> str:
    """Returns the ledger status of the edit."""
    rt = runtime.current()
    key = op_key(run_id)
    with connect(rt.database_url) as conn:
        conn.autocommit = True  # every ledger change is durable before the next GitHub call
        entry = ledger.record_comment_intent(conn, op_key=key, run_id=run_id, repo=repo)
        if entry.status is Status.CONFIRMED:
            return entry.status.value
        error: str | None = None
        try:
            status = _edit(repo, comment_id, outcome.render(run_id, state, reason, commit), run_id)
        except RequestRejectedError as exc:  # the comment was deleted, or is not ours
            status, error = Status.REJECTED, str(exc)[:300]
        except (GitHubError, psycopg.Error) as exc:
            status, error = Status.UNKNOWN, f"{type(exc).__name__}: {exc}"[:300]
        ledger.set_status(conn, key, status, error=error)
    if status is not Status.CONFIRMED:
        log.warning("run %s: outcome comment not written (%s)", run_id, status.value)
    annotate(status=status.value)
    return status.value


@transient_retry
def _edit(repo: str, comment_id: int, section: str, run_id: str) -> Status:
    gh = runtime.current().github(repo)
    path = f"/repos/{repo}/issues/comments/{comment_id}"
    proposal = str(gh.get(path).get("body", ""))
    if proposal.startswith(outcome.markers(run_id)):  # the marker can only be first if we put it there
        return Status.CONFIRMED  # an earlier edit landed; its ledger update was lost
    gh.patch(path, {"body": with_outcome(section, proposal)})
    failpoints.failpoint("pr.after_outcome_edit")  # edited, ledger not updated yet
    return Status.CONFIRMED
