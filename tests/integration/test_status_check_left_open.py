"""The status check: a check GitHub would not let us close is tried again slowly, and the proposal lookup is not
repeated for nothing. The world is test_status_check.py's: Postgres and the fake GitHub."""

import json
import logging

import pytest

from ddra.core.states import State
from ddra.status_check import records, view
from ddra.status_check.backoff import MAX_REFUSALS, SLOW_RETRY_S
from ddra.status_check.reconciler import Reconciler
from ddra.storage import runs
from ddra.storage.db import Conn
from tests.fakes import FakeGitHub
from tests.integration.test_status_check import TO_APPROVAL, World

pytestmark = pytest.mark.integration


@pytest.fixture
def world(conn: Conn) -> World:
    return World(conn, FakeGitHub())


def _passes(world: World, r: Reconciler, n: int, step_s: float = 60.0) -> None:
    for _ in range(n):
        r.run_once()
        world.now += step_s


def _refuse(world: World, status: int = 404) -> None:
    world.fake.faults.fail_before_apply("rest.*", status=status, times=None)


def _events(world: World) -> list[dict[str, object]]:
    rows = world.conn.execute("SELECT data FROM audit_events WHERE kind = 'status_check' ORDER BY id").fetchall()
    world.conn.commit()
    return [dict(r[0]) for r in rows if isinstance(r[0], dict)]


def _ended_and_refused(world: World, status: int = 404) -> tuple[runs.Run, Reconciler]:
    """The run's check is open on GitHub, the run ends, and GitHub refuses every try to close it."""
    run = world.run()
    r = world.reconciler()
    world.move(run, State.PREFLIGHT)
    r.run_once()
    world.move(run, State.CANCELLED, reason="pr_closed")
    _refuse(world, status)
    _passes(world, r, 30)
    return run, r


@pytest.mark.parametrize("status", [403, 404, 410, 422])
def test_an_ended_runs_check_is_closed_once_github_accepts_again(world: World, status: int) -> None:
    run, r = _ended_and_refused(world, status)
    assert world.shown(run.initial_head_sha)[0] == "in_progress"
    world.fake.faults.clear()
    world.now += SLOW_RETRY_S
    r.run_once()
    assert world.shown(run.initial_head_sha) == ("completed", "neutral", view.TITLES[State.CANCELLED])
    assert _events(world)[-1]["final"] is True
    before = world.requests()
    _passes(world, r, 3, SLOW_RETRY_S)
    world.reconciler().run_once()
    assert world.requests() == before  # done: not looked at again


def test_the_slow_tries_are_cheap_and_silent(world: World, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    _, r = _ended_and_refused(world)
    assert len([m for m in caplog.messages if "tried again every hour" in m]) == 1
    said, events, before = len(caplog.messages), len(_events(world)), world.requests()
    _passes(world, r, 24 * 60)  # a day of passes, one a minute
    assert 23 <= world.requests() - before <= 25
    assert len(caplog.messages) == said
    assert len(_events(world)) == events


def test_a_restart_goes_on_trying_and_makes_no_second_check(world: World) -> None:
    run, _ = _ended_and_refused(world)
    again = world.reconciler()
    before = world.requests()
    again.run_once()  # nothing in memory: one try at once
    again.run_once()
    assert world.requests() == before + 1
    world.fake.faults.clear()
    world.reconciler().run_once()
    assert world.shown(run.initial_head_sha)[0] == "completed"  # `shown` also says there is one check


def test_a_lost_answer_to_the_slow_close_makes_no_second_check(world: World) -> None:
    run, r = _ended_and_refused(world)
    world.fake.faults.clear()
    world.fake.faults.drop_response_after_apply("rest.update_check_run")
    world.now += SLOW_RETRY_S
    r.run_once()
    world.now += SLOW_RETRY_S
    r.run_once()
    assert world.shown(run.initial_head_sha)[0] == "completed"
    assert _events(world)[-1]["final"] is True


def test_a_check_deleted_meanwhile_is_not_made_again(world: World) -> None:
    run, r = _ended_and_refused(world)
    world.fake.repo().check_runs[run.initial_head_sha].clear()
    world.fake.faults.clear()
    world.now += SLOW_RETRY_S
    r.run_once()
    assert world.checks(run.initial_head_sha) == []
    assert records.due(world.conn) == []


def test_it_is_given_up_after_seven_days(world: World) -> None:
    _, r = _ended_and_refused(world)
    world.conn.execute("UPDATE repair_runs SET updated_at = now() - interval '8 days'")
    world.conn.commit()
    before = world.requests()
    world.now += SLOW_RETRY_S
    r.run_once()
    assert world.requests() == before


def test_a_refused_check_that_was_never_there_is_final(world: World) -> None:
    run = world.run()
    world.move(run, State.CANCELLED, reason="pr_closed")
    del world.fake.repo().commits[run.initial_head_sha]  # POST answers 422
    r = world.reconciler()
    _passes(world, r, 30)
    assert _events(world)[-1]["final"] is True
    assert records.due(world.conn) == []


def test_the_old_heads_check_is_closed_later_and_holds_back_no_news(world: World) -> None:
    run = world.run()
    r = world.reconciler()
    world.move(run, *TO_APPROVAL)
    world.proposals[run.run_id] = 11
    r.run_once()
    world.move(run, State.PUBLISHING)
    ours = world.push(run)
    world.move(run, State.AWAITING_CI)
    world.fake.faults.fail_before_apply("rest.*", status=404, times=MAX_REFUSALS)
    _passes(world, r, 20)
    assert world.shown(run.initial_head_sha)[0] == "in_progress"
    assert world.shown(ours)[2] == view.TITLES[State.AWAITING_CI]
    world.move(run, State.NEEDS_HUMAN, reason="ci_failed")
    r.run_once()
    assert world.shown(ours)[0] == "completed"
    assert _events(world)[-1]["final"] is False  # the old head's check is still open
    world.now += SLOW_RETRY_S
    r.run_once()
    assert world.shown(run.initial_head_sha) == ("completed", "neutral", view.MOVED_TITLE)
    assert _events(world)[-1]["final"] is True
    assert records.due(world.conn) == []


def test_runs_with_news_go_before_the_slow_tries(world: World) -> None:
    for n in (1, 2, 3):
        world.move(run := world.run(n), State.PREFLIGHT)
        world.reconciler().run_once()
        world.move(run, State.CANCELLED, reason="pr_closed")
    _refuse(world)
    _passes(world, world.reconciler(), 30)
    world.fake.faults.clear()
    fresh = world.run(4)
    world.reconciler().run_once()  # a restart: all three slow tries are ready too, and a pass takes three runs
    assert world.shown(fresh.initial_head_sha)[0] == "queued"


def test_the_records_of_v0_5_0_are_read(world: World) -> None:
    """Its events have no field this version misses. A final one stays final; a refused `moved` close is taken up."""
    ended, active = world.run(7), world.run(8)
    r = world.reconciler()
    r.run_once()
    world.move(ended, State.CANCELLED, reason="pr_closed")
    world.move(active, *TO_APPROVAL, State.PUBLISHING)
    world.push(active)
    pr_url = "https://github.com/acme/widget/pull/8"
    for run, key, final in ((ended, "k", True), (active, view.moved(pr_url).key, False)):
        data = {"sha": run.initial_head_sha, "key": key, "check_id": None, "completed": True, "proposal": None}
        data |= {"title": "t", "final": final, "refused": True}
        world.conn.execute(
            "INSERT INTO audit_events (run_id, kind, data) VALUES (%s, 'status_check', %s)",
            (run.run_id, json.dumps(data)),
        )
    world.conn.commit()
    r.run_once()
    assert world.shown(ended.initial_head_sha)[0] == "queued"
    assert world.shown(active.initial_head_sha)[:2] == ("completed", "neutral")


def _count_lookups(world: World, r: Reconciler) -> list[str]:
    asked: list[str] = []

    def lookup(run_id: str) -> int | None:
        asked.append(run_id)
        return world.proposals.get(run_id)

    r.proposal_id = lookup
    return asked


def test_a_run_without_a_proposal_is_looked_up_once_per_state(world: World) -> None:
    """The auto route: no proposal is ever posted."""
    run = world.run()
    r = world.reconciler()
    asked = _count_lookups(world, r)
    world.move(run, State.PREFLIGHT, State.REPAIRING, State.VERIFYING, State.PUBLISHING)
    _passes(world, r, 20, 15.0)
    assert len(asked) == 1
    world.push(run)
    world.move(run, State.AWAITING_CI)
    _passes(world, r, 20, 15.0)
    assert len(asked) == 2


def test_a_proposal_posted_after_a_miss_is_still_found(world: World) -> None:
    run = world.run()
    r = world.reconciler()
    asked = _count_lookups(world, r)
    world.move(run, *TO_APPROVAL)
    _passes(world, r, 3, 15.0)
    world.proposals[run.run_id] = 11
    r.run_once()
    (check,) = world.checks(run.initial_head_sha)
    assert str(check.details_url).endswith("#issuecomment-11")
    _passes(world, r, 5, 15.0)
    assert len(asked) == 4  # found: the record has it from now on
