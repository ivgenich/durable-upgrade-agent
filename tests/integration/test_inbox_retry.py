"""Inbox retries and upkeep: a failing delivery never blocks the queue, is retried with a cap, then marked dead with an
audit event; a dead worker's claim is taken over after its lease; processed rows are deleted after retention."""

from typing import Any

import pytest

from ddra.github import event_router
from ddra.storage import inbox, inbox_processor, runs
from ddra.storage.db import Conn
from ddra.storage.inbox_processor import drain
from ddra.storage.inbox_sweep import DEAD_AUDIT, sweep
from tests.integration.test_inbox_processor import _pr

pytestmark = pytest.mark.integration


def _poison(monkeypatch: pytest.MonkeyPatch, bad_delivery_head: str) -> None:
    real = event_router.route

    def route(event: str, payload: dict[str, Any], **kw: Any) -> event_router.Decision:
        if payload.get("pull_request", {}).get("head", {}).get("sha") == bad_delivery_head:
            raise ValueError("cannot route this one")
        return real(event, payload, **kw)

    monkeypatch.setattr(inbox_processor, "route", route)


def _row(conn: Conn, delivery_id: str) -> tuple[Any, ...]:
    row = conn.execute(
        "SELECT attempts, processed_at IS NOT NULL, dead_at IS NOT NULL, last_error FROM webhook_inbox"
        " WHERE delivery_id = %s",
        (delivery_id,),
    ).fetchone()
    conn.commit()
    assert row is not None
    return tuple(row)


def _expire_leases(conn: Conn) -> None:
    conn.execute("UPDATE webhook_inbox SET claimed_at = now() - interval '1 hour' WHERE claimed_at IS NOT NULL")
    conn.commit()


def test_a_failing_delivery_does_not_block_the_next_one(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    _poison(monkeypatch, "bad")
    bad = _pr("opened", head="bad")
    inbox.store(conn, delivery_id="d-bad", event="pull_request", payload=bad)
    good = _pr("opened", head="h1")
    good["pull_request"]["number"] = 4
    inbox.store(conn, delivery_id="d-good", event="pull_request", payload=good)
    started: list[str] = []
    done = drain(conn, started.append, lambda _r: None)
    assert [(d.delivery_id, d.action) for d in done] == [("d-bad", "failed"), ("d-good", "start_run")]
    assert started == ["ddra:v1:o/r:4:h1"]
    attempts, processed, dead, error = _row(conn, "d-bad")
    assert (attempts, processed, dead) == (1, False, False)
    assert "cannot route this one" in error
    assert drain(conn, started.append, lambda _r: None) == []  # its lease is the back-off: not retried at once


def test_retried_up_to_the_cap_then_dead_with_an_audit_event(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    _poison(monkeypatch, "bad")
    inbox.store(conn, delivery_id="d-bad", event="pull_request", payload=_pr("opened", head="bad"))
    for _ in range(3):
        assert [d.action for d in drain(conn, lambda _r: None, lambda _r: None, max_attempts=3)] == ["failed"]
        _expire_leases(conn)
    assert drain(conn, lambda _r: None, lambda _r: None, max_attempts=3) == []  # out of attempts: never claimed
    swept = sweep(conn, max_attempts=3)
    assert swept.dead == ["d-bad"]
    assert _row(conn, "d-bad")[:3] == (3, True, True)
    audit = conn.execute("SELECT run_id, data FROM audit_events WHERE kind = %s", (DEAD_AUDIT,)).fetchall()
    assert len(audit) == 1
    assert audit[0][0] is None
    data = audit[0][1]
    assert isinstance(data, dict)
    assert (data["delivery_id"], data["attempts"]) == ("d-bad", 3)
    assert sweep(conn, max_attempts=3).dead == []  # audited once


def test_a_dead_workers_claim_is_taken_over_after_the_lease(conn: Conn) -> None:
    inbox.store(conn, delivery_id="d-1", event="pull_request", payload=_pr("opened"))
    # A worker claimed it (attempt counted, lease taken) and died before handling it.
    conn.execute("UPDATE webhook_inbox SET attempts = 1, claimed_at = now() WHERE delivery_id = 'd-1'")
    conn.commit()
    started: list[str] = []
    assert drain(conn, started.append, lambda _r: None) == []  # its lease is still live
    _expire_leases(conn)
    assert [d.action for d in drain(conn, started.append, lambda _r: None)] == ["start_run"]
    assert started == ["ddra:v1:o/r:3:h1"]
    assert _row(conn, "d-1")[:3] == (2, True, False)


def test_processed_rows_past_retention_are_deleted(conn: Conn) -> None:
    for i in range(3):
        inbox.store(conn, delivery_id=f"d-{i}", event="ping", payload={"repository": {"full_name": "o/r"}})
    drain(conn, lambda _r: None, lambda _r: None)
    inbox.store(conn, delivery_id="d-new", event="ping", payload={"repository": {"full_name": "o/r"}})
    conn.execute(
        "UPDATE webhook_inbox SET processed_at = now() - interval '20 days' WHERE delivery_id IN ('d-0', 'd-1')"
    )
    conn.commit()
    assert sweep(conn, retention_days=14).deleted == 2
    left = conn.execute("SELECT delivery_id FROM webhook_inbox ORDER BY delivery_id").fetchall()
    assert [r[0] for r in left] == ["d-2", "d-new"]  # recent and unprocessed rows stay


def test_a_wake_that_fails_stops_nothing_and_is_tried_again(conn: Conn) -> None:
    woken: list[str] = []
    broken = True

    def wake(run_id: str) -> None:
        if broken and ":3:" in run_id:
            raise RuntimeError("DBOS cannot send")
        woken.append(run_id)

    ids = []
    for n in (3, 4):
        run = runs.create(conn, repo="o/r", pr_number=n, head_sha=f"h{n}", base_sha="b")
        assert run is not None
        ids.append(run.run_id)
    conn.commit()
    # A payload with neither PR nor head wakes every run of the repo: the run after the failing one is woken too.
    inbox.store(conn, delivery_id="d-ci", event="check_suite", payload=_suite())
    other = _pr("synchronize", head="h4-new")
    other["pull_request"]["number"] = 4
    inbox.store(conn, delivery_id="d-next", event="pull_request", payload=other)
    done = drain(conn, lambda _r: None, wake)
    assert [(d.delivery_id, d.action) for d in done] == [("d-ci", inbox_processor.WAKE_FAILED), ("d-next", "wake_run")]
    assert woken == [ids[1], ids[1]]
    assert _row(conn, "d-ci") == (1, False, False, "wake failed")

    broken = False
    _expire_leases(conn)
    assert [d.action for d in drain(conn, lambda _r: None, wake)] == ["wake_run"]
    assert ids[0] in woken
    assert _row(conn, "d-ci")[1] is True


@pytest.mark.parametrize("ended", [True, False])
def test_a_retried_wake_never_starts_a_run(conn: Conn, ended: bool) -> None:
    """The person rejected the proposal between the failed wake and its retry: the `reopened` delivery must not buy a
    second run for the same head."""
    run = runs.create(conn, repo="o/r", pr_number=3, head_sha="h1", base_sha="b")
    assert run is not None
    conn.commit()
    payload = _pr("reopened", head="h1")
    payload["pull_request"]["updated_at"] = "2099-01-01T00:00:00Z"  # newer than the run, as reopen_guard asks
    inbox.store(conn, delivery_id="d-re", event="pull_request", payload=payload)

    def broken(_run_id: str) -> None:
        raise RuntimeError("DBOS cannot send")

    started: list[str] = []
    assert [d.action for d in drain(conn, started.append, broken)] == [inbox_processor.WAKE_FAILED]
    if ended:
        conn.execute("UPDATE repair_runs SET state = 'NEEDS_HUMAN', terminal = true WHERE run_id = %s", (run.run_id,))
        conn.commit()
    _expire_leases(conn)
    woken: list[str] = []
    assert [d.action for d in drain(conn, started.append, woken.append)] == ["ignore" if ended else "wake_run"]
    assert (started, woken) == ([], [] if ended else [run.run_id])


def test_a_wake_that_never_works_ends_as_a_dead_delivery(conn: Conn) -> None:
    def wake(_run_id: str) -> None:
        raise RuntimeError("DBOS cannot send")

    assert runs.create(conn, repo="o/r", pr_number=3, head_sha="h3", base_sha="b") is not None
    conn.commit()
    inbox.store(conn, delivery_id="d-ci", event="check_suite", payload=_suite())
    for _ in range(inbox_processor.MAX_ATTEMPTS + 2):
        drain(conn, lambda _r: None, wake)
        _expire_leases(conn)
    assert sweep(conn).dead == ["d-ci"]


def _suite() -> dict[str, Any]:
    return {"action": "completed", "repository": {"full_name": "o/r"}, "check_suite": {}}
