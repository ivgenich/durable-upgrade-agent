"""The active-run limit (storage/admission.py, app/drainer.py): runs made from the inbox wait, the oldest start while
fewer than the limit do work, and a run waiting for approval or ended holds no place."""

import pytest

from ddra.app.drainer import Drainer
from ddra.core.states import State
from ddra.storage import admission, inbox, runs
from ddra.storage.db import Conn
from tests.app.test_service import StubEngine, _db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"


def _waiting(conn: Conn, pr: int, repo: str = REPO) -> str:
    run = runs.create(conn, repo=repo, pr_number=pr, head_sha=f"h{pr}", base_sha="b", waiting=True)
    assert run is not None
    conn.commit()
    return run.run_id


def _opened(conn: Conn, pr: int) -> None:
    payload = {
        "action": "opened",
        "repository": {"full_name": REPO},
        "pull_request": {
            "number": pr,
            "head": {"sha": f"h{pr}", "ref": f"dependabot/npm_and_yarn/x-{pr}", "repo": {"full_name": REPO}},
            "base": {"sha": "b", "ref": "main"},
            "user": {"login": "dependabot[bot]", "type": "Bot"},
            "updated_at": "2026-12-20T10:00:00Z",
        },
    }
    assert inbox.store(conn, delivery_id=f"d{pr}", event="pull_request", payload=payload)
    conn.commit()


def test_the_oldest_waiting_runs_are_admitted_up_to_the_limit(conn: Conn) -> None:
    ids = [_waiting(conn, pr) for pr in range(1, 6)]
    assert admission.admit(conn, 2) == ids[:2]
    assert admission.admit(conn, 2) == []  # both still do work
    assert admission.working(conn) == 2
    assert [r for r, _ in admission.waiting(conn)] == ids[2:]


def test_a_run_waiting_for_approval_or_ended_frees_its_place(conn: Conn) -> None:
    ids = [_waiting(conn, pr) for pr in range(1, 6)]
    admission.admit(conn, 2)
    for state in (State.PREFLIGHT, State.REPAIRING, State.VERIFYING, State.AWAITING_APPROVAL):
        runs.transition(conn, ids[0], state)
    conn.commit()
    assert admission.admit(conn, 2) == [ids[2]]
    runs.transition(conn, ids[1], State.FAILED, reason="internal_error:X")
    conn.commit()
    assert admission.admit(conn, 2) == [ids[3]]


def test_no_limit_admits_every_waiting_run(conn: Conn) -> None:
    ids = [_waiting(conn, pr) for pr in range(1, 4)]
    assert admission.admit(conn, None) == ids


def test_a_run_of_a_repo_off_the_list_stays_waiting_and_takes_no_place(conn: Conn) -> None:
    off = _waiting(conn, 1, "old/repo")
    on = [_waiting(conn, pr) for pr in (2, 3)]
    assert admission.admit(conn, 2, lambda repo: repo == REPO) == on
    assert admission.is_waiting(conn, off)


def test_runs_made_any_other_way_do_not_wait(conn: Conn) -> None:
    run = runs.create(conn, repo=REPO, pr_number=9, head_sha="h9", base_sha="b")
    assert run is not None
    assert not admission.is_waiting(conn, run.run_id)
    assert admission.working(conn) == 1  # a successor or a ddra-live run counts against the limit


def test_the_drainer_starts_deliveries_in_arrival_order_under_the_limit(conn: Conn) -> None:
    for pr in range(1, 6):
        _opened(conn, pr)
    engine = StubEngine()
    drainer = Drainer(_db_url(conn), engine, max_active=2)
    done = drainer.run_once()
    assert [d.action for d in done] == ["start_run"] * 5
    made = [runs.run_id_for(REPO, pr, f"h{pr}") for pr in range(1, 6)]
    assert engine.started == made[:2]
    assert drainer.resume_active() == 2  # attaches to the two started; the waiting three stay waiting
    assert engine.started == made[:2] + made[:2]
    runs.transition(conn, made[0], State.CANCELLED, reason="pr_closed")
    conn.commit()
    drainer.run_once()
    assert engine.started[-1] == made[2]
    assert [r for r, _ in admission.waiting(conn)] == made[3:]


def test_a_never_started_run_of_a_repo_taken_off_the_list_holds_no_place(conn: Conn) -> None:
    """Admitted, then a crash before its start, then its repo left the list: the resume pass puts it back to
    waiting, so it does not count as doing work, and it starts once the repo is listed again."""
    off = _waiting(conn, 1, "old/repo")
    nxt = _waiting(conn, 2)
    assert admission.admit(conn, 1) == [off]  # the start never happened (a crash)
    engine = StubEngine()
    Drainer(_db_url(conn), engine, max_active=1, allowed=lambda repo: repo == REPO).resume_active()
    assert admission.is_waiting(conn, off)
    assert engine.started == [nxt]  # its place went to the next run
    conn.commit()
    listed = StubEngine(statuses={nxt: "PENDING"})
    runs.transition(conn, nxt, State.CANCELLED, reason="pr_closed")
    conn.commit()
    Drainer(_db_url(conn), listed, max_active=1).resume_active()
    assert listed.started == [off]


def test_an_admitted_run_whose_start_failed_is_started_by_the_resume_pass(conn: Conn) -> None:
    """A crash (or a failed start) between the admission's commit and the start: the run is not waiting and has no
    workflow, so the resume pass starts it, and the admission does not admit a second one in its place."""
    ids = [_waiting(conn, pr) for pr in range(1, 4)]

    class Failing(StubEngine):
        def start(self, run_id: str) -> None:
            raise RuntimeError("DBOS refused")

    assert Drainer(_db_url(conn), Failing(), max_active=1).run_once() == []
    engine = StubEngine()
    Drainer(_db_url(conn), engine, max_active=1).resume_active()
    assert engine.started == [ids[0]]
    assert [r for r, _ in admission.waiting(conn)] == ids[1:]


def test_ddra_live_taking_a_waiting_run_makes_it_count_as_work(conn: Conn) -> None:
    run_id = _waiting(conn, 1)
    for state in (State.PREFLIGHT, State.REPAIRING):
        runs.transition(conn, run_id, state)
    conn.commit()
    assert admission.working(conn) == 0  # waiting: not counted, though its state is a work state
    assert admission.take(conn, run_id)
    assert admission.working(conn) == 1
    assert admission.admit(conn, 5) == []  # no longer waiting: never admitted (and started) a second time
    assert not admission.take(conn, run_id)  # a second take changes nothing
    row = conn.execute(
        "SELECT count(*), max(data::text) FROM audit_events WHERE run_id = %s AND kind = 'admitted'", (run_id,)
    ).fetchone()
    assert row is not None
    assert row[0] == 1
    assert '"by": "ddra-live"' in str(row[1])
