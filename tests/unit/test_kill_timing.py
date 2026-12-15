"""Recovery-time math for the kill-matrix summary (tests/faults/timing.py): median, nearest-rank P95, n."""

import json
from pathlib import Path

import pytest

from tests.faults.summary import main, summarise
from tests.faults.timing import describe, p95, summarise_times, times_log_path


def test_median_and_nearest_rank_p95() -> None:
    assert describe([5.0, 1.0, 4.0, 2.0, 3.0]) == {"n": 5, "median_s": 3.0, "p95_s": 5.0}  # unsorted input
    assert describe([float(v) for v in range(1, 11)]) == {"n": 10, "median_s": 5.5, "p95_s": 10.0}
    # rank ceil(0.95 * 40) = 38: the 38th smallest, not the largest, and never an interpolated value
    assert p95([float(v) for v in range(40, 0, -1)]) == 38.0
    assert p95([float(v) for v in range(1, 21)]) == 19.0
    assert describe([0.1234]) == {"n": 1, "median_s": 0.123, "p95_s": 0.123}
    assert describe([2.0, 2.0, 2.0]) == {"n": 3, "median_s": 2.0, "p95_s": 2.0}  # equal times each count


def test_an_empty_sample_has_no_numbers() -> None:
    assert describe([]) == {"n": 0, "median_s": None, "p95_s": None}
    assert p95([]) is None


def _row(point: str, latency: float | None, e2e: float | None, applies: list[str] | None = None) -> dict[str, object]:
    row: dict[str, object] = {
        "kill_point": point,
        "settled_by": f"settled {point}",
        "recovery_latency_s": latency,
        "end_to_end_s": e2e,
    }
    if applies is not None:
        row["applies"] = applies
    return row


def test_times_group_per_kill_point_and_pool_overall() -> None:
    rows = [
        _row("pr:pr.waiting_ci", 1.0, 4.0),
        _row("pr:pr.waiting_ci", 3.0, 6.0),
        _row("pr:pr.waiting_ci", None, 5.0),  # latency not found: unmeasured, not a zero
        _row("publisher:publish.before_write", None, 0.5, applies=["end_to_end_s"]),  # no workflow: n/a
    ]
    t = summarise_times(rows)
    ci = t["kill_points"]["pr:pr.waiting_ci"]
    assert ci["settled_by"] == "settled pr:pr.waiting_ci"
    assert ci["recovery_latency"] == {"n": 2, "median_s": 2.0, "p95_s": 3.0}
    assert ci["end_to_end"] == {"n": 3, "median_s": 5.0, "p95_s": 6.0}
    pub = t["kill_points"]["publisher:publish.before_write"]
    assert pub["recovery_latency"]["n"] == 0
    assert t["overall"]["end_to_end"] == {"n": 4, "median_s": 4.5, "p95_s": 6.0}
    assert t["overall"]["recovery_latency"] == {"n": 2, "median_s": 2.0, "p95_s": 3.0}
    assert t["unmeasured"] == {"recovery_latency": 1, "end_to_end": 0}
    assert t["records"] == 4
    assert t["groups"]["pr"] == {
        "kill_points": 1,
        "recovery_latency": {"n": 2, "median_s": 2.0, "p95_s": 3.0},
        "end_to_end": {"n": 3, "median_s": 5.0, "p95_s": 6.0},
    }
    assert t["groups"]["publisher"]["end_to_end"] == {"n": 1, "median_s": 0.5, "p95_s": 0.5}
    assert t["settle_after_first_step_s"] == {"n": 2, "max": 3.0, "min": 3.0}


def test_groups_pool_their_kill_points_and_the_settle_gap_takes_the_extremes() -> None:
    rows = [
        _row("round:round.a", 2.0, 2.0),
        _row("round:round.b", 2.2, 2.25),
        _row("round:round.b", 2.4, 2.398),  # a ledger settled inside the first step: end-to-end below latency
        _row("pr:pr.x", 3.0, 3.01),
    ]
    t = summarise_times(rows)
    assert t["groups"]["round"]["kill_points"] == 2
    assert t["groups"]["round"]["end_to_end"] == {"n": 3, "median_s": 2.25, "p95_s": 2.398}
    assert sorted(t["groups"]) == ["pr", "round"]
    assert t["settle_after_first_step_s"] == {"n": 4, "max": 0.05, "min": -0.002}


def test_the_summary_reads_the_times_log_next_to_the_writes_log(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    junit = tmp_path / "k.xml"
    junit.write_text('<testsuites><testsuite><testcase classname="c" name="t[rep0]"/></testsuite></testsuites>')
    writes = tmp_path / "w.jsonl"
    writes.write_text(json.dumps({"test": "t", "commits": 1, "comments": 0, "duplicate_writes": 0}) + "\n")
    assert summarise(junit, writes)["recovery"] is None  # no times log given: no numbers, not zeros
    times = times_log_path(writes)
    assert times == tmp_path / "w.times.jsonl"
    times.write_text(json.dumps(_row("pr:pr.after_outcome_edit", 2.0, 2.5)) + "\n")
    assert main([str(junit), str(writes)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["recovery"]["kill_points"]["pr:pr.after_outcome_edit"]["end_to_end"]["median_s"] == 2.5
    assert out["ok"] is True
