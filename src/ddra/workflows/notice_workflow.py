"""The drainer's notice: one short word on the PR after the drainer ended a run from outside its workflow (a dead,
retired or stalled workflow, app/drainer.py). Without it the PR heard nothing, and a proposal kept asking for a
`/ddra approve` that nothing would read.

Its own DBOS workflow, started by the drainer under the current APPLICATION_VERSION with the id
`<run id>:notice:<n>` (notice_ids.py). A workflow of an older version cannot run new code, so the run's own workflow
could never post this. A start of the same id attaches to that workflow, and DBOS recovers it after a crash like any
other. The drainer starts number n + 1 when number n can no longer finish (dead, cancelled, left under a retired
version) or settled UNKNOWN (app/drainer.py). It is not a run: no repair_runs row, no run slot, and wakes never
reach it.

At most one comment or edit per run does not depend on the workflow id: it rests on the ledger rows
`<run>:outcome` and `<run>:handover` and the marker checks the two comment steps make before they write, so a
later notice number never writes again what an earlier one wrote.

A GitHub outage longer than the outage schedule (about 27 minutes) ends a notice UNKNOWN, also one that was still
looking for a lost proposal (settled `none: UNKNOWN`). The drainer starts a new one for it, up to its cap.

The same rules as an ending inside pr_run, through the same steps and ledger op keys, so a notice never repeats
what the run itself wrote: a posted proposal is edited to state the ending (outcome_steps.py); with none, a
hand-over comment is posted when pr_run would post one (handover_steps.py, DECISIONS "Hand-over comment");
otherwise nothing. An unclear GitHub answer is tried again after the durable outage sleeps.
"""

import logging
from typing import Any

from dbos import DBOS

from ddra.workflows import durable_retry, notice_steps
from ddra.workflows import pr_steps as s
from ddra.workflows.durable_retry import OutageError
from ddra.workflows.recovery_limit import MAX_RECOVERY_ATTEMPTS
from ddra.workflows.step_trace import bind_run

log = logging.getLogger(__name__)
OUTCOME, HANDOVER, NONE = "outcome", "handover", "none"


def choose(facts: dict[str, Any], comment_id: int | None) -> str:
    """Which notice, from the run's records. A hand-over only where pr_run._hand_over_due would post one: no
    proposal, both trees checked out, no push started, a NEEDS_HUMAN or FAILED ending with a reason. A run that
    entered AWAITING_APPROVAL may have posted a proposal even when none is found: it gets no hand-over, which would
    say "ddra posted no proposal"."""
    if comment_id is not None:
        return OUTCOME
    if (
        not facts["proposed"]
        and facts["checked_out"]
        and not facts["publishing"]
        and facts["state"] in ("NEEDS_HUMAN", "FAILED")
        and facts["reason"]
    ):
        return HANDOVER
    return NONE


@DBOS.workflow(max_recovery_attempts=MAX_RECOVERY_ATTEMPTS)  # past it, the drainer starts the next notice number
def run_notice(run_id: str) -> dict[str, Any]:
    bind_run(run_id)  # its step spans go to the run's trace file
    facts = notice_steps.notice_facts_step(run_id)
    if facts is None:
        log.warning("run %s: no notice, the run is missing or has not ended", run_id)
        return {"notice": NONE, "status": notice_steps.settle_notice_step(run_id, NONE, "CONFIRMED")}
    repo, pr, state, reason = facts["repo"], facts["pr"], facts["state"], facts["reason"]
    kind, status = NONE, "CONFIRMED"
    try:
        comment_id = facts["comment_id"]
        if comment_id is None and facts["proposed"]:
            comment_id = durable_retry.github(lambda: notice_steps.find_proposal_step(run_id, repo, pr))
            if comment_id is None:
                log.warning("run %s: entered AWAITING_APPROVAL but its proposal was not found; no notice", run_id)
        kind = choose(facts, comment_id)
        if kind == OUTCOME:
            assert comment_id is not None
            cid = comment_id
            status = durable_retry.until_clear(
                lambda: s.outcome_comment_step(run_id, repo, cid, state, reason, facts["commit"])
            )
        elif kind == HANDOVER:  # the work folder is gone by now: no diff, only the ending and its next step
            status = durable_retry.until_clear(lambda: s.handover_comment_step(run_id, repo, pr, state, reason, ""))
    except Exception as exc:
        if type(exc).__module__.startswith("dbos"):  # cancelled: the drainer starts the next notice number
            raise
        status = "UNKNOWN"
        level = logging.WARNING if isinstance(exc, OutageError) else logging.ERROR
        log.log(level, "run %s: notice not posted (%s: %s)", run_id, type(exc).__name__, exc, exc_info=level > 30)
    if status == "REJECTED":  # the PR or the comment is gone, or the PR is locked: skipped, and said so here
        log.warning("run %s: GitHub refused the %s notice (PR or comment gone, or PR locked); skipped", run_id, kind)
    elif status != "CONFIRMED":
        log.warning("run %s: the %s notice stayed unclear after the outage retries", run_id, kind)
    final = notice_steps.settle_notice_step(run_id, kind, status)
    return {"notice": kind, "status": final}
