"""Publish at most one commit on the branch per op key, whatever crashes or lost responses happen in between.

Order, every time (including after a restart):
  1. ledger says CONFIRMED            -> done, return the recorded sha
  2. reconcile: our trailer on a commit whose parent is the expected head -> CONFIRMED
  3. branch head != expected head      -> if the head commit itself is ours (read directly, the list page may
     not show it), or our commit is in the comparison from the expected head to the head (more than a page
     landed on top) -> CONFIRMED; otherwise someone else moved it -> REJECTED (never write on a moved branch)
  4. a write was sent before (its answer was lost or unclear) and the head is the expected head again: if the
     repository activity log shows a force-push away from a commit of ours (parent + op-key trailer + made by
     the App), our write landed and was removed -> NEEDS_HUMAN `commit_removed`, never a second commit object
     (V1-01). A log we cannot read -> NEEDS_HUMAN `reconcile_unavailable`.
  5. called with write=False (the approval could not be read again) -> UNKNOWN `not_read_again`: reconcile only,
     never write
     Then `may_write` is asked (the PR read once more, by the caller): a reason not to write -> `stopped`
  6. attempts exhausted                -> NEEDS_HUMAN (reason `attempts_exhausted`)
  7. write with expectedHeadOid; an unclear answer (including a GraphQL error without a known refusal type)
     or STALE_DATA -> UNKNOWN, returned to the caller. The caller
     (pr_workflow._publish) sleeps durably with backoff and calls again, which starts at 1: it never writes again
     without reading the branch first. Never re-read the head and resend blind: GitHub creates a duplicate commit
     for identical content on a new head (spike D.1).

A branch that no longer exists (deleting it closes the PR) is never written to: our commit, if a write was sent and
the activity log shows it, is CONFIRMED (step 1 or a commit read directly, never a guess); else `stopped`.

Reasons are fixed codes (they become part of a run's reason code); GitHub's own message goes to the ledger only.

Every ledger change commits on its own before the next GitHub call (the connection runs in autocommit here), so a
kill at any point leaves the true attempt count and status behind.
"""

import contextlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from ddra.core.failpoints import failpoint
from ddra.github.client import GitHubClient
from ddra.github.commits import (
    CommitRequest,
    branch_gone,
    branch_head,
    commit_is_ours,
    create_commit,
    find_commit_by_op_key,
    find_commit_since,
    find_removed_commit,
)
from ddra.github.errors import RateLimitedError, RequestRejectedError, UnclearResponseError
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage.db import Conn

# Writes, spaced by the caller's backoff (pr_workflow.PUBLISH_BACKOFF_S: 30 s, 60 s, 120 s, 300 s between them);
# 900 s after the fifth, a last call only reconciles, then ends `attempts_exhausted`. About 23.5 minutes in all.
MAX_ATTEMPTS = 5


@dataclass(frozen=True)
class PublishResult:
    status: Status
    sha: str | None
    reason: str = ""
    stopped: bool = False  # UNKNOWN in the ledger, but nothing of ours is there and no later call may write


@contextlib.contextmanager
def _autocommit(conn: Conn) -> Iterator[None]:
    """Without autocommit, the first read opens an implicit transaction and every later `with conn.transaction()`
    becomes a savepoint inside it: nothing would be durable until the caller commits."""
    if conn.autocommit:
        yield
        return
    conn.commit()  # end whatever the caller left open (raises inside a caller's own transaction block, by design)
    conn.autocommit = True
    try:
        yield
    finally:
        with contextlib.suppress(Exception):  # a broken connection cannot be switched back; it is discarded anyway
            conn.autocommit = False


# write=False and the branch read in full: on the expected head, no commit of ours on it or removed from it.
NOT_READ_AGAIN = "not_read_again"
BRANCH_GONE = "branch_gone"

MayWrite = Callable[[], str | None]  # asked right before a write: None, or why nothing may be written any more


def publish(
    conn: Conn,
    gh: GitHubClient,
    run_id: str,
    req: CommitRequest,
    *,
    write: bool = True,
    may_write: MayWrite | None = None,
) -> PublishResult:
    """`write=False` reconciles only: it recognises a commit that already landed and never sends a write.
    `may_write` can only stop a write, after the reconcile found nothing of ours."""
    with _autocommit(conn):
        return _publish(conn, gh, run_id, req, write, may_write)


def _publish(
    conn: Conn, gh: GitHubClient, run_id: str, req: CommitRequest, write: bool, may_write: MayWrite | None
) -> PublishResult:
    entry = ledger.record_intent(
        conn, op_key=req.op_key, run_id=run_id, repo=req.repo, branch=req.branch, parent_sha=req.expected_head
    )
    failpoint("publish.after_intent")
    if entry.status in (Status.CONFIRMED, Status.REJECTED, Status.NEEDS_HUMAN):
        return PublishResult(entry.status, entry.result_sha, "already_decided")
    try:
        found = find_commit_by_op_key(gh, req.repo, req.branch, req.expected_head, req.op_key, req.author)
        if found is not None:
            ledger.set_status(conn, req.op_key, Status.CONFIRMED, result_sha=found)
            return PublishResult(Status.CONFIRMED, found, "reconciled")
        head = branch_head(gh, req.repo, req.branch)
    except RequestRejectedError:
        if not branch_gone(gh, req.repo, req.branch):
            raise
        return _after_deletion(conn, gh, req, entry.attempts)
    if head != req.expected_head and commit_is_ours(gh, req.repo, head, req.expected_head, req.op_key, req.author):
        ledger.set_status(conn, req.op_key, Status.CONFIRMED, result_sha=head)
        return PublishResult(Status.CONFIRMED, head, "reconciled")
    if head != req.expected_head:
        # More than a page of commits may have landed on top of ours: look through the whole span before refusing.
        found = find_commit_since(gh, req.repo, req.expected_head, head, req.op_key, req.author)
        if found is not None:
            ledger.set_status(conn, req.op_key, Status.CONFIRMED, result_sha=found)
            return PublishResult(Status.CONFIRMED, found, "reconciled")
        ledger.set_status(conn, req.op_key, Status.REJECTED, error=f"branch moved to {head}")
        return PublishResult(Status.REJECTED, None, "branch_moved")
    if entry.attempts > 0:  # a write went out before: it may have landed and been force-pushed away
        removed = _removed(conn, gh, req)
        if isinstance(removed, PublishResult):
            return removed
        if removed is not None:
            ledger.set_status(conn, req.op_key, Status.NEEDS_HUMAN, error=f"our commit {removed} was force-pushed away")
            return PublishResult(Status.NEEDS_HUMAN, None, "commit_removed")
    if not write:
        return PublishResult(Status.UNKNOWN, None, NOT_READ_AGAIN)  # the ledger keeps its status: nothing was sent
    if may_write is not None and (why := may_write()) is not None:  # before the attempt is counted: nothing was sent
        return PublishResult(Status.UNKNOWN, None, why, stopped=True)
    if ledger.count_attempt(conn, req.op_key) > MAX_ATTEMPTS:
        ledger.set_status(conn, req.op_key, Status.NEEDS_HUMAN, error="attempts exhausted")
        return PublishResult(Status.NEEDS_HUMAN, None, "attempts_exhausted")
    failpoint("publish.before_write")
    try:
        outcome = create_commit(gh, req)
    except RateLimitedError:
        ledger.refund_attempt(conn, req.op_key)  # refused before anything happened: not an attempt
        raise
    except UnclearResponseError as exc:
        ledger.set_status(conn, req.op_key, Status.UNKNOWN, error=str(exc))
        return PublishResult(Status.UNKNOWN, None, "write_unclear")  # the caller backs off, then reconciles
    failpoint("publish.after_write_before_ledger")
    match outcome.kind:
        case "created":
            ledger.set_status(conn, req.op_key, Status.CONFIRMED, result_sha=outcome.oid)
            return PublishResult(Status.CONFIRMED, outcome.oid, "created")
        case "unclear":
            # A GraphQL error without a known refusal type: like a timeout, the write may have landed.
            ledger.set_status(conn, req.op_key, Status.UNKNOWN, error=outcome.message)
            return PublishResult(Status.UNKNOWN, None, "write_unclear")
        case "stale":
            # Maybe our own earlier write landed and the ref read lags: back off, then reconcile decides.
            ledger.set_status(conn, req.op_key, Status.UNKNOWN, error=outcome.message)
            return PublishResult(Status.UNKNOWN, None, "stale_head")
        case _:
            ledger.set_status(conn, req.op_key, Status.NEEDS_HUMAN, error=outcome.message)
            return PublishResult(Status.NEEDS_HUMAN, None, "write_refused")


def _removed(
    conn: Conn, gh: GitHubClient, req: CommitRequest, *, branch_deleted: bool = False
) -> str | PublishResult | None:
    """Our commit if the activity log shows it landed and the branch no longer has it, None if it shows none, or the
    hand-over when the log cannot be read: a commit of ours may then exist unseen."""
    try:
        return find_removed_commit(
            gh, req.repo, req.branch, req.expected_head, req.op_key, req.author, branch_deleted=branch_deleted
        )
    except RequestRejectedError as exc:
        ledger.set_status(conn, req.op_key, Status.NEEDS_HUMAN, error=f"activity log not readable: {exc}")
        return PublishResult(Status.NEEDS_HUMAN, None, "reconcile_unavailable")


def _after_deletion(conn: Conn, gh: GitHubClient, req: CommitRequest, attempts: int) -> PublishResult:
    """The branch was deleted, so nothing is written. Did an earlier write of ours land before that?"""
    landed = (
        _removed(conn, gh, req, branch_deleted=True) if attempts > 0 else None
    )  # no attempt: no write was ever sent
    if isinstance(landed, PublishResult):
        return landed
    if landed is not None:
        ledger.set_status(conn, req.op_key, Status.CONFIRMED, result_sha=landed)
        return PublishResult(Status.CONFIRMED, landed, "reconciled")
    return PublishResult(Status.UNKNOWN, None, BRANCH_GONE, stopped=True)
