"""Bound the paid runs a `pull_request.reopened` delivery can start for a head that already had one.

The webhook signature covers the body, not the delivery id, so a captured signed `reopened` body re-sent with a
fresh `X-GitHub-Delivery` passes the signature check and the inbox dedup. Two rules stop that from buying a new
paid run each time, with no GitHub call:

- the delivery's `pull_request.updated_at` (signed, set by GitHub when the PR was reopened) must be later than the
  newest run for this head: a replayed body carries the old time, which the run it started already followed;
- at most MAX_RUNS_PER_HEAD runs per (PR, head), however often it is closed and reopened by hand. Runs an outage
  ended FAILED are not counted (storage/head_runs.py); the first rule still looks at every run.

A refusal is written to audit_events (run_id NULL), so an operator can see it.
"""

import json

from ddra.storage import head_runs
from ddra.storage.db import Conn

MAX_RUNS_PER_HEAD = 3
REFUSED_AUDIT = "reopen_refused"


def refusal(conn: Conn, repo: str, pr_number: int, head_sha: str, event_at: str | None) -> str | None:
    """Why this reopen must not start a run, or None. Called only for a head that already had a run."""
    row = conn.execute(
        "SELECT coalesce(max(created_at) >= %s::timestamptz, true) FROM repair_runs"
        " WHERE lower(repo) = lower(%s) AND pr_number = %s AND initial_head_sha = %s",
        (event_at, repo, pr_number, head_sha),
    ).fetchone()
    not_newer = bool(row[0]) if row else False
    count = head_runs.counted(conn, repo, pr_number, head_sha)
    if count >= MAX_RUNS_PER_HEAD:
        return f"this head already had {count} runs (limit {MAX_RUNS_PER_HEAD})"
    if event_at is None or not_newer:
        return "the reopen is not newer than this head's last run (a replayed or late delivery)"
    return None


def record(conn: Conn, repo: str, pr_number: int, head_sha: str, reason: str) -> None:
    data = {"repo": repo, "pr_number": pr_number, "head_sha": head_sha, "reason": reason}
    conn.execute(
        "INSERT INTO audit_events (run_id, kind, data) VALUES (NULL, %s, %s)", (REFUSED_AUDIT, json.dumps(data))
    )
