"""Ended runs by reason and run times for /metrics, on real Postgres: the numbers, and what the reads cost."""

import re

import pytest

from ddra.app import end_reasons, run_metrics
from ddra.app.metrics_text import render
from ddra.core.states import State
from ddra.mac import report
from ddra.storage import run_window, runs
from ddra.storage.db import Conn
from tests.integration.test_gate_counts_cost import seed_large

pytestmark = pytest.mark.integration
DAY = report.DAY_S


def _run(conn: Conn, pr: int, *, created_h: float, proposed_h: float | None, ended_h: float | None, why: str) -> None:
    """A run made, proposed and ended that many hours ago, moved by the service's own transition()."""
    run = runs.create(conn, repo="acme/widget", pr_number=pr, head_sha="a" * 40, base_sha="b" * 40)
    assert run is not None
    states = [State.PREFLIGHT, State.REPAIRING, State.VERIFYING, State.AWAITING_APPROVAL]
    for state in states if proposed_h is not None else states[:1]:
        runs.transition(conn, run.run_id, state)
    if ended_h is not None:
        runs.transition(conn, run.run_id, State.NEEDS_HUMAN, reason=why)
    last = ended_h if ended_h is not None else proposed_h
    conn.execute(
        "UPDATE repair_runs SET created_at = now() - %s * interval '1 hour', updated_at = now() - %s * interval"
        " '1 hour' WHERE run_id = %s",
        (created_h, last, run.run_id),
    )
    conn.execute(
        "UPDATE audit_events SET created_at = now() - %s * interval '1 hour'"
        " WHERE run_id = %s AND data->>'to' = 'AWAITING_APPROVAL'",
        (proposed_h, run.run_id),
    )
    conn.commit()


def test_reasons_and_times_cover_the_last_24_hours(conn: Conn) -> None:
    _run(conn, 1, created_h=3, proposed_h=2, ended_h=1, why="approval_timeout")
    _run(conn, 2, created_h=10, proposed_h=6, ended_h=None, why="")  # still waits
    _run(conn, 3, created_h=5, proposed_h=None, ended_h=4.5, why="internal_error:acme/widget")
    _run(conn, 4, created_h=100, proposed_h=90, ended_h=20, why="rejected_by_human")  # only its end is in the window
    _run(conn, 5, created_h=100, proposed_h=99, ended_h=98, why="ci_failed")  # all of it is older
    text = render(run_metrics.read(conn))
    assert 'ddra_runs_ended_by_reason_24h{reason="approval_timeout"} 1\n' in text
    assert 'ddra_runs_ended_by_reason_24h{reason="internal_error"} 1\n' in text
    assert 'ddra_runs_ended_by_reason_24h{reason="rejected_by_human"} 1\n' in text
    assert 'ddra_runs_ended_by_reason_24h{reason="ci_failed"} 0\n' in text
    assert "acme" not in text
    assert 'ddra_run_duration_runs_24h{until="proposal"} 2\n' in text
    assert 'ddra_run_duration_runs_24h{until="end"} 3\n' in text
    for quantile, until, seconds in (
        ("0.5", "proposal", 3600),
        ("1", "proposal", 4 * 3600),
        ("0.5", "end", 2 * 3600),
        ("1", "end", 80 * 3600),
    ):
        assert f'ddra_run_duration_seconds_24h{{quantile="{quantile}",until="{until}"}} {seconds}\n' in text


def test_the_reasons_add_up_to_the_ended_runs_by_state(conn: Conn) -> None:
    for pr, why in enumerate(("ci_failed", "ci_failed", "free text", "agent_error"), start=1):
        _run(conn, pr, created_h=3, proposed_h=2, ended_h=1, why=why)
    [reasons, *_] = run_metrics.read(conn)
    assert sum(s.value for s in reasons.samples) == sum(report.gather(conn).ended.values()) == 4
    assert len(reasons.samples) == len(end_reasons.LABELS)  # the series never grow


def test_with_no_runs_the_times_are_absent_and_the_counts_are_zero(conn: Conn) -> None:
    text = render(run_metrics.read(conn))
    assert "ddra_run_duration_seconds_24h{" not in text
    assert 'ddra_run_duration_runs_24h{until="end"} 0\n' in text


def test_the_proposal_read_uses_the_index_and_only_the_runs_of_the_window(conn: Conn) -> None:
    seed_large(conn, 20_000, 10)
    conn.execute("SET max_parallel_workers_per_gather = 0")
    args = {"window": DAY, "state": "AWAITING_APPROVAL"}
    plan = [str(r[0]) for r in conn.execute(f"EXPLAIN (ANALYZE, COSTS OFF) {run_window.PROPOSED_SQL}", args).fetchall()]
    audit = [line for line in plan if "audit_events" in line]
    assert any("audit_events_run_kind" in line for line in audit), plan
    assert not any("Seq Scan" in line for line in audit), audit
    changed = conn.execute(
        "SELECT count(*) FROM repair_runs WHERE updated_at > now() - make_interval(secs => %s)", (DAY,)
    ).fetchone()
    assert changed is not None
    loops = {int(m[1]) for line in audit if (m := re.search(r"loops=(\d+)", line))}
    assert loops == {int(str(changed[0]))}, audit  # one lookup per run changed in the window
