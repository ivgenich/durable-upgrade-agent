"""Call intents keep a paid call on the books between the call and its usage row (storage/call_intents.py)."""

import pytest

from ddra.agent.provider import Turn, Usage
from ddra.storage import call_intents as ci
from ddra.storage import spend
from ddra.storage.db import Conn
from ddra.storage.spend_scope import Cap
from ddra.workflows.usage import record_usage, run_spent_usd, spent_since

pytestmark = pytest.mark.integration
KEY = "run-1:1:1"


@pytest.fixture
def run(conn: Conn) -> Conn:
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state)"
        " VALUES ('run-1', 'o/r', 1, 'h', 'b', 'REPAIRING')"
    )
    conn.commit()
    return conn


def _paid(conn: Conn, attempt: str, request_id: str, usd: float) -> None:
    turn = Turn("end_turn", [], usage=Usage(10, 5), model="claude-sonnet-5-5")
    record_usage(conn, call_key=KEY, request_id=request_id, run_id="run-1", turn=turn, usd=usd, pricing_version="p")
    ci.settle(conn, call_key=KEY, attempt=attempt)
    conn.commit()


def test_a_settled_call_counts_once(run: Conn) -> None:
    ci.open_intent(run, call_key=KEY, run_id="run-1", usd=0.5)
    ci.begin_attempt(run, call_key=KEY, run_id="run-1", attempt="a", usd=0.0)
    assert run_spent_usd(run, "run-1") == pytest.approx(0.5)  # in flight: its worst case
    _paid(run, "a", "req_a", 0.1)
    assert run_spent_usd(run, "run-1") == pytest.approx(0.1)  # the usage row instead
    assert spent_since(run, 3600) == pytest.approx(0.1)
    assert ci.orphaned_calls(run, "run-1") == 0


def test_a_killed_attempt_stays_on_both_caps(run: Conn) -> None:
    ci.open_intent(run, call_key=KEY, run_id="run-1", usd=0.5)
    ci.begin_attempt(run, call_key=KEY, run_id="run-1", attempt="a", usd=0.0)  # paid, then killed: no row
    ci.begin_attempt(run, call_key=KEY, run_id="run-1", attempt="b", usd=0.0)  # the replay
    ci.begin_attempt(run, call_key=KEY, run_id="run-1", attempt="b", usd=0.0)  # a retried block: same token
    _paid(run, "b", "req_b", 0.1)
    assert ci.orphaned_calls(run, "run-1") == 1
    assert run_spent_usd(run, "run-1") == pytest.approx(0.6)
    assert spent_since(run, 3600) == pytest.approx(0.6)
    got = spend.reserve(run, call_key="run-1:1:2", run_id="run-1", usd=0.5, caps=(Cap("all", 1.0),))
    assert not got.allowed  # the daily cap sees it too
    assert got.seen == pytest.approx(0.6)


def test_a_replay_after_the_row_was_written_is_not_an_orphan(run: Conn) -> None:
    ci.open_intent(run, call_key=KEY, run_id="run-1", usd=0.5)
    ci.begin_attempt(run, call_key=KEY, run_id="run-1", attempt="a", usd=0.0)
    _paid(run, "a", "req_a", 0.1)  # row written, step not recorded: the replay calls again
    ci.begin_attempt(run, call_key=KEY, run_id="run-1", attempt="b", usd=0.0)
    _paid(run, "b", "req_b", 0.1)
    assert ci.orphaned_calls(run, "run-1") == 0
    assert run_spent_usd(run, "run-1") == pytest.approx(0.2)


def test_a_failed_call_is_released_and_the_intent_takes_over_the_reservation(run: Conn) -> None:
    spend.reserve(run, call_key=KEY, run_id="run-1", usd=0.5, caps=(Cap("all", 10.0),))
    ci.open_intent(run, call_key=KEY, run_id="run-1", usd=0.5)
    assert run.execute("SELECT count(*) FROM spend_reservations").fetchone() == (0,)  # held once, by the intent
    assert spent_since(run, 3600) == pytest.approx(0.5)  # an open intent holds room
    ci.begin_attempt(run, call_key=KEY, run_id="run-1", attempt="a", usd=0.0)
    ci.release(run, call_key=KEY, attempt="a")  # the call raised: unpaid
    run.commit()
    assert run_spent_usd(run, "run-1") == 0.0
    ci.begin_attempt(run, call_key=KEY, run_id="run-1", attempt="b", usd=0.0)  # the retry
    assert ci.orphaned_calls(run, "run-1") == 0
