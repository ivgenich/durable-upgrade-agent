"""Run bookkeeping: clock, recorded policy, state changes, cleanup, and the successor run."""

import time
from pathlib import Path
from typing import Any

import psycopg
from dbos import DBOS

from ddra.core.states import State
from ddra.github.event_router import refusal
from ddra.github.retry import transient_retry
from ddra.publish import ledger
from ddra.storage import runs
from ddra.storage.db import Conn, connect
from ddra.verification import auto_rule
from ddra.workflows import leftovers, push_route, run_endings, runtime
from ddra.workflows.db_retry import with_db
from ddra.workflows.step_trace import annotate, traced

SUCCESSOR_GRACE_S = 300.0  # how long GitHub may still show a superseded run's own head before we believe it

# States in which the run may still read its work folders (the proposal diff reads the head tree).
NEEDS_FOLDERS = frozenset({State.RECEIVED, State.PREFLIGHT, State.REPAIRING, State.VERIFYING, State.AWAITING_APPROVAL})


@DBOS.step()
@traced
def now_step() -> float:
    return time.time()


@DBOS.step()
@traced
def policy_step(test_outcomes: str | None = None, rule: str | None = None, repo: str | None = None) -> str:
    """The run's push route, recorded once, so a config change between a crash and the restart cannot change a
    run's path. `auto` records `approve_first` for every run: auto is turned off (workflows/push_route.py). The one
    way past that is `rule`, the off-by-default auto rule's result; it counts only while DDRA_AUTO_RULE names it.
    The policy is the repo's own (`repo`, core/repo_settings.py), which can only narrow DDRA_PUSH_POLICY."""
    rt = runtime.current()
    counted = rule if rt.auto_rule == auto_rule.PRISTINE_CANARY else None
    return push_route.decide(rt.push_policy_for(repo), test_outcomes, counted)


@DBOS.step()
@traced
def transition_step(run_id: str, state: str, reason: str | None = None, data: dict[str, Any] | None = None) -> None:
    annotate(to=state, reason=reason)
    # Safe to repeat: a move to the state the run is already in is a no-op, with no second audit row.
    with_db(
        runtime.current().database_url,
        lambda conn: runs.transition(conn, run_id, State(state), reason=reason, data=data),
    )


@DBOS.step()
@traced
def fail_step(run_id: str, reason: str, detail: str) -> dict[str, str] | None:
    """End the run after an unexpected error: FAILED, unless the ledger shows it may have pushed (then NEEDS_HUMAN,
    never FAILED, which would free the PR for a second write). If the run had already ended, its actual ending.
    None only if the run does not exist. Safe to repeat: once the run has ended, end_after_error changes nothing."""

    def end(conn: Conn) -> dict[str, str] | None:
        ended = run_endings.end_after_error(conn, run_id, reason, detail)
        conn.commit()
        return _ending(conn, run_id) if ended is None else {"state": ended[0].value, "reason": ended[1]}

    return with_db(runtime.current().database_url, end)


def ended_state(run_id: str) -> dict[str, str] | None:
    """Not a step: the run's recorded ending, read fresh. For an old recorded fail_step output of None."""
    try:
        with connect(runtime.current().database_url) as conn:
            return _ending(conn, run_id)
    except psycopg.Error:
        return None


def _ending(conn: Conn, run_id: str) -> dict[str, str] | None:
    run = runs.get(conn, run_id)
    conn.commit()
    if run is None:
        return None
    return {"state": run.state.value, "reason": run.reason_code or ""}


def needs_work_folders(run_id: str) -> bool:
    """Not a step: read on every replay. Once the run is past approval its folders are never read again, so a replay
    of a long CI or review wait does not download two tarballs (and cannot fail on them). Unsure -> True."""
    try:
        with connect(runtime.current().database_url) as conn:
            run = runs.get(conn, run_id)
    except psycopg.Error:
        return True
    return run is None or run.state in NEEDS_FOLDERS


@DBOS.step()
@traced
def cleanup_step(run_id: str, work: str) -> None:
    """Every ending removes the run's Docker volumes and host work folder (idempotent; workflows/leftovers.py)."""
    leftovers.remove(run_id, Path(work))


@DBOS.step()
@traced
@transient_retry
def successor_step(repo: str, pr: int, ended_run_id: str) -> str | None:
    """After a run is superseded, the PR's current head gets its own run (the new head's webhook was spent as a
    wake for the old run). Returns the new run id, or None. If this step fails, the drainer's reaper retries it.

    Its database block is not wrapped in db_retry.with_db: a retry after a commit whose answer was lost would find
    the new run already there, then record and return "no successor". The new run would still start (the drainer's
    resume_active starts any unfinished run that has no workflow), but the superseded run's record would name no
    successor. A lost connection here fails the step instead; the run has already ended, and the reaper creates the
    successor later.

    While the sandbox engine is down it makes no run and records nothing: a successor started now would only fail
    after about 30 minutes (docker_unavailable). The question stays open, and the reaper, which runs only while the
    engine answers, creates the successor then (within its 24-hour window). The step's place in the workflow is the
    same either way; only its answer differs, and a replay reads the recorded one."""
    if runtime.current().engine_down():
        return None
    return create_successor(repo, pr, ended_run_id)


def create_successor(repo: str, pr: int, ended_run_id: str) -> str | None:
    """Shared by successor_step and the reaper. Returns the new run id, or None (PR closed, a run already exists, not
    decided yet, the repo is no longer on the allowlist, or the PR's bot is no longer on the repo's list). The
    question is recorded as settled whenever it has an answer, so the reaper stops polling.

    GitHub still showing the ended run's own first head means one of two things: its head update has not shown yet
    (right after the supersede: leave it unsettled, the reaper looks again), or the branch was force-pushed back to
    that head. Once SUCCESSOR_GRACE_S has passed since the run ended, it is the latter: a real head, so it gets a new
    generation of run. A head that is our own commit needs no run: settled with none."""
    rt = runtime.current()
    if not rt.allows(repo):  # the repo left the list: no new run, like the inbox (storage/inbox_processor.py)
        with connect(rt.database_url) as conn:
            runs.record_successor(conn, ended_run_id, None)
            conn.commit()
        return None
    pull = rt.github(repo).get(f"/repos/{repo}/pulls/{pr}")
    head = str(pull["head"]["sha"])
    with connect(rt.database_url) as conn:
        ended = runs.get(conn, ended_run_id)
        if ended is not None and head == ended.initial_head_sha and not ledger.is_our_commit(conn, head):
            age = runs.seconds_since_update(conn, ended_run_id)
            if age is None or age < SUCCESSOR_GRACE_S:
                conn.commit()
                return None
        run = None
        taken = refusal(repo, pull, rt.update_bots_for(repo)) is None  # its bot may have left the list
        if taken and pull.get("state", "open") == "open" and not ledger.is_our_commit(conn, head):
            base = str(pull["base"]["sha"])
            run = runs.create(conn, repo=repo, pr_number=pr, head_sha=head, base_sha=base, generation=None)
        runs.record_successor(conn, ended_run_id, run.run_id if run else None)
        conn.commit()
    return run.run_id if run else None
