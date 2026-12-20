"""Item: a superseded run whose PR head is back at its first head, or is our own commit, gets a settled answer."""

from dataclasses import replace
from pathlib import Path

import pytest

from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.core.repo_settings import RepoEntry, RepoPolicy
from ddra.core.states import State
from ddra.github.client import GitHubClient
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows import runtime
from ddra.workflows.run_steps import SUCCESSOR_GRACE_S, create_successor
from tests.fakes import FakeGitHub
from tests.helpers import PRICE_FILE

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parents[2]
REPO = "acme/widget"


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


def _superseded(conn: Conn, head: str, ago_s: float) -> runs.Run:
    run = runs.create(conn, repo=REPO, pr_number=3, head_sha=head, base_sha="b")
    assert run is not None
    runs.transition(conn, run.run_id, State.SUPERSEDED, reason="head_moved")
    conn.execute(
        "UPDATE repair_runs SET updated_at = now() - make_interval(secs => %s) WHERE run_id = %s", (ago_s, run.run_id)
    )
    conn.commit()
    return run


def _settled(conn: Conn, run_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM audit_events WHERE run_id = %s AND kind = %s", (run_id, runs.SUCCESSOR_AUDIT)
    ).fetchone()
    conn.commit()
    return row is not None


def test_a_force_push_back_to_the_first_head_gets_a_new_generation_after_the_grace(
    conn: Conn, fake: FakeGitHub
) -> None:
    head = fake.repo(REPO).pulls[3].head_sha
    fresh = _superseded(conn, head, ago_s=1.0)
    assert create_successor(REPO, 3, fresh.run_id) is None  # may just be GitHub lagging: ask again later
    assert not _settled(conn, fresh.run_id)
    conn.execute(
        "UPDATE repair_runs SET updated_at = now() - make_interval(secs => %s) WHERE run_id = %s",
        (SUCCESSOR_GRACE_S + 60, fresh.run_id),
    )
    conn.commit()
    successor = create_successor(REPO, 3, fresh.run_id)
    assert successor == runs.run_id_for(REPO, 3, head, 1)
    assert _settled(conn, fresh.run_id)


def test_our_own_commit_as_head_settles_with_no_run(conn: Conn, fake: FakeGitHub) -> None:
    head = fake.repo(REPO).pulls[3].head_sha
    ended = _superseded(conn, "h-old", ago_s=SUCCESSOR_GRACE_S + 60)
    ledger.record_intent(conn, op_key="k", run_id=ended.run_id, repo=REPO, branch="b", parent_sha="h-old")
    ledger.set_status(conn, "k", Status.CONFIRMED, result_sha=head)
    conn.commit()
    assert create_successor(REPO, 3, ended.run_id) is None
    assert _settled(conn, ended.run_id)  # the reaper stops polling this PR
    assert conn.execute("SELECT count(*) FROM repair_runs").fetchone() == (1,)


def test_a_repo_taken_off_the_list_gets_no_successor(conn: Conn, fake: FakeGitHub) -> None:
    """A new head on the PR of a repo no longer listed starts nothing: the answer is settled with no run."""
    old = runtime.current()
    runtime.configure(replace(old, repo_policy=RepoPolicy(repos={"acme/other": RepoEntry()})))
    ended = _superseded(conn, "old-head", 3600)
    assert create_successor(REPO, 3, ended.run_id) is None
    assert _settled(conn, ended.run_id)
    assert runs.active_for(conn, REPO, 3) is None
    conn.commit()


def test_no_successor_starts_while_the_sandbox_engine_is_down(conn: Conn, fake: FakeGitHub) -> None:
    """A run superseded while the engine is down starts no successor (it would only fail after about 30 minutes):
    the question stays open, and the drainer's reaper makes the successor once the engine answers again."""
    import inspect

    from ddra.workflows.run_steps import successor_step

    head = fake.repo(REPO).pulls[3].head_sha
    ended = _superseded(conn, "old-head", ago_s=SUCCESSOR_GRACE_S + 60)
    old = runtime.current()
    runtime.configure(replace(old, engine_down=lambda: True))
    assert inspect.unwrap(successor_step)(REPO, 3, ended.run_id) is None
    assert not _settled(conn, ended.run_id)  # left for the reaper, which runs only while the engine answers
    assert runs.active_for(conn, REPO, 3) is None
    conn.commit()
    runtime.configure(old)  # the engine is back: the reaper's call
    assert create_successor(REPO, 3, ended.run_id) == runs.run_id_for(REPO, 3, head)
    assert _settled(conn, ended.run_id)
