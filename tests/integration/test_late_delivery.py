"""Item: a late or repeated opened/synchronize delivery never starts a second run for a head already handled."""

from typing import Any

import pytest

from ddra.core.states import State
from ddra.storage import inbox, runs
from ddra.storage.db import Conn
from ddra.storage.inbox_processor import drain

pytestmark = pytest.mark.integration


def _pr(action: str, head: str, updated_at: str | None = None) -> dict[str, Any]:
    pull: dict[str, Any] = {
        "number": 3,
        "user": {"login": "dependabot[bot]", "type": "Bot"},
        "head": {"sha": head, "repo": {"full_name": "o/r"}},
        "base": {"sha": "b1"},
    }
    if updated_at:
        pull["updated_at"] = updated_at
    return {"action": action, "repository": {"full_name": "o/r"}, "pull_request": pull}


def _deliver(conn: Conn, delivery: str, payload: dict[str, Any]) -> tuple[list[str], list[str]]:
    inbox.store(conn, delivery_id=delivery, event="pull_request", payload=payload)
    started: list[str] = []
    woken: list[str] = []
    drain(conn, started.append, woken.append)
    return started, woken


def _end(conn: Conn, run_id: str, state: State) -> None:
    runs.transition(conn, run_id, state, reason="test")
    conn.commit()


def _count(conn: Conn) -> int:
    row = conn.execute("SELECT count(*) FROM repair_runs").fetchone()
    conn.commit()
    return int(str(row[0])) if row else 0


def test_late_synchronize_for_a_head_that_already_had_a_run_is_ignored(conn: Conn) -> None:
    assert _deliver(conn, "d1", _pr("opened", "h1")) == (["ddra:v1:o/r:3:h1"], [])
    _end(conn, "ddra:v1:o/r:3:h1", State.SUPERSEDED)
    assert _deliver(conn, "d2", _pr("synchronize", "h2")) == (["ddra:v1:o/r:3:h2"], [])
    _end(conn, "ddra:v1:o/r:3:h2", State.NEEDS_HUMAN)  # e.g. a human rejected the proposal
    assert _deliver(conn, "d3", _pr("synchronize", "h1")) == ([], [])  # H1's push, delivered late
    assert _deliver(conn, "d4", _pr("synchronize", "h2")) == ([], [])  # a second copy for H2
    assert _count(conn) == 2


def test_a_repeat_while_the_heads_run_is_active_only_wakes_it(conn: Conn) -> None:
    _deliver(conn, "d1", _pr("opened", "h1"))
    assert _deliver(conn, "d2", _pr("synchronize", "h1")) == ([], ["ddra:v1:o/r:3:h1"])
    assert _count(conn) == 1


def test_a_stale_head_that_never_had_a_run_is_ignored(conn: Conn) -> None:
    _deliver(conn, "d1", _pr("opened", "h2"))  # H1's webhook never came in time; H2's run exists
    _end(conn, "ddra:v1:o/r:3:h2", State.NEEDS_HUMAN)
    assert _deliver(conn, "d2", _pr("synchronize", "h1", updated_at="2001-01-01T00:00:00Z")) == ([], [])
    assert _count(conn) == 1


def test_a_newer_head_after_an_ended_run_still_starts(conn: Conn) -> None:
    _deliver(conn, "d1", _pr("opened", "h1"))
    _end(conn, "ddra:v1:o/r:3:h1", State.NEEDS_HUMAN)
    assert _deliver(conn, "d2", _pr("synchronize", "h2", updated_at="2999-01-01T00:00:00Z")) == (
        ["ddra:v1:o/r:3:h2"],
        [],
    )


def test_reopened_gives_a_handled_head_a_new_generation(conn: Conn) -> None:
    _deliver(conn, "d1", _pr("opened", "h1"))
    _end(conn, "ddra:v1:o/r:3:h1", State.CANCELLED)  # the PR was closed
    reopened = _pr("reopened", "h1", updated_at="2999-01-01T00:00:00Z")
    assert _deliver(conn, "d2", reopened) == ([runs.run_id_for("o/r", 3, "h1", 1)], [])


def test_a_replayed_reopen_with_a_fresh_delivery_id_starts_nothing(conn: Conn) -> None:
    _deliver(conn, "d1", _pr("opened", "h1"))
    _end(conn, "ddra:v1:o/r:3:h1", State.CANCELLED)
    reopened = _pr("reopened", "h1", updated_at="2999-01-01T00:00:00Z")
    assert _deliver(conn, "d2", reopened) == ([runs.run_id_for("o/r", 3, "h1", 1)], [])
    _end(conn, runs.run_id_for("o/r", 3, "h1", 1), State.NEEDS_HUMAN)  # e.g. a writer rejected it
    # The same signed body again, under new delivery ids: its updated_at is older than the run it started.
    old = _pr("reopened", "h1", updated_at="2001-01-01T00:00:00Z")
    for n in range(3):
        assert _deliver(conn, f"replay-{n}", old) == ([], [])
    assert _deliver(conn, "no-time", _pr("reopened", "h1")) == ([], [])
    assert _count(conn) == 2
    assert _refusals(conn) == 4


def test_genuine_reopens_are_capped_per_head(conn: Conn) -> None:
    _deliver(conn, "d1", _pr("opened", "h1"))
    for gen in (1, 2, 3):
        _end(conn, runs.run_id_for("o/r", 3, "h1", gen - 1), State.CANCELLED)
        later = _pr("reopened", "h1", updated_at=f"29{gen:02d}-01-01T00:00:00Z")
        expected = [runs.run_id_for("o/r", 3, "h1", gen)] if gen < 3 else []
        assert _deliver(conn, f"r{gen}", later) == (expected, [])
    assert _count(conn) == 3
    assert _refusals(conn) == 1


def _refusals(conn: Conn) -> int:
    row = conn.execute("SELECT count(*) FROM audit_events WHERE kind = 'reopen_refused'").fetchone()
    conn.commit()
    return int(str(row[0])) if row else 0


def test_runs_an_outage_ended_do_not_use_up_the_reopen_limit(conn: Conn) -> None:
    _deliver(conn, "d1", _pr("opened", "h1"))
    for gen in (1, 2, 3):
        runs.transition(conn, runs.run_id_for("o/r", 3, "h1", gen - 1), State.FAILED, reason="github_unavailable")
        conn.commit()
        later = _pr("reopened", "h1", updated_at=f"29{gen:02d}-01-01T00:00:00Z")
        assert _deliver(conn, f"r{gen}", later) == ([runs.run_id_for("o/r", 3, "h1", gen)], [])
    assert _refusals(conn) == 0
