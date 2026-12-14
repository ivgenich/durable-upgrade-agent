"""Run endings after errors, run-id generations, the successor rules and the work-folder check (no DBOS)."""

from pathlib import Path

import pytest

from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.core.states import State
from ddra.github.client import GitHubClient
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows import run_endings, runtime
from ddra.workflows.run_steps import create_successor, needs_work_folders
from tests.fakes import FakeGitHub
from tests.helpers import PRICE_FILE

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parents[2]
REPO = "acme/widget"


def _run(conn: Conn, head: str = "h1", pr: int = 3) -> runs.Run:
    run = runs.create(conn, repo=REPO, pr_number=pr, head_sha=head, base_sha="b")
    assert run is not None
    conn.commit()
    return run


def _walk(conn: Conn, run_id: str, *states: State) -> None:
    for state in states:
        runs.transition(conn, run_id, state)
    conn.commit()


def _state(conn: Conn, run_id: str) -> tuple[State, str | None]:
    run = runs.get(conn, run_id)
    conn.commit()
    assert run is not None
    return run.state, run.reason_code


def test_error_before_any_write_ends_failed(conn: Conn) -> None:
    run = _run(conn)
    ended = run_endings.end_after_error(conn, run.run_id, "internal_error:KeyError", "boom")
    conn.commit()
    assert ended == (State.FAILED, "internal_error:KeyError")
    assert _state(conn, run.run_id) == (State.FAILED, "internal_error:KeyError")


def test_error_after_a_confirmed_push_needs_a_human_with_the_commit(conn: Conn) -> None:
    run = _run(conn)
    _walk(conn, run.run_id, State.PREFLIGHT, State.REPAIRING, State.VERIFYING, State.PUBLISHING, State.AWAITING_CI)
    ledger.record_intent(conn, op_key="k", run_id=run.run_id, repo=REPO, branch="b", parent_sha="h1")
    ledger.set_status(conn, "k", Status.CONFIRMED, result_sha="c2")
    conn.commit()
    ended = run_endings.end_after_error(conn, run.run_id, "internal_error:KeyError", "boom")
    conn.commit()
    assert ended == (State.NEEDS_HUMAN, "internal_error_after_push")
    audit = conn.execute(
        "SELECT data->>'commit' FROM audit_events WHERE run_id = %s AND data->>'to' = 'NEEDS_HUMAN'", (run.run_id,)
    ).fetchone()
    assert audit is not None
    assert audit[0] == "c2"


def test_error_with_an_unclear_publish_never_ends_failed(conn: Conn) -> None:
    run = _run(conn)
    _walk(conn, run.run_id, State.PREFLIGHT, State.REPAIRING, State.VERIFYING, State.PUBLISHING)
    ledger.record_intent(conn, op_key="k", run_id=run.run_id, repo=REPO, branch="b", parent_sha="h1")
    ledger.set_status(conn, "k", Status.UNKNOWN, error="timeout")
    conn.commit()
    run_endings.end_after_error(conn, run.run_id, "internal_error:OperationalError", "db")
    conn.commit()
    assert _state(conn, run.run_id) == (State.NEEDS_HUMAN, "internal_error_during_publish")


def test_an_ended_run_is_left_alone(conn: Conn) -> None:
    run = _run(conn)
    _walk(conn, run.run_id, State.CANCELLED)
    assert run_endings.end_after_error(conn, run.run_id, "x", "y") is None


def test_generation_zero_keeps_the_v1_id_and_a_reused_head_gets_a_new_one(conn: Conn) -> None:
    assert runs.run_id_for(REPO, 3, "h1") == f"ddra:v1:{REPO}:3:h1"
    assert runs.run_id_for(REPO, 3, "h1", 2) == f"ddra:v1:{REPO}:3:h1:g2"
    first = _run(conn)
    assert runs.create(conn, repo=REPO, pr_number=3, head_sha="h1", base_sha="b") is None  # still active
    _walk(conn, first.run_id, State.SUPERSEDED)
    again = _run(conn)  # the branch was force-pushed back to h1, or the PR was reopened
    assert again.run_id == runs.run_id_for(REPO, 3, "h1", 1)


@pytest.fixture
def fake(conn: Conn, tmp_path: Path) -> FakeGitHub:
    gh = FakeGitHub()
    gh.seed_pr(REPO, number=3)
    i = conn.info
    runtime.configure(
        runtime.Runtime(
            MockProvider([]),
            PriceTable.load(PRICE_FILE),
            f"postgresql://{i.user}:{i.password}@{i.host}:{i.port}/{i.dbname}",
            github=lambda _repo: GitHubClient(gh.client()),
            work_dir=tmp_path / "runs",
        )
    )
    return gh


def _superseded_run(conn: Conn, head: str) -> runs.Run:
    run = _run(conn, head)
    _walk(conn, run.run_id, State.SUPERSEDED)
    return run


def _settled(conn: Conn, run_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM audit_events WHERE run_id = %s AND kind = %s", (run_id, runs.SUCCESSOR_AUDIT)
    ).fetchone()
    conn.commit()
    return row is not None


def test_no_successor_while_github_still_shows_the_ended_runs_head(conn: Conn, fake: FakeGitHub) -> None:
    ended = _superseded_run(conn, fake.repo(REPO).pulls[3].head_sha)
    assert create_successor(REPO, 3, ended.run_id) is None
    assert not _settled(conn, ended.run_id)  # the reaper looks again later


def test_no_successor_when_the_head_is_our_own_commit(conn: Conn, fake: FakeGitHub) -> None:
    head = fake.repo(REPO).pulls[3].head_sha
    ended = _superseded_run(conn, "h-old")
    ledger.record_intent(conn, op_key="k", run_id=ended.run_id, repo=REPO, branch="b", parent_sha="h-old")
    ledger.set_status(conn, "k", Status.CONFIRMED, result_sha=head)
    conn.commit()
    assert create_successor(REPO, 3, ended.run_id) is None


def test_successor_for_a_head_that_came_back_gets_a_new_generation(conn: Conn, fake: FakeGitHub) -> None:
    head = fake.repo(REPO).pulls[3].head_sha
    _superseded_run(conn, head)  # an earlier run on this very head
    ended = _superseded_run(conn, "h-between")  # then the head moved away, and was force-pushed back
    successor = create_successor(REPO, 3, ended.run_id)
    assert successor == runs.run_id_for(REPO, 3, head, 1)
    assert _settled(conn, ended.run_id)


def test_work_folders_are_skipped_once_past_approval(conn: Conn, fake: FakeGitHub) -> None:
    run = _run(conn)
    assert needs_work_folders(run.run_id)
    _walk(conn, run.run_id, State.PREFLIGHT, State.REPAIRING, State.VERIFYING, State.AWAITING_APPROVAL)
    assert needs_work_folders(run.run_id)  # the proposal diff still reads the head tree
    _walk(conn, run.run_id, State.PUBLISHING, State.AWAITING_CI)
    assert not needs_work_folders(run.run_id)
    assert needs_work_folders("no-such-run")
