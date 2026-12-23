"""`ddra-admin runs retry` and the per-head limits: a PR whose head moved back to one that already had a run gets no
new run, and runs an outage ended do not use up a head's MAX_RUNS_PER_HEAD."""

import pytest

from ddra.core.states import State
from ddra.storage import runs
from ddra.storage.db import Conn
from tests.integration.test_runs_retry import REPO, Fake, _failed, _go, _pull

pytestmark = pytest.mark.integration


def _ended(conn: Conn, head: str, state: State, reason: str) -> str:
    run = runs.create(conn, repo=REPO, pr_number=1, head_sha=head, base_sha="b")
    assert run is not None
    runs.transition(conn, run.run_id, state, reason=reason)
    conn.commit()
    return run.run_id


def test_a_head_moved_back_to_one_that_had_a_run_is_skipped(conn: Conn) -> None:
    """h0's run was rejected by a person; the PR moved to h1, whose run an outage ended; then the branch was
    force-pushed back to h0. No new paid run for h0."""
    _ended(conn, "h0", State.NEEDS_HUMAN, "rejected")
    _failed(conn, 1, head="h1")
    fake = Fake()
    fake.pulls[1] = _pull(1, "h0")
    [line] = _go(conn, fake, apply=True)
    assert line.new_run is None
    assert line.skip == "the PR's head moved to one that already had a run"


def test_the_failed_head_itself_is_still_retried(conn: Conn) -> None:
    _failed(conn, 1, head="h1")
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1")
    [line] = _go(conn, fake, apply=True)
    assert line.new_run == runs.run_id_for(REPO, 1, "h1", 1)


def test_outage_failures_do_not_use_up_the_heads_limit(conn: Conn) -> None:
    """The original and two outage retries all ended docker_unavailable: a third retry is still made."""
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1")
    _failed(conn, 1, head="h1")
    for _ in range(3):
        *_, line = _go(conn, fake, apply=True)
        assert line.new_run is not None, line.skip
        runs.transition(conn, line.new_run, State.FAILED, reason="docker_unavailable")
        conn.commit()


def test_other_endings_still_use_up_the_heads_limit(conn: Conn) -> None:
    for reason in ("internal_error:boom", "workflow_max_recovery_attempts_exceeded"):
        _ended(conn, "h1", State.FAILED, reason)
    _ended(conn, "h1", State.NEEDS_HUMAN, "rejected")
    _failed(conn, 1, head="h1")
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1")
    [line] = _go(conn, fake, apply=True)
    assert line.skip == "its head already had 3 runs (limit 3; outage endings not counted)"


def test_a_refused_model_does_not_use_up_the_heads_limit(conn: Conn) -> None:
    fake = Fake()
    fake.pulls[1] = _pull(1, "h1")
    runs_made = _failed(conn, 1, "model_refused", head="h1")
    for _ in range(3):
        *_, line = _go(conn, fake, apply=True)
        assert line.new_run is not None, line.skip
        assert line.new_run != runs_made
        runs.transition(conn, line.new_run, State.FAILED, reason="model_refused")
        conn.commit()
