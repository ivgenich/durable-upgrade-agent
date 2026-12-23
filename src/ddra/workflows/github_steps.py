"""GitHub writes and waits: the proposal, the human decision, the publish (at most one write per op key,
reconciled against GitHub's state), CI and review."""

import base64
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg
from dbos import DBOS

from ddra.approval import decision, proposal
from ddra.core import failpoints
from ddra.core.diff import unified_diff
from ddra.github import observe
from ddra.github.client import GitHubClient
from ddra.github.commits import CommitRequest
from ddra.github.errors import RateLimitedError, RequestRejectedError, UnclearResponseError
from ddra.github.event_router import author_refusal
from ddra.github.retry import TRANSIENT, transient_retry
from ddra.publish.publisher import BRANCH_GONE, PublishResult, publish
from ddra.storage import runs
from ddra.storage.db import connect
from ddra.workflows import push_check, runtime
from ddra.workflows.checkout_steps import read_or_empty
from ddra.workflows.db_retry import with_db
from ddra.workflows.step_trace import annotate, traced


@DBOS.step()
@traced
@transient_retry
def post_proposal_step(
    repo: str,
    pr: int,
    run_id: str,
    patch_sha256: str,
    head_dir: str,
    patch_b64: dict[str, str],
    summary: str,
    notice: str = "",
    warnings: list[dict[str, Any]] | None = None,
    card: list[dict[str, str]] | None = None,
) -> int:
    """The diff is against the PR head tree (what the patch applies to), not the base branch. `notice`: one plain
    sentence of ours, e.g. that a script runner got no per-test check. `warnings`: findings shown at the top of the
    comment instead of stopping the run (verification.warnings; approve_first only). `card`: the evidence card
    (approval.evidence_card), built by the workflow from recorded step outputs.

    Not wrapped in db_retry.with_db: the lock connection is held across the GitHub find-and-post, and running that
    again would rely on GitHub's comment list being current, or post the proposal twice. A connection lost here
    still fails the step, and the run ends FAILED `database_unavailable` (pr_workflow.pr_run), with no hand-over."""
    rt = runtime.current()
    with connect(rt.database_url) as conn:  # the run row's instance id: the marker names it (approval/proposal.py)
        instance = runs.instance_id(conn, run_id)
    before = {p: read_or_empty(Path(head_dir) / p) for p in patch_b64 if (Path(head_dir) / p).is_file()}
    diff = unified_diff(before, {p: base64.b64decode(d) for p, d in patch_b64.items()})  # capped by unified_diff
    body = proposal.render(
        run_id, patch_sha256, diff, summary=summary, notice=notice, warnings=warnings, instance=instance, card=card
    )
    with connect(rt.database_url) as lock_conn:  # advisory lock: one find + post per run across processes
        args = (rt.github(repo), repo, pr, run_id, patch_sha256, body)
        comment_id = proposal.post_once(*args, author=rt.bot_login, instance=instance, lock_conn=lock_conn)
    failpoints.failpoint("pr.after_proposal_post")  # posted, but the step's output is not recorded yet
    annotate(comment_id=comment_id)
    return comment_id


@DBOS.step()
@traced
@transient_retry
def decision_step(
    repo: str,
    pr: int,
    comment_id: int,
    patch_sha256: str,
    head: str,
    last_wins: bool = False,
    deadline_s: float | None = None,
    reread_of: str | None = None,
) -> dict[str, Any]:
    """`last_wins`: the re-check right before the push. `deadline_s`: an approval GitHub dated later than the proposal
    plus this does not count (approval.decision). The verdict is this step's recorded output, so replay keeps it.
    `reread_of`: the run, on a read before a retry of an unclear push. An approval it finds is kept in the audit trail:
    it may be another person's than the one the PUBLISHING transition names (attest/facts.py)."""
    rt = runtime.current()
    d = decision.find_decision(
        rt.github(repo),
        repo,
        pr,
        proposal_comment_id=comment_id,
        patch_sha256=patch_sha256,
        expected_head=head,
        last_wins=last_wins,
        deadline_s=deadline_s,
        approvers=rt.approvers_for(repo),
        bots=rt.update_bots_for(repo),
    )
    annotate(kind=d.kind)
    if reread_of is not None and d.kind == "approved":
        _keep_reread(reread_of, d)
    return {"kind": d.kind, "by": d.by, "by_id": d.by_id, "reason": d.reason}


def _keep_reread(run_id: str, d: decision.Decision) -> None:
    """Not kept is the same as not read: the retry then only looks for our commit and does not write."""
    data = {"approved_by": d.by, "approved_by_id": d.by_id, "approval": d.reason}
    try:
        with_db(runtime.current().database_url, lambda conn: runs.audit(conn, run_id, runs.APPROVAL_REREAD, data))
    except psycopg.Error as exc:
        raise UnclearResponseError(f"the approval was read and not recorded: {type(exc).__name__}") from exc


@DBOS.step()
@traced
def publish_step(
    run_id: str, repo: str, branch: str, head: str, patch_b64: dict[str, str], headline: str, write: bool = True
) -> dict[str, Any]:
    """`write=False` reconciles only and never writes (the approval could not be read again before this retry).

    Never raises for GitHub or database trouble: the outcome is then UNKNOWN (the write may have landed), and the
    workflow sleeps durably and calls this again. Safe, because every call reconciles against the ledger and the
    branch first. No in-step retry: the backoff is the workflow's, so it survives a restart. A rate limit adds
    `retry_after_s`, which the workflow waits at least.

    STALE: the branch was deleted, or the PR is closed or no longer an update bot's (push_check.py, read before every
    write), and no commit of ours is there. Nothing was written, and the workflow stops retrying."""
    rt = runtime.current()
    req = CommitRequest(
        repo=repo,
        branch=branch,
        expected_head=head,
        headline=headline,
        op_key=f"{run_id}:commit:1",
        additions={p: base64.b64decode(d) for p, d in patch_b64.items()},
        author=rt.bot_login,
    )
    try:
        result = _publish(run_id, req, write)
    except RateLimitedError as exc:
        annotate(status="UNKNOWN")
        return {"status": "UNKNOWN", "sha": None, "reason": "rate_limited", "retry_after_s": exc.retry_after_s}
    except (*TRANSIENT, psycopg.OperationalError) as exc:
        annotate(status="UNKNOWN")
        return {"status": "UNKNOWN", "sha": None, "reason": f"{type(exc).__name__}: {exc}"[:300]}
    if result.stopped:
        # GitHub closes a PR when its branch is deleted, so that is the reason the run ends with (_stale).
        deleted = f"{decision.STALE_NOT_OPEN}closed: its branch was deleted"
        annotate(status="STALE")
        return {"status": "STALE", "sha": None, "reason": deleted if result.reason == BRANCH_GONE else result.reason}
    annotate(status=result.status.value)
    return {"status": result.status.value, "sha": result.sha, "reason": result.reason}


def _publish(run_id: str, req: CommitRequest, write: bool) -> PublishResult:
    rt = runtime.current()
    gh = rt.github(req.repo)
    with connect(rt.database_url) as conn:
        run = runs.get(conn, run_id)
        if run is None:
            raise KeyError(run_id)
        number = run.pr_number
        bots = rt.update_bots_for(req.repo)
        return publish(
            conn, gh, run_id, req, write=write, may_write=lambda: push_check.why_not(gh, req.repo, number, bots)
        )


@DBOS.step()
@traced
@transient_retry
def ci_step(repo: str, sha: str) -> dict[str, Any]:
    rt = runtime.current()
    ci = dict(observe.ci_status(rt.github(repo), repo, sha, rt.app_id))
    annotate(state=ci.get("state"))
    return ci


@DBOS.step()
@traced
@transient_retry
def review_step(repo: str, pr: int, sha: str, proposal_comment_id: int | None = None) -> str:
    """Reviews of our commit `sha` count only if GitHub dated them after this run's proposal comment (both times
    from GitHub's clock). A review left for an earlier run can name the same commit id as ours (live 2026-12-16,
    ddra-scratch#2: a 13 Dec review named the commit id of the 16 Dec push). The commit's own date is no bound:
    GitHub can give a recreated identical commit the old id, and the date is part of what the id covers.

    With no proposal (a run that recorded `auto` before it was turned off) no review counts: the run ends
    `review_timeout` for a human, never approved on a review that may be older than the run."""
    gh = runtime.current().github(repo)
    start = _comment_time(gh, repo, proposal_comment_id) if proposal_comment_id is not None else None
    # No proposal, a deleted one, or an unreadable date: no review can be shown to be newer.
    approvers = runtime.current().approvers_for(repo)
    state = (
        "none"
        if start is None
        else observe.review_state(gh, repo, pr, sha, since=start.isoformat(), approvers=approvers)
    )
    annotate(state=state)
    return state


def _comment_time(gh: GitHubClient, repo: str, comment_id: int) -> datetime | None:
    try:
        return observe.parse_time(gh.get(f"/repos/{repo}/issues/comments/{comment_id}").get("created_at"))
    except RequestRejectedError:
        return None  # the proposal comment was deleted


@DBOS.step()
@traced
@transient_retry
def pr_head_step(repo: str, pr: int) -> dict[str, Any]:
    """The PR as GitHub shows it now. `author_ok`: its author is an update bot of this repo (event_router's rule). An
    output recorded before v0.5.0 has no such key: the reader takes it as True, so its replay is unchanged."""
    rt = runtime.current()
    pull = rt.github(repo).get(f"/repos/{repo}/pulls/{pr}")
    auto_merge = pull.get("auto_merge") is not None  # GitHub auto-merge armed on the PR (REST: null when off)
    # GitHub runs no pull_request CI on a PR with merge conflicts. `mergeable` is null while GitHub still computes
    # it (lazily, after the head or base moved): then `conflict` is None, unknown, and the caller reads again.
    mergeable = pull.get("mergeable")
    conflict = (
        True if mergeable is False or pull.get("mergeable_state") == "dirty" else None if mergeable is None else False
    )
    return {
        "head": pull["head"]["sha"],
        "state": pull.get("state", "open"),
        "merged": bool(pull.get("merged")),
        "auto_merge": auto_merge,
        "conflict": conflict,
        "author_ok": author_refusal(pull, rt.update_bots_for(repo)) is None,
    }
