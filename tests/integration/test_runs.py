import pytest

from ddra.publish.ledger import Conn
from ddra.storage import runs
from ddra.workflows.states import IllegalTransitionError, State

pytestmark = pytest.mark.integration


def test_create_is_once_per_active_pr(conn: Conn) -> None:
    first = runs.create(conn, repo="o/r", pr_number=1, head_sha="h1", base_sha="b")
    assert first is not None
    assert first.state is State.RECEIVED
    assert runs.create(conn, repo="o/r", pr_number=1, head_sha="h2", base_sha="b") is None


def test_transition_is_checked_idempotent_and_audited(conn: Conn) -> None:
    run = runs.create(conn, repo="o/r", pr_number=1, head_sha="h1", base_sha="b")
    assert run is not None
    runs.transition(conn, run.run_id, State.PREFLIGHT)
    runs.transition(conn, run.run_id, State.PREFLIGHT)  # replayed step: no-op
    with pytest.raises(IllegalTransitionError):
        runs.transition(conn, run.run_id, State.PUBLISHING)
    done = runs.transition(conn, run.run_id, State.NEEDS_HUMAN, reason="lockfile_git_dependency")
    assert (done.state, done.reason_code) == (State.NEEDS_HUMAN, "lockfile_git_dependency")
    events = conn.execute("SELECT count(*) FROM audit_events WHERE run_id = %s", (run.run_id,)).fetchone()
    assert events == (3,)  # created, PREFLIGHT, NEEDS_HUMAN


def test_after_a_terminal_state_a_new_run_can_start(conn: Conn) -> None:
    run = runs.create(conn, repo="o/r", pr_number=1, head_sha="h1", base_sha="b")
    assert run is not None
    runs.transition(conn, run.run_id, State.CANCELLED, reason="pr_closed")
    assert runs.create(conn, repo="o/r", pr_number=1, head_sha="h2", base_sha="b") is not None
