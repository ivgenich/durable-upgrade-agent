"""end_after_error locks the run row before it reads the state and the ledger: a ledger write in flight (the publish
step recording its intent) is either seen, and the run hands over to a person, or waits for the ending. The run never
ends FAILED, which frees the PR for a new run, while a commit intent is being written."""

import threading
import time

import psycopg
import pytest

from ddra.core.states import State
from ddra.publish import ledger
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows import run_endings

pytestmark = pytest.mark.integration
REPO = "acme/widget"


def _approved(conn: Conn) -> str:
    run = runs.create(conn, repo=REPO, pr_number=3, head_sha="h1", base_sha="b")
    assert run is not None
    for state in (State.PREFLIGHT, State.REPAIRING, State.VERIFYING, State.AWAITING_APPROVAL):
        runs.transition(conn, run.run_id, state)
    conn.commit()
    return run.run_id


def _intent(conn: Conn, run_id: str) -> None:
    ledger.record_intent(conn, op_key=f"{run_id}:commit", run_id=run_id, repo=REPO, branch="b", parent_sha="h1")


def test_an_ending_waits_for_a_ledger_write_in_flight(conn: Conn, blank_db: str) -> None:
    run_id = _approved(conn)
    with psycopg.connect(blank_db) as writer:
        # The publisher, mid-write: PUBLISHING and its commit intent, not committed yet.
        writer.execute("SELECT 1")  # open the transaction, so the writes below wait for writer.commit()
        runs.transition(writer, run_id, State.PUBLISHING)
        _intent(writer, run_id)
        ended: list[object] = []
        ender = threading.Thread(
            target=lambda: ended.append(run_endings.end_after_error(conn, run_id, "internal_error:X", "boom"))
        )
        ender.start()
        time.sleep(0.5)
        assert ender.is_alive(), f"the ending did not wait for the publisher: {ended}"
        writer.commit()
        ender.join(10)
    conn.commit()
    assert ended == [(State.NEEDS_HUMAN, "internal_error_during_publish")]


def test_a_ledger_write_waits_for_an_ending_that_has_read_the_ledger(
    conn: Conn, blank_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The publisher tries to record its intent right after the ending read an empty ledger: it must wait, or the
    run would end FAILED with a commit intent on record."""
    run_id = _approved(conn)
    real = ledger.for_run
    refused: list[bool] = []

    def for_run_then_a_write(c: Conn, rid: str) -> list[ledger.Entry]:
        entries = real(c, rid)
        with psycopg.connect(blank_db) as writer:
            writer.execute("SET lock_timeout = '300ms'")
            try:
                _intent(writer, rid)
                writer.commit()
                refused.append(False)
            except psycopg.errors.LockNotAvailable:
                writer.rollback()
                refused.append(True)
        return entries

    monkeypatch.setattr(ledger, "for_run", for_run_then_a_write)
    ended = run_endings.end_after_error(conn, run_id, "internal_error:X", "boom")
    conn.commit()
    assert refused == [True], "a ledger write went through while the ending was deciding"
    assert ended == (State.FAILED, "internal_error:X")
    assert real(conn, run_id) == []
    conn.commit()
