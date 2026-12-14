"""recovery.measure with a Postgres clock far from the host clock: the offset's sign and the sanity bound."""

import time
from typing import Any

import pytest

from tests.faults import recovery

SKEW_S = 100.0  # host clock minus Postgres clock in this test; Docker Desktop's real offset is near zero
RESTART = recovery.Restart(wall_s=1_100.0, mono_s=50.0)  # host clock at the restart


class _Rows:
    def __init__(self, row: tuple[Any, ...] | None) -> None:
        self.row = row

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.row


class _Conn:
    """Postgres as measure sees it: its clock reads host time minus SKEW_S; the ledger row has the given time."""

    def __init__(self, ledger_db_s: float | None) -> None:
        self.ledger_db_s = ledger_db_s

    def __enter__(self) -> _Conn:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, sql: str, params: object = None) -> _Rows:
        if "clock_timestamp" in sql:
            return _Rows((time.time() - SKEW_S,))
        return _Rows((self.ledger_db_s,))


class _Client:
    def __init__(self, steps_ms: list[int]) -> None:
        self.steps_ms = steps_ms

    def list_workflow_steps(self, workflow_id: str, *, load_output: bool) -> list[dict[str, Any]]:
        return [{"completed_at_epoch_ms": ms, "function_name": "ddra.x.model_turn_step"} for ms in self.steps_ms]

    def destroy(self) -> None:
        return None


def _measure(
    monkeypatch: pytest.MonkeyPatch, *, ledger_db_s: float | None, steps_ms: list[int], workflow: bool = False
) -> dict[str, Any]:
    monkeypatch.setattr("tests.faults.recovery.time.time", lambda: 1_105.0)  # host clock when measure runs
    monkeypatch.setattr("tests.faults.recovery.time.monotonic", lambda: 55.0)  # the restarted process lived 5 s
    monkeypatch.setattr("tests.faults.recovery.psycopg.connect", lambda *a, **k: _Conn(ledger_db_s))
    monkeypatch.setattr(recovery, "DBOSClient", lambda **k: _Client(steps_ms))
    point = "pr:pr.after_outcome_edit" if workflow else "publisher:publish.before_write"
    return recovery.measure("postgresql://unused", point, RESTART, run_id="r", workflow_id="r" if workflow else None)


def test_a_postgres_time_is_moved_onto_the_host_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    # The ledger row was confirmed at Postgres time 1002.0, which is host time 1102.0: 2 s after the restart.
    row = _measure(monkeypatch, ledger_db_s=1_002.0, steps_ms=[])
    assert row["end_to_end_s"] == 2.0
    assert row["recovery_latency_s"] is None  # the publisher runs no workflow
    assert row["restart_process_s"] == 5.0


def test_the_first_step_recorded_after_the_restart_is_the_latency(monkeypatch: pytest.MonkeyPatch) -> None:
    row = _measure(monkeypatch, ledger_db_s=1_002.0, steps_ms=[1_099_000, 1_101_500, 1_103_000], workflow=True)
    assert row["recovery_latency_s"] == 1.5  # the step done before the restart (1099.0) is a replayed record


def test_a_time_outside_the_restarted_process_is_unmeasured_not_a_number(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _measure(monkeypatch, ledger_db_s=990.0, steps_ms=[])["end_to_end_s"] is None  # 10 s before the restart
    assert _measure(monkeypatch, ledger_db_s=1_010.0, steps_ms=[])["end_to_end_s"] is None  # after the process ended
    assert _measure(monkeypatch, ledger_db_s=None, steps_ms=[])["end_to_end_s"] is None  # no CONFIRMED row
    assert _measure(monkeypatch, ledger_db_s=1_005.9, steps_ms=[])["end_to_end_s"] == 5.9  # within the 1 s slack
