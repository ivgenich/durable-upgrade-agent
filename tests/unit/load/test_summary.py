"""scripts/load/summary.py: the burst's numbers from raw records."""

from typing import Any

from scripts.load import summary
from scripts.load.deliveries import schedule

PR = "o/a#1"


def _run(pr: str = PR, state: str = "AWAITING_APPROVAL", **reached: float) -> dict[str, Any]:
    return {
        "run_id": f"ddra:v1:{pr.replace('#', ':')}:h",
        "pr": pr,
        "state": state,
        "run_created": 101.0,
        "workflow_created": 102.0,
        "reached": reached,
    }


def _sent(pr: str = PR, at: float = 100.0, delivery: str = "d1", repeat: bool = False) -> dict[str, Any]:
    return {"pr": pr, "delivery_id": delivery, "sent_at": at, "status": 202, "elapsed_s": 0.01, "repeat": repeat}


def _inbox(pr: str = PR, delivery: str = "d1", **extra: Any) -> dict[str, Any]:
    repo, number = pr.split("#")
    row = {
        "delivery_id": delivery,
        "repo": repo,
        "pr_number": int(number),
        "received_at": 100.5,
        "processed_at": 101.0,
        "attempts": 1,
        "dead_at": None,
    }
    return row | extra


def _pulls(*prs: str, proposals: int = 1) -> dict[str, dict[str, Any]]:
    return {pr: {"comments": [{"body": "<!-- ddra:proposal run=x -->"}] * proposals} for pr in prs}


def test_stats_use_nearest_rank_and_skip_missing_values() -> None:
    s = summary.stats([5.0, 1.0, None, 3.0, 2.0, 4.0])
    assert (s["count"], s["min"], s["p50"], s["p90"], s["max"], s["mean"]) == (5, 1.0, 3.0, 5.0, 5.0, 3.0)
    assert summary.stats([])["p50"] is None


def test_stage_times_count_from_the_earliest_send_not_the_repeat() -> None:
    sent = [_sent(at=100.0), _sent(at=130.0, repeat=True)]
    t = summary.timings(sent, [_run(REPAIRING=103.0, AWAITING_APPROVAL=110.0)], [_inbox()])
    [row] = t["per_pr"]
    assert row["stored_s"] == 0.5
    assert row["run_created_s"] == 1.0
    assert row["proposal_s"] == 10.0
    assert row["workflow_to_proposal_s"] == 8.0
    assert t["stages"]["proposal_s"]["count"] == 1


def test_drain_spans_earliest_send_to_last_proposal() -> None:
    runs = [_run(AWAITING_APPROVAL=160.0), _run("o/a#2", AWAITING_APPROVAL=130.0), _run("o/a#3", "NEEDS_HUMAN")]
    d = summary.drain([_sent(at=100.0), _sent("o/a#2", at=120.0, delivery="d2")], runs)
    assert (d["total_s"], d["proposals"], d["per_min"]) == (60.0, 2, 2.0)


def test_api_calls_peak_windows_and_errors() -> None:
    reqs = [{"route": "rest.get_pull", "outcome": "200", "at": t} for t in (0.0, 0.2, 0.9, 1.5, 70.0)]
    reqs += [{"route": "rest.get_contents", "outcome": "404", "at": 2.0}, {"route": "x", "outcome": "502", "at": 3.0}]
    a = summary.api_calls(reqs, [{"kind": "comment"}], (0.0, 60.0))
    assert a["total"] == 7
    assert a["peak_per_s"] == 3
    assert a["peak_per_min"] == 6
    assert a["errors_or_limits"] == 1  # the 502; a 404 is an answer
    assert a["in_drain_span"] == 6
    assert a["mean_per_min_in_drain"] == 6.0
    assert a["writes_by_kind"] == {"comment": 1}


def test_resources_split_before_peak_and_steady() -> None:
    samples = [
        {"t": 1.0, "rss_kb": 1024 * 100, "pg_connections": 5, "workflows": {"PENDING": 0}},
        {
            "t": 5.0,
            "rss_kb": 1024 * 300,
            "pg_connections": 12,
            "workflows": {"PENDING": 40},
            "slots_in_use": 1.0,
            "threads": 120,
            "ddra_networks": 7,
        },
        {"t": 9.0, "rss_kb": 1024 * 200, "pg_connections": 8, "workflows": {"PENDING": 40}},
        {"t": 10.0, "rss_kb": 1024 * 220, "pg_connections": 8, "workflows": {"PENDING": 40}},
    ]
    r = summary.resources(samples, burst_start=2.0, drained_at=8.0)
    assert (r["rss_mib_before"], r["rss_mib_peak"], r["rss_mib_steady"]) == (100.0, 300.0, 210.0)
    assert (r["pg_connections_peak"], r["pg_connections_steady"]) == (12, 8.0)
    assert (r["workflows_pending_peak"], r["slots_in_use_peak"]) == (40, 1.0)
    assert (r["threads_peak"], r["ddra_networks_peak"], r["ddra_containers_peak"]) == (120, 7, None)


def test_end_states_clean_burst_has_no_problems() -> None:
    sent = [_sent(), _sent(repeat=True)]
    e = summary.end_states([PR], sent, [_run()], [_inbox()], _pulls(PR), commits=0)
    assert e["problems"] == []
    assert (e["deliveries_sent"], e["repeats_sent"], e["inbox_rows"]) == (2, 1, 1)


def test_end_states_name_every_break() -> None:
    runs = [_run(), _run(), _run("o/a#2", "FAILED"), _run("o/z#9")]
    sent = [_sent(), _sent("o/a#2", delivery="d2"), _sent("o/a#3", delivery="d3") | {"status": 500}]
    inbox = [_inbox(), _inbox("o/a#2", "d2", processed_at=None, dead_at=5.0, last_error="boom")]
    pulls = _pulls(PR, proposals=2) | _pulls("o/a#2", proposals=0)
    problems = summary.end_states([PR, "o/a#2", "o/a#3"], sent, runs, inbox, pulls, commits=1)["problems"]
    assert problems == [
        "o/a#1: 2 runs",
        "o/a#1: 2 proposal comments",
        "o/a#2: state FAILED",
        "o/a#2: 0 proposal comments",
        "o/a#3: 0 runs",
        "o/a#3: 0 proposal comments",
        "o/z#9: a run for a PR that was never delivered",
        "1 commits pushed with no approval",
        "1 deliveries not stored",
        "delivery d2 not processed",
        "delivery d2 dead: boom",
        "webhook answers other than 202: {'500': 1}",
    ]


def test_slot_use_sums_holds_per_run_by_workflow_id_prefix() -> None:
    run = "ddra:v1:o/a:1:h"
    holds: list[dict[str, Any]] = [
        {"wf": run, "wait_s": 0.0, "held_s": 2.0},
        {"wf": f"{run}-round-1", "wait_s": 3.0, "held_s": 1.0},
        {"wf": None, "wait_s": 1.0, "held_s": 1.0},
    ]
    s = summary.slot_use(holds, [run], (0.0, 8.0))
    assert (s["holds"], s["unmatched_holds"]) == (3, 1)
    assert (s["per_run_wait_s"]["max"], s["per_run_held_s"]["max"]) == (3.0, 3.0)
    assert s["slot_seconds_per_drain_second"] == 0.5


def test_schedule_spreads_sends_over_the_window() -> None:
    assert schedule(5, 60.0) == [0.0, 15.0, 30.0, 45.0, 60.0]
    assert schedule(3, 0.0) == [0.0, 0.0, 0.0]
    assert schedule(1, 60.0) == [0.0]


def test_proposals_by_counts_prs_within_each_mark() -> None:
    per_pr: list[dict[str, Any]] = [{"proposal_s": 30.0}, {"proposal_s": 61.0}, {"proposal_s": None}]
    assert summary.proposals_by(per_pr, marks=(60, 120)) == {"60s": 1, "120s": 2}


def test_odd_runs_list_each_run_not_awaiting_approval_with_its_comment_markers() -> None:
    failed = _run("o/a#2", "FAILED", REPAIRING=1.0, PREFLIGHT=0.5) | {"reason": "internal_error:X"}
    failed["workflow_recovery_attempts"] = 1
    pulls = {"o/a#2": {"comments": [{"body": "<!-- ddra:outcome run=x -->\nlong text"}]}}
    assert summary.odd_runs([_run(), failed], pulls) == [
        {
            "pr": "o/a#2",
            "state": "FAILED",
            "reason": "internal_error:X",
            "workflow_recovery_attempts": 1,
            "reached": ["PREFLIGHT", "REPAIRING"],
            "comment_markers": ["<!-- ddra:outcome run=x -->"],
        }
    ]
