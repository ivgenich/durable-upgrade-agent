"""Recovery-time statistics for the kill-matrix summary: median, P95 and n per kill point and overall.

P95 is the nearest-rank percentile: the value at rank ceil(0.95 * n) of the sorted sample. With n = 5 that is the
largest value; it never interpolates, so every P95 we print is a time that was really measured.
"""

import math
import statistics
from pathlib import Path
from typing import Any

# summary key -> the record field (seconds) it is computed from
MEASURES = {"recovery_latency": "recovery_latency_s", "end_to_end": "end_to_end_s"}


def times_log_path(writes_log: Path) -> Path:
    """The recovery-times jsonl that sits next to the writes log: kill-matrix-writes.jsonl -> ....times.jsonl."""
    return writes_log.with_name(f"{writes_log.stem}.times.jsonl")


def p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def describe(values: list[float]) -> dict[str, Any]:
    """n, median and P95 in seconds (3 decimals); None for an empty sample."""
    if not values:
        return {"n": 0, "median_s": None, "p95_s": None}
    top = p95(values)
    assert top is not None
    return {"n": len(values), "median_s": round(statistics.median(values), 3), "p95_s": round(top, 3)}


def _values(records: list[dict[str, Any]], measure: str) -> list[float]:
    return [float(r[measure]) for r in records if r.get(measure) is not None]


def summarise_times(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Per kill point, per group of kill points (the prefix before ":": publisher, round, pr), and overall. A
    measure that applies to a record (its `applies` list) but is None there (not found, or outside its sanity bound)
    is counted in `unmeasured`, never as a zero."""
    by_point: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        by_point.setdefault(str(r["kill_point"]), []).append(r)
    points = {
        point: {
            "settled_by": rows[0].get("settled_by"),
            **{key: describe(_values(rows, field)) for key, field in MEASURES.items()},
        }
        for point, rows in sorted(by_point.items())
    }
    groups: dict[str, list[dict[str, Any]]] = {}
    for point, rows in by_point.items():  # "pr:pr.waiting_ci" -> group "pr"
        groups.setdefault(point.split(":", 1)[0], []).extend(rows)
    both = [
        float(r[MEASURES["end_to_end"]]) - float(r[MEASURES["recovery_latency"]])
        for r in records
        if r.get(MEASURES["end_to_end"]) is not None and r.get(MEASURES["recovery_latency"]) is not None
    ]
    return {
        "kill_points": points,
        "groups": {
            group: {
                "kill_points": len({str(r["kill_point"]) for r in rows}),
                **{key: describe(_values(rows, field)) for key, field in MEASURES.items()},
            }
            for group, rows in sorted(groups.items())
        },
        # end-to-end minus latency per record that has both: how long after its first new step the action settled
        "settle_after_first_step_s": {
            "n": len(both),
            "max": round(max(both), 3) if both else None,
            "min": round(min(both), 3) if both else None,
        },
        "overall": {key: describe(_values(records, field)) for key, field in MEASURES.items()},
        "records": len(records),
        "unmeasured": {
            key: sum(1 for r in records if r.get(field) is None and field in r.get("applies", MEASURES.values()))
            for key, field in MEASURES.items()
        },
    }
