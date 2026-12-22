"""The time rules of ddra_gate_findings_total (app/gate_counts.py): each run counts once whenever the refreshes come."""

from datetime import datetime, timedelta

import pytest

from ddra.app.gate_codes import BLOCKED
from ddra.app.gate_counts import OVERLAP, WINDOW, GateCounts
from ddra.core.states import State
from ddra.storage import gate_events, runs
from ddra.storage.db import Conn, connect
from tests.helpers import db_url

pytestmark = pytest.mark.integration
CODE = "protected_path"
MICRO = timedelta(microseconds=1)


def _blocked(conn: Conn, pr: int, at: datetime, *, made: datetime | None = None) -> str:
    """A run the gates stopped at `at`, made at `made` (default: the same time)."""
    run = runs.create(conn, repo="acme/widget", pr_number=pr, head_sha=f"{pr:040x}", base_sha="b" * 40)
    assert run is not None
    runs.transition(conn, run.run_id, State.PREFLIGHT)
    runs.transition(conn, run.run_id, State.NEEDS_HUMAN, reason=CODE, data={"findings": [CODE]})
    conn.execute(
        "UPDATE repair_runs SET created_at = %s, updated_at = %s WHERE run_id = %s", (made or at, at, run.run_id)
    )
    conn.execute("UPDATE audit_events SET created_at = %s WHERE run_id = %s", (at, run.run_id))
    conn.commit()
    return run.run_id


def _count(counts: GateCounts) -> int:
    return sum(int(s.value) for s in counts.metric().samples if dict(s.labels) == {"code": CODE, "outcome": BLOCKED})


def test_a_run_counts_once_however_the_refreshes_fall(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = gate_events.now(conn)
    _blocked(conn, 1, lock - timedelta(minutes=5))  # before the lock: never counted
    run_id = _blocked(conn, 2, lock + timedelta(seconds=1))
    counts = GateCounts()

    def refresh(minute: int) -> int:
        monkeypatch.setattr(gate_events, "now", lambda _conn: lock + timedelta(minutes=minute))
        counts.update(conn, lock)
        return _count(counts)

    assert [refresh(m) for m in (0, 7, 8, 30, 31)] == [1, 1, 1, 1, 1]
    # The run moves on later (its CI, a review): the old ending is not new because the run changed.
    conn.execute("UPDATE repair_runs SET updated_at = %s WHERE run_id = %s", (lock + timedelta(minutes=31), run_id))
    assert [refresh(m) for m in (31, 32)] == [1, 1]


def test_a_long_time_without_a_scrape_is_caught_up_a_day_at_a_time(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    now = gate_events.now(conn)
    lock = now - timedelta(days=5)
    edge = lock + WINDOW  # where the initial read ends
    for pr, at in enumerate((lock, edge - MICRO, edge, edge + MICRO, now - timedelta(minutes=1)), start=1):
        _blocked(conn, pr, at)
    _blocked(conn, 6, lock + timedelta(days=3), made=lock - timedelta(days=2))  # made long before its window
    read: list[tuple[datetime, datetime]] = []
    between = gate_events.between

    def spy(c: Conn, since: datetime, until: datetime, single: list[str]) -> list[gate_events.GateEvent]:
        read.append((since, until))
        return between(c, since, until, single)

    monkeypatch.setattr(gate_events, "between", spy)
    monkeypatch.setattr(gate_events, "now", lambda _conn: now)
    counts = GateCounts()
    seen = []
    for _ in range(8):
        counts.update(conn, lock)
        seen.append(_count(counts))
    assert seen[0] == 2  # one day only: the lock's own moment, and just before the edge
    assert seen == sorted(seen)
    assert seen[-1] == 6
    assert all(until - since <= WINDOW + OVERLAP for since, until in read)
    assert read[-1] == (now - OVERLAP, now + OVERLAP)  # caught up: back to the small read


def test_a_transition_in_a_long_transaction_counts_once(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its row carries the transaction's start, which is long before the overlap when it is committed."""
    lock = gate_events.now(conn)
    conn.commit()
    counts = GateCounts()

    def refresh(minute: int) -> int:
        monkeypatch.setattr(gate_events, "now", lambda _conn: lock + timedelta(minutes=minute))
        counts.update(conn, lock)
        conn.commit()
        return _count(counts)

    with connect(db_url(conn)) as slow:
        run = runs.create(slow, repo="acme/widget", pr_number=9, head_sha="9" * 40, base_sha="b" * 40)
        assert run is not None
        runs.transition(slow, run.run_id, State.PREFLIGHT)
        runs.transition(slow, run.run_id, State.NEEDS_HUMAN, reason=CODE, data={"findings": [CODE]})
        assert [refresh(m) for m in (0, 30, 60)] == [0, 0, 0]
        slow.commit()
    assert [refresh(m) for m in (90, 91, 120)] == [1, 1, 1]


def test_a_session_left_open_does_not_make_the_read_grow(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = gate_events.now(conn)
    conn.commit()
    read: list[tuple[datetime, datetime]] = []

    def spy(_conn: Conn, since: datetime, until: datetime, _single: list[str]) -> list[gate_events.GateEvent]:
        read.append((since, until))
        return []

    monkeypatch.setattr(gate_events, "oldest_open", lambda _conn: lock)
    monkeypatch.setattr(gate_events, "between", spy)
    counts = GateCounts()
    for hour in range(0, 24 * 5, 6):
        monkeypatch.setattr(gate_events, "now", lambda _conn, h=hour: lock + timedelta(hours=h))
        counts.update(conn, lock)
    assert read[3][0] == lock
    assert read[-1][0] > lock
    assert all(until - since <= 2 * WINDOW + OVERLAP for since, until in read)
