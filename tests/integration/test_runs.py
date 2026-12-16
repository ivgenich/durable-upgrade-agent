import pytest

from ddra.core.states import IllegalTransitionError, State
from ddra.storage import runs
from ddra.storage.db import Conn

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


def test_the_instance_id_is_kept_by_the_row_and_new_for_a_new_row(conn: Conn) -> None:
    """A crash and resume read the same row, so the same instance id. A fresh database (here: the row deleted and
    created again) gives the same deterministic run id but a new instance id: the proposal marker names it, so an
    earlier run's proposal and its approvals are never taken as this run's (live 2026-12-16, ddra-scratch#2)."""
    run = runs.create(conn, repo="o/r", pr_number=1, head_sha="h1", base_sha="b")
    assert run is not None
    before = runs.instance_id(conn, run.run_id)
    assert runs.instance_id(conn, run.run_id) == before
    assert len(before) == 32
    assert before.isalnum()
    conn.execute("DELETE FROM audit_events WHERE run_id = %s", (run.run_id,))
    conn.execute("DELETE FROM repair_runs WHERE run_id = %s", (run.run_id,))
    again = runs.create(conn, repo="o/r", pr_number=1, head_sha="h1", base_sha="b")
    assert again is not None
    assert again.run_id == run.run_id
    assert runs.instance_id(conn, again.run_id) != before
    with pytest.raises(KeyError):
        runs.instance_id(conn, "ddra:v1:o/r:9:none")
