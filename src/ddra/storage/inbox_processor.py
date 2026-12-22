"""Turn stored deliveries into runs or wake-ups. Safe to run in several workers and after a crash:

rows are claimed with FOR UPDATE SKIP LOCKED and a lease, and a row is marked processed in the same transaction
that created the run. Starting the workflow uses the run id as the workflow id, so a repeat start is a no-op.

CI events (check_run, check_suite, workflow_run) wake only the run whose PR they are about: the PRs the payload
lists, else the active runs whose head is that sha (the PR's first head, or a commit we pushed). One push fires
many CI events; waking every active run in the repo for each would multiply the polling for nothing.

Retries. Claiming a row commits attempts + 1 and a lease (claimed_at) before the delivery is handled, in its own
transaction. Success marks it processed. An exception rolls back only that delivery's work, records last_error and
keeps the lease, so the row waits lease_s and is retried, and the next rows are handled meanwhile (one poison
delivery used to fail every pass at the head of the queue). A worker that dies mid-delivery leaves the same lease
behind. After MAX_ATTEMPTS the row is no longer claimed; the sweeper marks it dead.

Late or repeated pull_request deliveries never redo a head. opened/synchronize start a run only for a head that has
never had one, and not when the PR's newest run (for another head) was created after the delivery's event time:
GitHub can deliver a push for H1 after H2's run started (or ended, maybe rejected by a human). Only `reopened` may
give an already-seen head a new generation of run, and only within storage.reopen_guard's bounds (newer than the
head's last run, at most 3 runs per head), so a replayed signed `reopened` body cannot buy run after run.

The allowlist applies here, so webhook mode and poll mode share it: a delivery that would start a run for a repo
not on it starts nothing. Wake-ups still reach a run that exists (one started before the repo left the list). The
repo's update bots (`bots_for`) work the same way: a PR by another author starts nothing, and a run started before
its bot left the operator's list is still woken.
"""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import psycopg

from ddra.core.update_bots import BotsFor, default_bots
from ddra.github.event_router import Action, canonical_repo, route
from ddra.storage import own_commits, reopen_guard, runs
from ddra.storage.db import Conn

log = logging.getLogger(__name__)
LEASE_S = 60.0  # a claim older than this belongs to a dead (or very stuck) worker: the row may be taken again
MAX_ATTEMPTS = 5  # then the sweeper (storage/inbox_sweep.py) marks the row dead, with an audit event

StartRun = Callable[[str], None]  # run_id -> start (or attach to) its workflow
WakeRun = Callable[[str], None]  # run_id -> send it a wake message
RepoGate = Callable[[str], bool]  # owner/name -> may a run start for it (the allowlist, core/repo_settings.py)
WAKE_FAILED = "wake_failed"  # the action of a delivery put back because a wake raised
NOT_ALLOWED = "ignore_not_allowed"  # the action of a run-starting delivery for a repo not on the allowlist


@dataclass(frozen=True)
class Processed:
    delivery_id: str
    action: str
    run_id: str | None


def _active_runs(conn: Conn, repo: str, pr_number: int | None) -> list[str]:
    if pr_number is None:
        rows = conn.execute(
            "SELECT run_id FROM repair_runs WHERE lower(repo) = lower(%s) AND NOT terminal", (repo,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT run_id FROM repair_runs WHERE lower(repo) = lower(%s) AND pr_number = %s AND NOT terminal",
            (repo, pr_number),
        ).fetchall()
    return [str(r[0]) for r in rows]


CI_EVENTS = frozenset({"check_run", "check_suite", "workflow_run"})


def _active_runs_for_sha(conn: Conn, repo: str, sha: str) -> list[str]:
    rows = conn.execute(
        "SELECT r.run_id FROM repair_runs r WHERE lower(r.repo) = lower(%s) AND NOT r.terminal"
        " AND (r.initial_head_sha = %s"
        " OR EXISTS (SELECT 1 FROM action_ledger a WHERE a.run_id = r.run_id AND a.result_sha = %s))"
        " ORDER BY r.run_id",
        (repo, sha, sha),
    ).fetchall()
    return [str(r[0]) for r in rows]


def _ci_targets(conn: Conn, event: str, repo: str, payload: dict[str, Any]) -> list[str]:
    body = payload.get(event) or {}
    numbers = sorted({int(p["number"]) for p in body.get("pull_requests") or [] if p.get("number") is not None})
    if numbers:
        return [run_id for n in numbers for run_id in _active_runs(conn, repo, n)]
    sha = body.get("head_sha")
    if sha:
        return _active_runs_for_sha(conn, repo, str(sha))
    return _active_runs(conn, repo, None)  # a payload with neither (not GitHub's shape): wake the repo, as before


def _start(conn: Conn, repo: str, pr_number: int, head: str, payload: dict[str, Any]) -> tuple[Action, list[str]]:
    pull = payload["pull_request"]
    repo = canonical_repo(repo, pull)  # GitHub's spelling, as a webhook has it: the new run's id uses it
    reopened = payload.get("action") == "reopened"
    event_at = pull.get("updated_at")
    seen = reopened and runs.has_run_for_head(conn, repo, pr_number, head)
    if seen and (why := reopen_guard.refusal(conn, repo, pr_number, head, str(event_at) if event_at else None)):
        reopen_guard.record(conn, repo, pr_number, head, why)
        return "ignore", []
    if not reopened:
        if runs.has_run_for_head(conn, repo, pr_number, head):  # a repeat or late copy: never a second run
            active = _active_runs(conn, repo, pr_number)
            return ("wake_run", active) if active else ("ignore", [])
        if event_at and runs.newer_run_for_other_head(conn, repo, pr_number, head, str(event_at)):
            return "ignore", []  # the PR had already moved on when this delivery's push happened
    base = str(pull.get("base", {}).get("sha", ""))
    created = runs.create(
        conn, repo=repo, pr_number=pr_number, head_sha=head, base_sha=base, generation=None, waiting=True
    )
    if created is not None:
        return "start_run", [created.run_id]
    # The PR moved while a run is active: wake it so it re-reads GitHub and sees it is superseded.
    return "wake_run", _active_runs(conn, repo, pr_number)


def _claim(conn: Conn, lease_s: float, max_attempts: int) -> str | None:
    """Take the oldest row nobody holds a live lease on, count the attempt and commit it before any work: a row that
    kills its worker outright still uses up its attempts and is then left to the sweeper to mark dead."""
    with conn.transaction():
        row = conn.execute(
            "SELECT delivery_id FROM webhook_inbox WHERE processed_at IS NULL AND attempts < %s"
            " AND (claimed_at IS NULL OR claimed_at < now() - make_interval(secs => %s))"
            " ORDER BY received_at LIMIT 1 FOR UPDATE SKIP LOCKED",
            (max_attempts, lease_s),
        ).fetchone()
        if row is None:
            return None
        conn.execute(
            "UPDATE webhook_inbox SET attempts = attempts + 1, claimed_at = now() WHERE delivery_id = %s", (row[0],)
        )
    return str(row[0])


def _route(
    conn: Conn,
    event: str,
    payload: dict[str, Any],
    allowed: RepoGate | None,
    bots_for: BotsFor,
    own_app: int | None,
    *,
    wake_only: bool = False,
) -> tuple[str, list[str]]:
    head = (payload.get("pull_request") or {}).get("head", {}).get("sha")
    ours = bool(head) and own_commits.is_our_commit(conn, str(head))
    decision = route(event, payload, is_our_commit=ours, bots_for=bots_for, own_app=own_app)
    run_ids: list[str] = []
    action: str = decision.action
    if decision.wake_active and decision.pr_number is not None:
        # Refused, so no new run; a run the PR already has reads the new state and ends, as for an unlisted repo.
        active = _active_runs(conn, decision.repo, decision.pr_number)
        return ("wake_run", active) if active else ("ignore", [])
    if decision.action == "start_run" and wake_only:
        # The run it was to wake may have ended since, for example on a person's reject. That starts no new one.
        active = _active_runs(conn, decision.repo, decision.pr_number) if decision.pr_number is not None else []
        return ("wake_run", active) if active else ("ignore", [])
    if decision.action == "start_run" and allowed is not None and not allowed(decision.repo):
        log.info("not starting a run for %s#%s: the repo is not on the allowlist", decision.repo, decision.pr_number)
        # A run still active on the PR is woken, so it reads the new head (or the reopen) and ends; no new run.
        active = _active_runs(conn, decision.repo, decision.pr_number) if decision.pr_number is not None else []
        return ("wake_run", active) if active else (NOT_ALLOWED, [])
    if decision.action == "start_run" and decision.pr_number is not None and decision.head_sha:
        action, run_ids = _start(conn, decision.repo, decision.pr_number, decision.head_sha, payload)
    elif decision.action == "wake_run" and event in CI_EVENTS:
        run_ids = _ci_targets(conn, event, decision.repo, payload)
    elif decision.action == "wake_run":
        run_ids = _active_runs(conn, decision.repo, decision.pr_number)
    return action, run_ids


def _deliver_again(conn: Conn, delivery_id: str) -> None:
    """Put a delivery whose wake failed back, with a fresh lease: it is handled again after lease_s, until its attempts
    are used up. It keeps its run_id, which marks it: it already did its other work, so from now on it only wakes."""
    with conn.transaction():
        conn.execute(
            "UPDATE webhook_inbox SET processed_at = NULL, claimed_at = now(), last_error = 'wake failed'"
            " WHERE delivery_id = %s",
            (delivery_id,),
        )


def process_one(
    conn: Conn,
    start: StartRun,
    wake: WakeRun,
    *,
    lease_s: float = LEASE_S,
    max_attempts: int = MAX_ATTEMPTS,
    allowed: RepoGate | None = None,
    bots_for: BotsFor = default_bots,
    own_app: int | None = None,
) -> Processed | None:
    """Handle the oldest unclaimed delivery. `allowed`: the allowlist; a run-starting delivery for a repo it refuses
    starts nothing (`ignore_not_allowed`). The service always passes it (app/main.py); None, for tests of the
    processor alone, lets every repo through. `bots_for`: each repo's update bots, passed by the service too.
    `own_app`: our App's id; a delivery about our own check wakes nothing."""
    delivery_id = _claim(conn, lease_s, max_attempts)
    if delivery_id is None:
        return None
    with conn.transaction():
        row = conn.execute(
            "SELECT event, payload, run_id IS NOT NULL FROM webhook_inbox"
            " WHERE delivery_id = %s AND processed_at IS NULL FOR UPDATE",
            (delivery_id,),
        ).fetchone()
        if row is None:
            return Processed(delivery_id, "already_processed", None)
        event = str(row[0])
        payload: dict[str, Any] = row[1] if isinstance(row[1], dict) else json.loads(str(row[1]))
        try:
            with conn.transaction():  # a savepoint: a failure undoes only this delivery's work
                action, run_ids = _route(conn, event, payload, allowed, bots_for, own_app, wake_only=bool(row[2]))
                conn.execute(
                    "UPDATE webhook_inbox SET processed_at = now(), claimed_at = NULL, run_id = %s"
                    " WHERE delivery_id = %s",
                    (run_ids[0] if run_ids else None, delivery_id),
                )
        except psycopg.OperationalError:
            raise  # the connection itself is gone: nothing can be recorded, the lease runs out and it is retried
        except Exception as exc:
            # Keep the lease (claimed_at) as the back-off: retried after lease_s, dead after max_attempts.
            log.warning("delivery %s failed: %s", delivery_id, exc)
            conn.execute(
                "UPDATE webhook_inbox SET last_error = %s WHERE delivery_id = %s",
                (f"{type(exc).__name__}: {exc}"[:500], delivery_id),
            )
            action, run_ids = "failed", []
    # After commit. A crash before a start is repaired by the drainer's resume pass. A crash before a wake is not: the
    # run then sees the news at its next poll of GitHub. Both are idempotent.
    failed = False
    for run_id in run_ids:
        if action == "start_run":
            start(run_id)
            continue
        try:
            wake(run_id)
        except Exception:  # one wake must not stop the others, or the rest of the pass
            log.exception("run %s: wake for delivery %s failed", run_id, delivery_id)
            failed = True
    if failed:
        _deliver_again(conn, delivery_id)
        action = WAKE_FAILED
    return Processed(delivery_id, action, run_ids[0] if run_ids else None)


def drain(
    conn: Conn,
    start: StartRun,
    wake: WakeRun,
    limit: int = 100,
    *,
    lease_s: float = LEASE_S,
    max_attempts: int = MAX_ATTEMPTS,
    allowed: RepoGate | None = None,
    bots_for: BotsFor = default_bots,
    own_app: int | None = None,
) -> list[Processed]:
    """Process up to `limit` deliveries. A delivery that fails is recorded and skipped: it never blocks the rest."""
    done: list[Processed] = []
    while len(done) < limit and (
        item := process_one(
            conn,
            start,
            wake,
            lease_s=lease_s,
            max_attempts=max_attempts,
            allowed=allowed,
            bots_for=bots_for,
            own_app=own_app,
        )
    ):
        done.append(item)
    return done
