"""Records shaped like the matrix's (snapshot.py, live_actions.py), for the pass-rule tests.

`recorded()` takes the last snapshot of the live check of 16 Dec (results/live/live-checks-bc-*.json: a real
Dependabot PR, the App's one commit, its proposal, the owner's approval) and its request log, and turns them into
a matrix record. The rest are built by hand around the same shapes.
"""

import json
from pathlib import Path
from typing import Any

from ddra.approval import outcome

ROOT = Path(__file__).resolve().parents[3]
LIVE = ROOT / "results" / "live" / "live-checks-bc-20261216T192747Z"
BOT = "ddra-scratch-6ac64e[bot]"
HEAD = "69b13ed3999f3b1aed04c5e095bc6b9c980470de"
RUN = f"ddra:v1:ivgenich/ddra-scratch-python:2:{HEAD}"


def recorded() -> dict[str, Any]:
    data = json.loads(LIVE.with_suffix(".json").read_text())
    requests = [json.loads(line) for line in LIVE.with_suffix(".requests.jsonl").read_text().splitlines() if line]
    for r in requests:  # the live check named its phases 1..3; the matrix names them <scenario>:<phase>
        r["phase"] = f"10:{r['phase']}"
    snap = dict(data["snapshots"][-1])
    snap["audit"] = []
    snap["spend"] = {"usage_usd": 0.0, "held_usd": 0.0}
    return {"pr_number": 2, "snapshots": [snap], "requests": requests, "model_calls": [], "events": {}}


def proposal(run_id: str = RUN, cid: int = 100) -> dict[str, Any]:
    return {
        "id": cid,
        "user": BOT,
        "created_at": "2026-12-17T10:00:00Z",
        "first_line": f"<!-- ddra:proposal run={run_id} sha=ab instance=x -->",
    }


def outcome_edited(run_id: str = RUN, cid: int = 100) -> dict[str, Any]:
    """A proposal after the run's outcome edit: approval/outcome.py's marker is its opening line now."""
    return {**proposal(run_id, cid), "first_line": outcome.marker(run_id)}


OLD_RUN = f"ddra:v1:ivgenich/ddra-scratch-python:2:{'0' * 40}"  # a run of an earlier scenario on the same PR


def snap(
    *,
    state: str = "AWAITING_APPROVAL",
    reason: str | None = None,
    app_commits: int = 0,
    ledger: list[dict[str, Any]] | None = None,
    audit: list[dict[str, Any]] | None = None,
    comments: list[dict[str, Any]] | None = None,
    runs: list[dict[str, Any]] | None = None,
    inbox: list[dict[str, Any]] | None = None,
    pr_state: str = "open",
    checks: list[dict[str, Any]] | None = None,
    head: str = HEAD,
    usd: float = 0.0,
) -> dict[str, Any]:
    commits = [{"sha": HEAD, "author": "dependabot[bot]", "headline": "Bump"}]
    commits += [{"sha": f"c{i}", "author": BOT, "headline": "Fix"} for i in range(app_commits)]
    return {
        "label": "final",
        "pr": {"state": pr_state, "head_sha": head, "mergeable_state": "clean"},
        "commits": commits,
        "comments": [proposal()] if comments is None else comments,
        "checks_on_head": checks or [],
        "db": {
            "runs": runs or [{"run_id": RUN, "state": state, "reason": reason, "terminal": False}],
            "ledger": ledger or [],
            "inbox": inbox or [],
            "audit": [],
        },
        "audit": audit or [],
        "spend": {"usage_usd": usd, "held_usd": 0.0},
    }


def move(to: str, run_id: str = RUN, **data: Any) -> dict[str, Any]:
    return {"run_id": run_id, "kind": "transition", "at": "2026-12-17 10:00:00+00:00", "data": {"to": to, **data}}


def record(s: dict[str, Any], *, requests: list[dict[str, Any]] | None = None, **events: Any) -> dict[str, Any]:
    return {
        "pr_number": 2,
        "snapshots": [s],
        "requests": requests or [],
        "model_calls": [{"phase": "x:1", "provider": "MockProvider"}],
        "events": events,
    }


def req(method: str, path: str, ts: float, phase: str = "x:1", mutation: str | None = None) -> dict[str, Any]:
    return {"ts": ts, "phase": phase, "method": method, "path": path, "query": "", "status": 200, "mutation": mutation}


COMMIT = req("POST", "/graphql", 50.0, mutation="createCommitOnBranch")
CONFIRMED = [{"kind": "COMMIT", "status": "CONFIRMED", "attempts": 1, "result_sha": "c0"}]
