"""Prometheus text rendering (app/metrics_text.py) and the process's own metrics (app/metrics.py from_process)."""

from dataclasses import dataclass

from ddra.app import metrics
from ddra.app.metrics_text import Metric, Sample, by_label, counter, gauge, render
from ddra.app.ops_state import OpsState
from ddra.sandbox import check_limits


def test_gauges_counters_and_labels_render_in_the_text_format() -> None:
    text = render(
        [
            gauge("ddra_spend_usd_24h", "Spend.", 1.25),
            counter("ddra_runs_started_total", "Started.", 3),
            by_label("ddra_runs_active", "gauge", "Active.", "state", {"REPAIRING": 2, "RECEIVED": 0}),
        ]
    )
    assert text == (
        "# HELP ddra_spend_usd_24h Spend.\n"
        "# TYPE ddra_spend_usd_24h gauge\n"
        "ddra_spend_usd_24h 1.25\n"
        "# HELP ddra_runs_started_total Started.\n"
        "# TYPE ddra_runs_started_total counter\n"
        "ddra_runs_started_total 3\n"
        "# HELP ddra_runs_active Active.\n"
        "# TYPE ddra_runs_active gauge\n"
        'ddra_runs_active{state="RECEIVED"} 0\n'
        'ddra_runs_active{state="REPAIRING"} 2\n'
    )


def test_an_unknown_value_is_left_out_not_shown_as_zero() -> None:
    assert render([gauge("ddra_heartbeat_age_seconds", "Age.", None)]) == ""


def test_label_values_are_escaped() -> None:
    m = Metric("m", "gauge", "h", [Sample(1.0, (("l", 'a"b\\c\nd'),))])
    assert 'm{l="a\\"b\\\\c\\nd"} 1' in render([m])


@dataclass
class _Loop:
    last_pass_at: float | None


def test_process_metrics_read_the_loops_and_sandbox_slots() -> None:
    state = OpsState("postgresql://unused", _Loop(90.0), 5.0, poller=_Loop(None), poll_interval_s=180.0)
    state.started_at = 1_700_000_000.0
    check_limits.configure(max_concurrent=2)
    try:
        with check_limits.slot():
            text = render(metrics.from_process(state, now=lambda: 100.0))
    finally:
        check_limits.configure()
    assert "ddra_drain_pass_age_seconds 10\n" in text
    assert "ddra_poll_pass_age_seconds" not in text  # no pass yet: absent
    assert "ddra_sandbox_slots_in_use 1\n" in text
    assert "ddra_sandbox_slots 2\n" in text
    assert "process_start_time_seconds 1700000000\n" in text
    assert check_limits.in_use() == 0
