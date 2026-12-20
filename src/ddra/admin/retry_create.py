"""Make the retried run: a new waiting run for the PR's current head, and an audit event on both runs.

The new run is made as the inbox makes one (storage/inbox_processor.py): a row that waits for the active-run limit,
with no workflow. ddra-serve's drainer admits waiting runs whoever made them (storage/admission.py), under its own
limit and allowlist, and runs the workflow under its own settings: approvers, push policy and caps. Nothing here
starts a workflow. With the service stopped, the run waits until it starts.

One transaction, under an advisory lock, checks again that the old run is still the PR's newest and not retried, so
two `runs retry` at once make one run. The one-active-run-per-PR index refuses a second active run as well.
"""

import json
from dataclasses import dataclass

from ddra.admin.retry_select import RETRIED_AS, RETRY_OF, Candidate
from ddra.storage import runs
from ddra.storage.db import Conn

LOCK = "ddra:runs-retry"


@dataclass(frozen=True)
class Made:
    run_id: str | None  # the new run, or None
    why_not: str | None = None  # why no run was made, when run_id is None


def make(conn: Conn, old: Candidate, *, head_sha: str, base_sha: str) -> Made:
    """Create the new run and commit. Re-checks, under the lock, what the selection read without it."""
    made = _make(conn, old, head_sha=head_sha, base_sha=base_sha)
    conn.commit()  # also ends a transaction the caller had open, so the lock never outlives this call
    return made


def _make(conn: Conn, old: Candidate, *, head_sha: str, base_sha: str) -> Made:
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (LOCK,))
        why = _changed(conn, old)
        if why is not None:
            return Made(None, why)
        new = runs.create(
            conn, repo=old.repo, pr_number=old.pr_number, head_sha=head_sha, base_sha=base_sha, waiting=True
        )
        if new is None:
            return Made(None, "the PR has an active run")
        _audit(conn, old.run_id, RETRIED_AS, {"run_id": new.run_id, "by": "ddra-admin runs retry"})
        _audit(conn, new.run_id, RETRY_OF, {"run_id": old.run_id, "reason": old.reason})
    return Made(new.run_id)


def _changed(conn: Conn, old: Candidate) -> str | None:
    row = conn.execute(
        "SELECT run_id FROM repair_runs WHERE lower(repo) = lower(%s) AND pr_number = %s"
        " ORDER BY created_at DESC, run_id DESC LIMIT 1",
        (old.repo, old.pr_number),
    ).fetchone()
    if row is not None and str(row[0]) != old.run_id:
        return f"the PR has a newer run, {row[0]}"
    row = conn.execute(
        "SELECT data->>'run_id' FROM audit_events WHERE run_id = %s AND kind = %s LIMIT 1", (old.run_id, RETRIED_AS)
    ).fetchone()
    if row is not None:
        return f"already retried as {row[0]}"
    return None


def _audit(conn: Conn, run_id: str, kind: str, data: dict[str, object]) -> None:
    conn.execute("INSERT INTO audit_events (run_id, kind, data) VALUES (%s, %s, %s)", (run_id, kind, json.dumps(data)))
