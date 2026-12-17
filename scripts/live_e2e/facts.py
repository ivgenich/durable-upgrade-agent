"""Facts read from one scenario's record: snapshots (GitHub + database), the request log and the model log. Pure.

A record is a dict:
  snapshots   labelled captures (snapshot.py): pr, commits, comments, checks_on_head, db, audit, spend
  requests    request-log lines of this scenario (scripts/live_bc/reqlog.py shape)
  model_calls model-log lines of this scenario (provider class per call)
  events      what the driver did, with times: {"name": {"comment_id": .., "ts": epoch seconds, ...}}
"""

from typing import Any

Record = dict[str, Any]
PROPOSAL = "<!-- ddra:proposal "
COMMIT_MUTATION = "createCommitOnBranch"


def last(record: Record) -> dict[str, Any]:
    snaps = record.get("snapshots") or []
    return dict(snaps[-1]) if snaps else {}


def app_commits(snap: dict[str, Any], bot: str) -> int:
    return sum(1 for c in snap.get("commits", []) if c.get("author") == bot)


def proposals(snap: dict[str, Any], bot: str) -> list[dict[str, Any]]:
    return [
        c
        for c in snap.get("comments", [])
        if c.get("user") == bot and str(c.get("first_line", "")).startswith(PROPOSAL)
    ]


def runs(snap: dict[str, Any]) -> list[dict[str, Any]]:
    return list((snap.get("db") or {}).get("runs", []))


def run_state(snap: dict[str, Any]) -> tuple[str | None, str | None]:
    """(state, reason) of the newest run row, or (None, None)."""
    found = runs(snap)
    return (found[-1].get("state"), found[-1].get("reason")) if found else (None, None)


def ledger(snap: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [r for r in (snap.get("db") or {}).get("ledger", []) if r.get("kind") == kind]


def commit_status(snap: dict[str, Any]) -> str | None:
    rows = ledger(snap, "COMMIT")
    return rows[-1].get("status") if rows else None


def transitions(snap: dict[str, Any], run_id: str | None = None) -> list[dict[str, Any]]:
    """The audit's transition data ({from, to, reason, ...}) in order, for one run or all."""
    return [
        dict(a.get("data") or {})
        for a in snap.get("audit", [])
        if a.get("kind") == "transition" and (run_id is None or a.get("run_id") == run_id)
    ]


def reached(snap: dict[str, Any], state: str, run_id: str | None = None) -> dict[str, Any] | None:
    """The transition data of the move into `state`, or None."""
    return next((t for t in transitions(snap, run_id) if t.get("to") == state), None)


def commit_mutations(requests: list[dict[str, Any]], phase_prefix: str = "") -> int:
    return sum(
        1 for r in requests if r.get("mutation") == COMMIT_MUTATION and str(r.get("phase", "")).startswith(phase_prefix)
    )


def comment_posts(requests: list[dict[str, Any]], pr: int) -> list[dict[str, Any]]:
    """POSTs of a new comment on the PR (proposal or hand-over); an outcome is an edit (PATCH), not a post."""
    return [
        r for r in requests if r.get("method") == "POST" and str(r.get("path", "")).endswith(f"/issues/{pr}/comments")
    ]


def comment_edits(requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in requests if r.get("method") == "PATCH" and "/issues/comments/" in str(r.get("path", ""))]


def reads_after(requests: list[dict[str, Any]], path_end: str, ts: float) -> list[dict[str, Any]]:
    """GETs whose path ends with `path_end`, logged after `ts` (epoch seconds, the driver's clock)."""
    return [
        r
        for r in requests
        if r.get("method") == "GET" and str(r.get("path", "")).endswith(path_end) and float(r.get("ts", 0)) > ts
    ]


def providers(record: Record) -> set[str]:
    return {str(c.get("provider")) for c in record.get("model_calls") or []}


def spend(record: Record) -> float:
    """Paid usage plus calls held in flight: read from the database just before it was dropped, else from the
    last snapshot."""
    s = record.get("spend_final") or last(record).get("spend") or {}
    return round(float(s.get("usage_usd", 0)) + float(s.get("held_usd", 0)), 6)


def event(record: Record, name: str) -> dict[str, Any]:
    return dict((record.get("events") or {}).get(name) or {})


def pr_number(record: Record) -> int:
    return int(record.get("pr_number") or 0)
