"""Turn stored deliveries into runs or wake-ups. Safe to run in several workers and after a crash:

rows are claimed with FOR UPDATE SKIP LOCKED, and a row is marked processed in the same transaction that
created the run. Starting the workflow uses the run id as the workflow id, so a repeat start is a no-op.

CI events (check_run, check_suite, workflow_run) wake only the run whose PR they are about: the PRs the payload
lists, else the active runs whose head is that sha (the PR's first head, or a commit we pushed). One push fires
many CI events; waking every active run in the repo for each would multiply the polling for nothing.

Late or repeated pull_request deliveries never redo a head. opened/synchronize start a run only for a head that has
never had one, and not when the PR's newest run (for another head) was created after the delivery's event time:
GitHub can deliver a push for H1 after H2's run started (or ended, maybe rejected by a human). Only `reopened` may
give an already-seen head a new generation of run.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ddra.github.event_router import Action, route
from ddra.publish import ledger
from ddra.publish.ledger import Conn
from ddra.storage import runs

StartRun = Callable[[str], None]  # run_id -> start (or attach to) its workflow
WakeRun = Callable[[str], None]  # run_id -> send it a wake message


@dataclass(frozen=True)
class Processed:
    delivery_id: str
    action: str
    run_id: str | None


def _active_runs(conn: Conn, repo: str, pr_number: int | None) -> list[str]:
    if pr_number is None:
        rows = conn.execute("SELECT run_id FROM repair_runs WHERE repo = %s AND NOT terminal", (repo,)).fetchall()
    else:
        rows = conn.execute(
            "SELECT run_id FROM repair_runs WHERE repo = %s AND pr_number = %s AND NOT terminal", (repo, pr_number)
        ).fetchall()
    return [str(r[0]) for r in rows]


CI_EVENTS = frozenset({"check_run", "check_suite", "workflow_run"})


def _active_runs_for_sha(conn: Conn, repo: str, sha: str) -> list[str]:
    rows = conn.execute(
        "SELECT r.run_id FROM repair_runs r WHERE r.repo = %s AND NOT r.terminal AND (r.initial_head_sha = %s"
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
    reopened = payload.get("action") == "reopened"
    if not reopened:
        if runs.has_run_for_head(conn, repo, pr_number, head):  # a repeat or late copy: never a second run
            active = _active_runs(conn, repo, pr_number)
            return ("wake_run", active) if active else ("ignore", [])
        event_at = pull.get("updated_at")
        if event_at and runs.newer_run_for_other_head(conn, repo, pr_number, head, str(event_at)):
            return "ignore", []  # the PR had already moved on when this delivery's push happened
    base = str(pull.get("base", {}).get("sha", ""))
    created = runs.create(conn, repo=repo, pr_number=pr_number, head_sha=head, base_sha=base, generation=None)
    if created is not None:
        return "start_run", [created.run_id]
    # The PR moved while a run is active: wake it so it re-reads GitHub and sees it is superseded.
    return "wake_run", _active_runs(conn, repo, pr_number)


def process_one(conn: Conn, start: StartRun, wake: WakeRun) -> Processed | None:
    with conn.transaction():
        row = conn.execute(
            "SELECT delivery_id, event, payload FROM webhook_inbox WHERE processed_at IS NULL"
            " ORDER BY received_at LIMIT 1 FOR UPDATE SKIP LOCKED"
        ).fetchone()
        if row is None:
            return None
        delivery_id, event = str(row[0]), str(row[1])
        payload: dict[str, Any] = row[2] if isinstance(row[2], dict) else json.loads(str(row[2]))
        head = (payload.get("pull_request") or {}).get("head", {}).get("sha")
        decision = route(event, payload, is_our_commit=bool(head) and ledger.is_our_commit(conn, str(head)))
        run_ids: list[str] = []
        action = decision.action
        if decision.action == "start_run" and decision.pr_number is not None and decision.head_sha:
            action, run_ids = _start(conn, decision.repo, decision.pr_number, decision.head_sha, payload)
        elif decision.action == "wake_run" and event in CI_EVENTS:
            run_ids = _ci_targets(conn, event, decision.repo, payload)
        elif decision.action == "wake_run":
            run_ids = _active_runs(conn, decision.repo, decision.pr_number)
        conn.execute(
            "UPDATE webhook_inbox SET processed_at = now(), run_id = %s WHERE delivery_id = %s",
            (run_ids[0] if run_ids else None, delivery_id),
        )
    # After commit: starting and waking are idempotent, so a crash here is repaired by the next sweep.
    for run_id in run_ids:
        if action == "start_run":
            start(run_id)
        else:
            wake(run_id)
    return Processed(delivery_id, action, run_ids[0] if run_ids else None)


def drain(conn: Conn, start: StartRun, wake: WakeRun, limit: int = 100) -> list[Processed]:
    done: list[Processed] = []
    while len(done) < limit and (item := process_one(conn, start, wake)) is not None:
        done.append(item)
    return done
