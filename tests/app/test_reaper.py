"""The drainer's reaper: dead workflows, a bad row in the middle of a pass, and PRs left without a successor."""

import pytest

from ddra.app.drainer import SUCCESSOR_GRACE_S, Drainer
from ddra.core.states import IllegalTransitionError, State
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows import run_endings
from tests.app.test_service import StubEngine, _db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"


def _run(conn: Conn, pr: int, head: str, *, superseded_ago_s: float | None = None) -> runs.Run:
    run = runs.create(conn, repo=REPO, pr_number=pr, head_sha=head, base_sha="b")
    assert run is not None
    if superseded_ago_s is not None:
        runs.transition(conn, run.run_id, State.SUPERSEDED, reason="head_moved")
        conn.execute(
            "UPDATE repair_runs SET updated_at = now() - make_interval(secs => %s) WHERE run_id = %s",
            (superseded_ago_s, run.run_id),
        )
    conn.commit()
    return run


def _state(conn: Conn, run_id: str) -> State:
    run = runs.get(conn, run_id)
    conn.commit()
    assert run is not None
    return run.state


def test_one_bad_row_does_not_stop_the_pass(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    first, second = _run(conn, 11, "a1"), _run(conn, 12, "b1")
    engine = StubEngine(statuses={first.run_id: "ERROR", second.run_id: "CANCELLED"})
    real = run_endings.end_after_error

    def racy(c: Conn, run_id: str, reason: str, detail: str) -> tuple[State, str] | None:
        if run_id == first.run_id:
            raise IllegalTransitionError("ended between the read and the write")
        return real(c, run_id, reason, detail)

    monkeypatch.setattr(run_endings, "end_after_error", racy)
    cleaned: list[str] = []
    Drainer(_db_url(conn), engine, cleanup=cleaned.append).resume_active()
    assert _state(conn, first.run_id) is State.RECEIVED
    assert _state(conn, second.run_id) is State.FAILED  # committed on its own
    assert cleaned == [second.run_id]


def test_any_error_on_one_row_does_not_stop_the_pass(conn: Conn) -> None:
    """F8: not only IllegalTransitionError: a DBOS error starting one run leaves the later rows handled."""
    first, second = _run(conn, 13, "c1"), _run(conn, 14, "d1")

    class Flaky(StubEngine):
        def start(self, run_id: str) -> None:
            if run_id == first.run_id:
                raise RuntimeError("conflicting workflow")
            super().start(run_id)

    engine = Flaky()
    assert Drainer(_db_url(conn), engine).resume_active() == 1
    assert engine.started == [second.run_id]


def test_a_superseded_pr_without_a_successor_gets_one(conn: Conn) -> None:
    orphan = _run(conn, 21, "o1", superseded_ago_s=SUCCESSOR_GRACE_S + 60)
    calls: list[tuple[str, int, str]] = []

    def successor(repo: str, pr: int, ended: str) -> str | None:
        calls.append((repo, pr, ended))
        return "ddra:v1:acme/widget:21:o2"

    engine = StubEngine()
    assert Drainer(_db_url(conn), engine, successor=successor).resume_active() == 1
    assert calls == [(REPO, 21, orphan.run_id)]
    assert engine.started == ["ddra:v1:acme/widget:21:o2"]


def test_settled_recent_or_replaced_supersedes_are_left_alone(conn: Conn) -> None:
    settled = _run(conn, 31, "s1", superseded_ago_s=SUCCESSOR_GRACE_S + 60)
    runs.record_successor(conn, settled.run_id, None)
    conn.commit()
    _run(conn, 32, "r1", superseded_ago_s=1.0)  # its own workflow may still be creating the successor
    _run(conn, 33, "x1", superseded_ago_s=SUCCESSOR_GRACE_S + 60)
    _run(conn, 33, "x2")  # a newer run already exists for this PR
    calls: list[str] = []

    def successor(repo: str, pr: int, ended: str) -> str | None:
        calls.append(ended)
        return None

    Drainer(_db_url(conn), StubEngine(), successor=successor).resume_active()
    assert calls == []


def test_a_failing_successor_lookup_is_retried_next_pass(conn: Conn) -> None:
    _run(conn, 41, "f1", superseded_ago_s=SUCCESSOR_GRACE_S + 60)
    attempts: list[int] = []

    def flaky(repo: str, pr: int, ended: str) -> str | None:
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("GitHub down")
        return "ddra:v1:acme/widget:41:f2"

    engine = StubEngine()
    drainer = Drainer(_db_url(conn), engine, successor=flaky)
    assert drainer.resume_active() == 0
    assert drainer.resume_active() == 1
    assert engine.started == ["ddra:v1:acme/widget:41:f2"]
