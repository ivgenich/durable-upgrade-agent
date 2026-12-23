"""repair_runs: create once per (repo, PR, initial head); every state change is checked and audited atomically.

GitHub names are not case-sensitive, so every lookup by repo compares lower(repo), as the one-active-run index does
(migration 0004): a repo renamed only in case (Acme/Widget to acme/widget) keeps one active run per PR. A run id
keeps the spelling it was made with, so a run in flight keeps its id, its workflow and its inbox rows."""

import json
from dataclasses import dataclass
from typing import Any

from ddra.core.states import TERMINAL, State, check_transition
from ddra.storage.db import Conn

SUCCESSOR_AUDIT = "successor"  # written once the superseded run's successor question is settled


def run_id_for(repo: str, pr_number: int, initial_head_sha: str, generation: int = 0) -> str:
    """Generation 0 keeps the v1 id; a later run for the same head (force-push back, reopen) gets `:g<n>`."""
    base = f"ddra:v1:{repo}:{pr_number}:{initial_head_sha}"
    return base if generation == 0 else f"{base}:g{generation}"


@dataclass(frozen=True)
class Run:
    run_id: str
    repo: str
    pr_number: int
    initial_head_sha: str
    base_sha: str
    state: State
    reason_code: str | None


def create(
    conn: Conn,
    *,
    repo: str,
    pr_number: int,
    head_sha: str,
    base_sha: str,
    generation: int | None = None,
    waiting: bool = False,
) -> Run | None:
    """Return the new run, or None when this PR already has an active run (one active run per PR).

    `generation` None picks the next free one for this head, so a head that already had an ended run (the branch
    was force-pushed back to it, or the PR was reopened) gets a fresh run instead of colliding with the old id.
    Only deliberate callers use that (a reopen, a confirmed successor): a late or repeated opened/synchronize
    delivery must not, or it would redo paid work a human already rejected (see inbox_processor).

    `waiting`: the run waits for the active-run limit (storage/admission.py) before its workflow starts.
    """
    with conn.transaction():
        if generation is None:
            found = conn.execute(
                "SELECT count(*) FROM repair_runs"
                " WHERE lower(repo) = lower(%s) AND pr_number = %s AND initial_head_sha = %s",
                (repo, pr_number, head_sha),
            ).fetchone()
            generation = int(str(found[0])) if found else 0
        run_id = run_id_for(repo, pr_number, head_sha, generation)
        row = conn.execute(
            "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state, waiting)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING run_id",
            (run_id, repo, pr_number, head_sha, base_sha, State.RECEIVED.value, waiting),
        ).fetchone()
        if row is not None:
            _audit(conn, run_id, "created", {"head_sha": head_sha, "base_sha": base_sha})
    return get(conn, run_id) if row is not None else None


def has_run_for_head(conn: Conn, repo: str, pr_number: int, head_sha: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM repair_runs WHERE lower(repo) = lower(%s) AND pr_number = %s AND initial_head_sha = %s LIMIT 1",
        (repo, pr_number, head_sha),
    ).fetchone()
    return row is not None


def newer_run_for_other_head(conn: Conn, repo: str, pr_number: int, head_sha: str, event_at: str) -> bool:
    """True when the PR's newest run is for another head and was created after `event_at` (an ISO-8601 time from
    the delivery): the delivery describes a head that was already replaced when that run started."""
    row = conn.execute(
        "SELECT initial_head_sha <> %s AND created_at > %s::timestamptz FROM repair_runs"
        " WHERE lower(repo) = lower(%s) AND pr_number = %s ORDER BY created_at DESC, run_id DESC LIMIT 1",
        (head_sha, event_at, repo, pr_number),
    ).fetchone()
    return bool(row and row[0])


def seconds_since_update(conn: Conn, run_id: str) -> float | None:
    row = conn.execute(
        "SELECT EXTRACT(EPOCH FROM now() - updated_at) FROM repair_runs WHERE run_id = %s", (run_id,)
    ).fetchone()
    return None if row is None else float(str(row[0]))


def instance_id(conn: Conn, run_id: str) -> str:
    """The run row's random instance id (storage/migrations/0001_baseline.sql): the same across a crash and
    resume, new for a new row."""
    row = conn.execute("SELECT instance_id FROM repair_runs WHERE run_id = %s", (run_id,)).fetchone()
    if row is None:
        raise KeyError(run_id)
    return str(row[0])


def active_for(conn: Conn, repo: str, pr_number: int) -> Run | None:
    """The PR's one non-terminal run, if any (the partial unique index allows at most one)."""
    row = conn.execute(
        "SELECT run_id FROM repair_runs WHERE lower(repo) = lower(%s) AND pr_number = %s AND state <> ALL(%s)",
        (repo, pr_number, [s.value for s in TERMINAL]),
    ).fetchone()
    return get(conn, str(row[0])) if row else None


def get(conn: Conn, run_id: str) -> Run | None:
    row = conn.execute(
        "SELECT run_id, repo, pr_number, initial_head_sha, base_sha, state, reason_code"
        " FROM repair_runs WHERE run_id = %s",
        (run_id,),
    ).fetchone()
    if row is None:
        return None
    r = [str(v) if v is not None else None for v in row]
    return Run(str(r[0]), str(r[1]), int(str(r[2])), str(r[3]), str(r[4]), State(str(r[5])), r[6])


def transition(
    conn: Conn, run_id: str, target: State, *, reason: str | None = None, data: dict[str, Any] | None = None
) -> Run:
    """Move a run to `target`. Idempotent: moving to the state it is already in is a no-op (step replay)."""
    with conn.transaction():
        row = conn.execute("SELECT state FROM repair_runs WHERE run_id = %s FOR UPDATE", (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        current = State(str(row[0]))
        if current != target:
            check_transition(current, target)
            conn.execute(
                "UPDATE repair_runs SET state = %s, terminal = %s, reason_code = COALESCE(%s, reason_code),"
                " updated_at = now() WHERE run_id = %s",
                (target.value, target in TERMINAL, reason, run_id),
            )
            _audit(
                conn,
                run_id,
                "transition",
                {"from": current.value, "to": target.value, "reason": reason, **(data or {})},
            )
    run = get(conn, run_id)
    assert run is not None
    return run


def states_entered(conn: Conn, run_id: str) -> frozenset[str]:
    """Every state the run's audit trail says it moved to, for readers outside its workflow (the drainer's notice)."""
    rows = conn.execute(
        "SELECT DISTINCT data->>'to' FROM audit_events WHERE run_id = %s AND kind = 'transition'", (run_id,)
    ).fetchall()
    return frozenset(str(r[0]) for r in rows if r[0] is not None)


def last_transition(conn: Conn, run_id: str) -> dict[str, Any]:
    """The data of the run's latest transition (its ending, once it ended): {} if it has none."""
    row = conn.execute(
        "SELECT data FROM audit_events WHERE run_id = %s AND kind = 'transition' ORDER BY id DESC LIMIT 1", (run_id,)
    ).fetchone()
    return dict(row[0]) if row and isinstance(row[0], dict) else {}


APPROVAL_REREAD = "approval_reread"  # an approval found again before a retry of an unclear push


def audit(conn: Conn, run_id: str, kind: str, data: dict[str, Any]) -> None:
    _audit(conn, run_id, kind, data)


def _audit(conn: Conn, run_id: str, kind: str, data: dict[str, Any]) -> None:
    conn.execute("INSERT INTO audit_events (run_id, kind, data) VALUES (%s, %s, %s)", (run_id, kind, json.dumps(data)))


def record_successor(conn: Conn, run_id: str, successor: str | None) -> None:
    """Mark a superseded run's successor as settled (created, or not needed), so the reaper stops retrying it."""
    _audit(conn, run_id, SUCCESSOR_AUDIT, {"successor": successor})


def unsettled_superseded(conn: Conn, *, min_age_s: float, max_age_s: float) -> list[Run]:
    """PRs whose newest run ended SUPERSEDED but whose successor was never settled (the successor step failed or the
    process died after the terminal transition). Only rows between min_age_s (the workflow may still be on it) and
    max_age_s old, so a PR that keeps looking unsettled is not polled forever."""
    rows = conn.execute(
        "SELECT run_id FROM ("
        " SELECT DISTINCT ON (lower(repo), pr_number) run_id, state, updated_at FROM repair_runs"
        " ORDER BY lower(repo), pr_number, created_at DESC, run_id DESC) newest"
        " WHERE state = %s"
        " AND updated_at < now() - make_interval(secs => %s) AND updated_at > now() - make_interval(secs => %s)"
        " AND NOT EXISTS (SELECT 1 FROM audit_events a WHERE a.run_id = newest.run_id AND a.kind = %s)",
        (State.SUPERSEDED.value, min_age_s, max_age_s, SUCCESSOR_AUDIT),
    ).fetchall()
    return [run for (raw,) in rows if (run := get(conn, str(raw))) is not None]


def recorded_account(conn: Conn, run_id: str) -> int | None:
    """The account recorded for the run by an earlier round, or None."""
    row = conn.execute("SELECT account_id FROM repair_runs WHERE run_id = %s", (run_id,)).fetchone()
    return int(str(row[0])) if row and row[0] is not None else None


def record_account(conn: Conn, run_id: str, account_id: int) -> int | None:
    """Keep the account whose installation held the run's repo when its repair began; never move it once set.
    Returns the id the run has now (an earlier round's, if one was set)."""
    with conn.transaction():
        row = conn.execute(
            "UPDATE repair_runs SET account_id = coalesce(account_id, %s) WHERE run_id = %s RETURNING account_id",
            (account_id, run_id),
        ).fetchone()
    return int(str(row[0])) if row and row[0] is not None else None
