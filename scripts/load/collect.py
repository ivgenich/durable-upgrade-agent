"""After the burst: per-PR timestamps from Postgres (inbox, runs, DBOS workflows, state transitions), the ledger,
and the service log's warnings and errors. Raw records only; scripts/load/summary.py turns them into numbers."""

import re
from collections import Counter
from pathlib import Path
from typing import Any

import psycopg


def _epoch(value: Any) -> float | None:
    return None if value is None else float(value.timestamp())


def per_run(conn: psycopg.Connection[Any]) -> list[dict[str, Any]]:
    """One record per run row: its PR, state, and when it reached each step (epoch seconds)."""
    runs = conn.execute(
        "SELECT run_id, repo, pr_number, state, reason_code, created_at, updated_at FROM repair_runs"
    ).fetchall()
    wfs = {
        str(w): (str(s), int(c) / 1000.0, int(u) / 1000.0, int(r or 0))
        for w, s, c, u, r in conn.execute(
            "SELECT workflow_uuid, status, created_at, updated_at, recovery_attempts FROM dbos.workflow_status"
        ).fetchall()
    }
    moves: dict[str, dict[str, float]] = {}
    for run_id, to, at in conn.execute(
        "SELECT run_id, data->>'to', created_at FROM audit_events WHERE kind = 'transition' ORDER BY id"
    ).fetchall():
        if to is not None:
            moves.setdefault(str(run_id), {}).setdefault(str(to), float(at.timestamp()))
    out = []
    for run_id, repo, pr, state, reason, created, updated in runs:
        wf = wfs.get(str(run_id))
        out.append(
            {
                "run_id": str(run_id),
                "pr": f"{repo}#{pr}",
                "state": str(state),
                "reason": reason,
                "run_created": _epoch(created),
                "run_updated": _epoch(updated),
                "workflow_status": wf[0] if wf else None,
                "workflow_created": wf[1] if wf else None,
                "workflow_recovery_attempts": wf[3] if wf else None,
                "reached": moves.get(str(run_id), {}),
            }
        )
    conn.commit()
    return out


def inbox(conn: psycopg.Connection[Any]) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT delivery_id, event, action, repo, pr_number, received_at, processed_at, run_id, attempts,"
        " dead_at, last_error FROM webhook_inbox"
    ).fetchall()
    conn.commit()
    keys = ["delivery_id", "event", "action", "repo", "pr_number", "received_at", "processed_at", "run_id"]
    out = []
    for r in rows:
        rec = dict(zip([*keys, "attempts", "dead_at", "last_error"], r, strict=True))
        for k in ("received_at", "processed_at", "dead_at"):
            rec[k] = _epoch(rec[k])
        out.append(rec)
    return out


def workflows(conn: psycopg.Connection[Any]) -> dict[str, Any]:
    by = conn.execute("SELECT name, status, count(*) FROM dbos.workflow_status GROUP BY 1, 2 ORDER BY 1, 2").fetchall()
    steps = conn.execute("SELECT count(*) FROM dbos.operation_outputs").fetchone()
    conn.commit()
    return {
        "by_name_status": [{"name": str(n), "status": str(s), "count": int(c)} for n, s, c in by],
        "steps_recorded": int(steps[0]) if steps else None,
    }


def ledger(conn: psycopg.Connection[Any]) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT kind, status, count(*), max(attempts) FROM action_ledger GROUP BY 1, 2").fetchall()
    conn.commit()
    return [{"kind": str(k), "status": str(s), "count": int(c), "max_attempts": int(a)} for k, s, c, a in rows]


LEVEL = re.compile(r"^\S+ \S+ (DEBUG|INFO|WARNING|ERROR|CRITICAL) (\S+) (.*)$")
NUMBERS = re.compile(r"[0-9a-f]{12,}|\d+")


def log_lines(path: Path) -> dict[str, Any]:
    """Counts by level, and the distinct WARNING/ERROR messages (hex ids and numbers masked) with their counts."""
    levels: Counter[str] = Counter()
    problems: Counter[str] = Counter()
    tracebacks = 0
    for line in path.read_text(errors="replace").splitlines():
        if line.startswith("Traceback"):
            tracebacks += 1
        found = LEVEL.match(line)
        if found is None:
            continue
        level, name, message = found.groups()
        levels[level] += 1
        if level in ("WARNING", "ERROR", "CRITICAL"):
            problems[f"{level} {name}: {NUMBERS.sub('#', message)[:200]}"] += 1
    return {
        "levels": dict(levels),
        "tracebacks": tracebacks,
        "problems": [{"message": m, "count": n} for m, n in problems.most_common(40)],
    }
