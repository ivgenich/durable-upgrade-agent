"""Pure functions from the burst's raw records to its numbers. No I/O: tests/unit/test_load_summary.py covers them."""

import math
import statistics
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any

PROPOSAL_STATE = "AWAITING_APPROVAL"  # the end state of a scripted run with no human: the proposal is posted


def stats(values: Iterable[float | None]) -> dict[str, float | int | None]:
    """count, min, p50, p90, p95, max, mean (nearest-rank percentiles); None values are left out."""
    xs = sorted(v for v in values if v is not None)
    if not xs:
        return {"count": 0, "min": None, "p50": None, "p90": None, "p95": None, "max": None, "mean": None}

    def rank(p: float) -> float:
        return xs[max(0, math.ceil(p / 100 * len(xs)) - 1)]

    return {
        "count": len(xs),
        "min": round(xs[0], 3),
        "p50": round(rank(50), 3),
        "p90": round(rank(90), 3),
        "p95": round(rank(95), 3),
        "max": round(xs[-1], 3),
        "mean": round(statistics.fmean(xs), 3),
    }


def _gap(later: float | None, earlier: float | None) -> float | None:
    return None if later is None or earlier is None else later - earlier


def timings(
    sent: Sequence[dict[str, Any]], runs: Sequence[dict[str, Any]], inbox: Sequence[dict[str, Any]]
) -> dict[str, Any]:
    """Per-PR stage times, from the delivery's send (the harness clock) to each step the run recorded."""
    original_send = {s["pr"]: s["sent_at"] for s in sent if not s.get("repeat")}  # one per PR; repeats left out
    received: dict[str, float] = {}
    for row in inbox:
        key = f"{row['repo']}#{row['pr_number']}"
        if row.get("received_at") is not None:
            received[key] = min(received.get(key, row["received_at"]), row["received_at"])
    per_pr = []
    for run in runs:
        t0 = original_send.get(run["pr"])
        reached = run.get("reached", {})
        per_pr.append(
            {
                "pr": run["pr"],
                "stored_s": _gap(received.get(run["pr"]), t0),
                "run_created_s": _gap(run.get("run_created"), t0),
                "workflow_started_s": _gap(run.get("workflow_created"), t0),
                "repairing_s": _gap(reached.get("REPAIRING"), t0),
                "proposal_s": _gap(reached.get(PROPOSAL_STATE), t0),
                "workflow_to_proposal_s": _gap(reached.get(PROPOSAL_STATE), run.get("workflow_created")),
            }
        )
    names = ["stored_s", "run_created_s", "workflow_started_s", "repairing_s", "proposal_s", "workflow_to_proposal_s"]
    return {"stages": {n: stats(p[n] for p in per_pr) for n in names}, "per_pr": per_pr}


def proposals_by(
    per_pr: Sequence[dict[str, Any]], marks: Sequence[float] = (60, 120, 180, 240, 300, 480, 900)
) -> dict[str, int]:
    """How many PRs had their proposal within each mark (seconds from their own delivery)."""
    times = [p["proposal_s"] for p in per_pr if p.get("proposal_s") is not None]
    return {f"{m:g}s": sum(1 for t in times if t <= m) for m in marks}


def drain(sent: Sequence[dict[str, Any]], runs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """From the earliest send to the last proposal, and proposals per minute over that span."""
    starts = [s["sent_at"] for s in sent if not s.get("repeat")]
    ends = [r["reached"].get(PROPOSAL_STATE) for r in runs if r.get("reached", {}).get(PROPOSAL_STATE)]
    if not starts or not ends:
        return {"earliest_send": min(starts, default=None), "last_proposal": None, "total_s": None, "per_min": None}
    total = max(ends) - min(starts)
    return {
        "earliest_send": min(starts),
        "latest_send": max(starts),
        "last_proposal": max(ends),
        "total_s": round(total, 3),
        "proposals": len(ends),
        "per_min": round(len(ends) / total * 60, 2) if total > 0 else None,
    }


def _peak_window(times: Sequence[float], window_s: float) -> int:
    """The most events in any window of `window_s` seconds (two pointers over the sorted times)."""
    xs = sorted(times)
    best, lo = 0, 0
    for hi, t in enumerate(xs):
        while t - xs[lo] >= window_s:
            lo += 1
        best = max(best, hi - lo + 1)
    return best


def api_calls(
    requests: Sequence[dict[str, Any]], writes: Sequence[dict[str, Any]], span: tuple[float, float] | None
) -> dict[str, Any]:
    """GitHub requests the fake saw: by route, by outcome, peak per second and per minute, mean per minute over
    `span` (earliest send to last proposal), and the writes that took effect, by kind."""
    times = [r["at"] for r in requests if "at" in r]
    inside = [t for t in times if span is not None and span[0] <= t <= span[1]]
    minutes = (span[1] - span[0]) / 60 if span is not None and span[1] > span[0] else None
    outcomes = Counter(str(r["outcome"]) for r in requests)
    return {
        "total": len(requests),
        "by_route": dict(Counter(str(r["route"]) for r in requests).most_common()),
        "by_outcome": dict(outcomes.most_common()),
        "by_route_outcome": dict(Counter(f"{r['route']} {r['outcome']}" for r in requests).most_common()),
        # 5xx, rate limits and injected faults; a 404 is an answer (a file the repo does not have, say)
        "errors_or_limits": sum(n for o, n in outcomes.items() if o.startswith(("5", "fault")) or o in ("403", "429")),
        "peak_per_s": _peak_window(times, 1.0),
        "peak_per_min": _peak_window(times, 60.0),
        "in_drain_span": len(inside),
        "mean_per_min_in_drain": round(len(inside) / minutes, 1) if minutes else None,
        "writes_by_kind": dict(Counter(str(w["kind"]) for w in writes).most_common()),
    }


def resources(samples: Sequence[dict[str, Any]], burst_start: float, drained_at: float | None) -> dict[str, Any]:
    """Memory (MiB) and Postgres connections: before the burst, peak, and steady (median after the drain)."""

    def mib(kb: float | None) -> float | None:
        return None if kb is None else round(kb / 1024, 1)

    def pick(rows: Iterable[dict[str, Any]], key: str) -> list[float]:
        return [float(r[key]) for r in rows if r.get(key) is not None]

    before = [s for s in samples if s["t"] < burst_start]
    after = [s for s in samples if drained_at is not None and s["t"] > drained_at]
    rss_all, rss_before, rss_after = pick(samples, "rss_kb"), pick(before, "rss_kb"), pick(after, "rss_kb")
    pg_all, pg_after = pick(samples, "pg_connections"), pick(after, "pg_connections")
    pending = [float(s.get("workflows", {}).get("PENDING", 0)) for s in samples if "workflows" in s]
    return {
        "samples": len(samples),
        "rss_mib_before": mib(statistics.median(rss_before)) if rss_before else None,
        "rss_mib_peak": mib(max(rss_all)) if rss_all else None,
        "rss_mib_steady": mib(statistics.median(rss_after)) if rss_after else None,
        "children_rss_mib_peak": mib(max(pick(samples, "children_rss_kb"), default=0.0)),
        "pg_connections_peak": int(max(pg_all)) if pg_all else None,
        "pg_connections_steady": statistics.median(pg_after) if pg_after else None,
        "workflows_pending_peak": int(max(pending)) if pending else None,
        "slots_in_use_peak": max(pick(samples, "slots_in_use"), default=None),
        "inbox_unprocessed_peak": int(max(pick(samples, "inbox_unprocessed"), default=0)),
        "threads_peak": max(pick(samples, "threads"), default=None),
        "ddra_networks_peak": max(pick(samples, "ddra_networks"), default=None),
        "ddra_containers_peak": max(pick(samples, "ddra_containers"), default=None),
    }


def odd_runs(runs: Sequence[dict[str, Any]], pulls: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Every run not at AWAITING_APPROVAL: its state, reason, DBOS recovery attempts, the states it reached, and the
    marker line (the comment's own leading line, cut to 80 characters) of each comment on its PR."""
    out = []
    for r in runs:
        if r["state"] == PROPOSAL_STATE:
            continue
        comments = pulls.get(r["pr"], {}).get("comments", [])
        out.append(
            {
                "pr": r["pr"],
                "state": r["state"],
                "reason": r.get("reason"),
                "workflow_recovery_attempts": r.get("workflow_recovery_attempts"),
                "reached": sorted(r.get("reached", {}), key=lambda k: r["reached"][k]),
                "comment_markers": [str(c["body"]).split("\n", 1)[0][:80] for c in comments],
            }
        )
    return out


def end_states(
    expected: Sequence[str],
    sent: Sequence[dict[str, Any]],
    runs: Sequence[dict[str, Any]],
    inbox: Sequence[dict[str, Any]],
    pulls: dict[str, dict[str, Any]],
    commits: int,
) -> dict[str, Any]:
    """Whether every PR ended as one PR alone does: one run, AWAITING_APPROVAL, one proposal comment, nothing pushed;
    every delivery stored once and processed; no dead inbox row. `problems` lists each break, empty when none."""
    problems: list[str] = []
    runs_by_pr = Counter(r["pr"] for r in runs)
    states = {r["pr"]: r["state"] for r in runs}
    for pr in expected:
        if runs_by_pr[pr] != 1:
            problems.append(f"{pr}: {runs_by_pr[pr]} runs")
        elif states[pr] != PROPOSAL_STATE:
            problems.append(f"{pr}: state {states[pr]}")
        proposals = sum("ddra:proposal" in c["body"] for c in pulls.get(pr, {}).get("comments", []))
        if proposals != 1:
            problems.append(f"{pr}: {proposals} proposal comments")
    for pr in sorted(set(runs_by_pr) - set(expected)):
        problems.append(f"{pr}: a run for a PR that was never delivered")
    if commits:
        problems.append(f"{commits} commits pushed with no approval")
    unique = {s["delivery_id"] for s in sent}
    stored = Counter(row["delivery_id"] for row in inbox)
    if lost := sorted(unique - set(stored)):
        problems.append(f"{len(lost)} deliveries not stored")
    for row in inbox:
        if row.get("processed_at") is None:
            problems.append(f"delivery {row['delivery_id']} not processed")
        if row.get("dead_at") is not None:
            problems.append(f"delivery {row['delivery_id']} dead: {row.get('last_error')}")
    statuses = Counter(str(s.get("status")) for s in sent)
    if bad := {k: n for k, n in statuses.items() if k != "202"}:
        problems.append(f"webhook answers other than 202: {bad}")
    return {
        "prs": len(expected),
        "runs": len(runs),
        "states": dict(Counter(states.values())),
        "deliveries_sent": len(sent),
        "repeats_sent": sum(1 for s in sent if s.get("repeat")),
        "inbox_rows": len(inbox),
        "inbox_max_attempts": max((int(r.get("attempts") or 0) for r in inbox), default=0),
        "webhook_status": dict(statuses),
        "webhook_answer_s": stats(s["elapsed_s"] for s in sent),
        "problems": problems,
    }


def slot_use(
    holds: Sequence[dict[str, Any]], run_ids: Sequence[str], span: tuple[float, float] | None
) -> dict[str, Any]:
    """Check-slot holds (scripts/load/slot_log.py): the wait for a slot and the hold, overall and summed per run
    (a hold belongs to the run whose id its workflow id starts with), and how busy the slots were over `span`."""
    per_run: dict[str, dict[str, float]] = {}
    unmatched = 0
    for h in holds:
        wf = str(h.get("wf") or "")
        run = next((r for r in run_ids if wf.startswith(r)), None)
        if run is None:
            unmatched += 1
            continue
        tot = per_run.setdefault(run, {"holds": 0, "wait_s": 0.0, "held_s": 0.0})
        tot["holds"] += 1
        tot["wait_s"] += float(h["wait_s"])
        tot["held_s"] += float(h["held_s"])
    held = sum(float(h["held_s"]) for h in holds)
    busy = None
    if span is not None and span[1] > span[0]:
        busy = round(held / (span[1] - span[0]), 3)
    return {
        "holds": len(holds),
        "unmatched_holds": unmatched,
        "wait_s": stats(float(h["wait_s"]) for h in holds),
        "held_s": stats(float(h["held_s"]) for h in holds),
        "per_run_holds": stats(t["holds"] for t in per_run.values()),
        "per_run_wait_s": stats(t["wait_s"] for t in per_run.values()),
        "per_run_held_s": stats(t["held_s"] for t in per_run.values()),
        "slot_seconds_per_drain_second": busy,
    }
