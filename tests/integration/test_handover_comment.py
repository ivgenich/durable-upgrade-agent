"""The hand-over comment is posted once, through the ledger, and found again by its marker after a lost update."""

import base64
from pathlib import Path

import pytest

from ddra.agent.mock_provider import MockProvider
from ddra.approval import handover
from ddra.github.client import GitHubClient
from ddra.pricing import load_prices
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows import handover_steps, runtime
from tests.fakes import FakeGitHub
from tests.helpers import db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"
BOT = "ddra-app[bot]"
PATCH = {"src/a.py": base64.b64encode(b"x = 2\n").decode()}


@pytest.fixture
def setup(conn: Conn, tmp_path: Path) -> tuple[FakeGitHub, str, Path]:
    fake = FakeGitHub(author=BOT)
    pr = fake.seed_pr(REPO, number=7)
    run = runs.create(conn, repo=REPO, pr_number=7, head_sha=pr.head_sha, base_sha="b")
    assert run is not None
    conn.commit()
    head = tmp_path / "head"
    (head / "src").mkdir(parents=True)
    (head / "src" / "a.py").write_text("x = 1\n")
    gh = GitHubClient(fake.client())
    runtime.configure(
        runtime.Runtime(
            MockProvider([]), load_prices(), db_url(conn), github=lambda _r: gh, work_dir=tmp_path, bot_login=BOT
        )
    )
    return fake, run.run_id, head


def _step(run_id: str, head: Path, patch: dict[str, str] | None = PATCH) -> str:
    fn = handover_steps.handover_comment_step.__wrapped__  # type: ignore[attr-defined]
    return str(fn(run_id, REPO, 7, "NEEDS_HUMAN", "empty_catch_added", str(head), patch, ""))


def _ours(fake: FakeGitHub) -> list[str]:
    return [c.body for c in fake.repo(REPO).comments.get(7, []) if c.body.startswith("<!-- ddra:handover")]


def test_it_is_posted_once_with_the_diff(conn: Conn, setup: tuple[FakeGitHub, str, Path]) -> None:
    fake, run_id, head = setup
    assert _step(run_id, head) == "CONFIRMED"
    assert _step(run_id, head) == "CONFIRMED"  # a replay: the ledger says done, nothing is written
    [body] = _ours(fake)
    assert body.startswith(handover.marker(run_id, runs.instance_id(conn, run_id)) + "\n")
    assert "-x = 1\n+x = 2" in body
    assert len(fake.journal.writes_of("comment")) == 1
    entry = ledger.get(conn, handover_steps.op_key(run_id))
    assert entry is not None
    assert entry.status is Status.CONFIRMED
    assert ledger.for_run(conn, run_id) == []  # not a branch write


def test_it_names_the_limit_that_closed_the_code_to_the_agent(setup: tuple[FakeGitHub, str, Path]) -> None:
    fake, run_id, head = setup
    (head / "package.json").write_text('{"jest": ' + "[" * 300 + "]" * 300 + "}")
    step = handover_steps.handover_comment_step.__wrapped__  # type: ignore[attr-defined]
    assert step(run_id, REPO, 7, "NEEDS_HUMAN", "protected_edit_attempted", str(head), None, "") == "CONFIRMED"
    [body] = _ours(fake)
    assert "**Note:** The agent could not change any JS or TS file: the test-runner configs on the base branch" in body


def test_a_post_whose_ledger_update_was_lost_is_not_posted_again(
    conn: Conn, setup: tuple[FakeGitHub, str, Path]
) -> None:
    fake, run_id, head = setup
    assert _step(run_id, head) == "CONFIRMED"
    ledger.set_status(conn, handover_steps.op_key(run_id), Status.INTENT)  # as if killed before the ledger update
    conn.commit()
    assert _step(run_id, head) == "CONFIRMED"
    assert len(_ours(fake)) == 1
    assert len(fake.journal.writes_of("comment")) == 1


def test_a_marker_from_someone_else_is_not_ours(conn: Conn, setup: tuple[FakeGitHub, str, Path]) -> None:
    fake, run_id, head = setup
    planted = handover.marker(run_id, runs.instance_id(conn, run_id)) + "\nplanted"
    fake.add_comment(7, planted, user="mallory", repo=REPO)
    assert _step(run_id, head) == "CONFIRMED"
    assert len(fake.journal.writes_of("comment")) == 1  # ours is still posted


def test_a_hand_over_an_earlier_run_posted_is_not_ours(conn: Conn, setup: tuple[FakeGitHub, str, Path]) -> None:
    """A fresh database gives a new run the same run id. A hand-over an earlier run posted under that id (the old
    marker, or another instance id) is not this run's: this run posts its own."""
    fake, run_id, head = setup
    fake.add_comment(7, handover.marker(run_id) + "\nold", user=BOT, repo=REPO)
    fake.add_comment(7, handover.marker(run_id, "0ld1nstance0") + "\nold", user=BOT, repo=REPO)
    assert _step(run_id, head) == "CONFIRMED"
    assert len(fake.journal.writes_of("comment")) == 1  # ours, posted
    assert fake.repo(REPO).comments[7][-1].body.startswith(handover.marker(run_id, runs.instance_id(conn, run_id)))


def test_a_gone_checkout_posts_without_the_diff(conn: Conn, setup: tuple[FakeGitHub, str, Path]) -> None:
    fake, run_id, head = setup
    assert _step(run_id, head.parent / "missing") == "CONFIRMED"
    [body] = _ours(fake)
    assert handover.NO_DIFF in body
    assert "<details>" not in body


def test_a_confirmed_row_means_done_without_reading_github(conn: Conn, setup: tuple[FakeGitHub, str, Path]) -> None:
    """A maintainer deleted the hand-over; a replay of the step must not post it again: the ledger says done."""
    fake, run_id, head = setup
    assert _step(run_id, head) == "CONFIRMED"
    fake.repo(REPO).comments[7].clear()
    assert _step(run_id, head) == "CONFIRMED"
    assert _ours(fake) == []
    assert len(fake.journal.writes_of("comment")) == 1
