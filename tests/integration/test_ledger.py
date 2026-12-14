import pytest

from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage.db import Conn

pytestmark = pytest.mark.integration


def _seed_run(conn: Conn) -> None:
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state)"
        " VALUES ('run-1', 'o/r', 1, 'h', 'b', 'PUBLISHING')"
    )
    conn.commit()


def test_intent_is_recorded_once_and_survives_a_second_call(conn: Conn) -> None:
    _seed_run(conn)
    first = ledger.record_intent(conn, op_key="k", run_id="run-1", repo="o/r", branch="b", parent_sha="p1")
    ledger.set_status(conn, "k", Status.UNKNOWN, error="timeout")
    again = ledger.record_intent(conn, op_key="k", run_id="run-1", repo="o/r", branch="b", parent_sha="p2")
    assert first.status is Status.INTENT
    assert again.status is Status.UNKNOWN
    assert again.parent_sha == "p1"  # the original expected head is kept


def test_attempts_count_up(conn: Conn) -> None:
    _seed_run(conn)
    ledger.record_intent(conn, op_key="k", run_id="run-1", repo="o/r", branch="b", parent_sha="p")
    assert [ledger.count_attempt(conn, "k") for _ in range(3)] == [1, 2, 3]


def test_router_recognises_our_own_commit(conn: Conn) -> None:
    _seed_run(conn)
    ledger.record_intent(conn, op_key="k", run_id="run-1", repo="o/r", branch="b", parent_sha="p")
    ledger.set_status(conn, "k", Status.CONFIRMED, result_sha="abc")
    assert ledger.is_our_commit(conn, "abc")
    assert not ledger.is_our_commit(conn, "def")
