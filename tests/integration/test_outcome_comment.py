"""The run's ending is written over the proposal comment, once per run, through the ledger (F10)."""

from pathlib import Path

import pytest

from ddra.agent.mock_provider import MockProvider
from ddra.approval import outcome
from ddra.github.client import GitHubClient
from ddra.pricing import load_prices
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows import outcome_steps, runtime
from tests.fakes import FakeGitHub
from tests.helpers import db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"


@pytest.fixture
def setup(conn: Conn, tmp_path: Path) -> tuple[FakeGitHub, str, int]:
    fake = FakeGitHub()
    pr = fake.seed_pr(REPO, number=7)
    run = runs.create(conn, repo=REPO, pr_number=7, head_sha=pr.head_sha, base_sha="b")
    assert run is not None
    conn.commit()
    gh = GitHubClient(fake.client())
    proposal = gh.post(
        f"/repos/{REPO}/issues/7/comments", {"body": "<!-- ddra:proposal run=x sha=y -->\n/ddra approve"}
    )
    runtime.configure(
        runtime.Runtime(
            MockProvider([]), load_prices(), db_url(conn), github=lambda _r: gh, work_dir=tmp_path, bot_login="b"
        )
    )
    return fake, run.run_id, int(proposal["id"])


def _step(run_id: str, comment_id: int) -> str:
    fn = outcome_steps.outcome_comment_step.__wrapped__  # type: ignore[attr-defined]
    return str(fn(run_id, REPO, comment_id, "NEEDS_HUMAN", "approval_timeout", None))


def test_the_proposal_is_edited_once_and_stops_asking(conn: Conn, setup: tuple[FakeGitHub, str, int]) -> None:
    fake, run_id, comment_id = setup
    assert _step(run_id, comment_id) == "CONFIRMED"
    assert _step(run_id, comment_id) == "CONFIRMED"  # a replay: the ledger says done, nothing is written
    body = fake.repo(REPO).comments[7][0].body
    assert "/" in run_id
    assert body.startswith(f"<!-- ddra:outcome run={run_id} -->\n")  # the exact run id, slash kept
    assert "Next step: Nobody approved the patch" in body
    assert "approval_timeout" in body
    assert "no longer read" in body
    assert body.endswith("<!-- ddra:proposal run=x sha=y -->\n/ddra approve")  # the proposal is kept whole
    assert len(fake.journal.writes_of("comment_edit")) == 1
    entry = ledger.get(conn, outcome_steps.op_key(run_id))
    assert entry is not None
    assert entry.status is Status.CONFIRMED
    assert ledger.for_run(conn, run_id) == []  # not a branch write: a later error ending stays FAILED-eligible


def test_an_edit_whose_ledger_update_was_lost_is_not_written_again(
    conn: Conn, setup: tuple[FakeGitHub, str, int]
) -> None:
    fake, run_id, comment_id = setup
    assert _step(run_id, comment_id) == "CONFIRMED"
    ledger.set_status(conn, outcome_steps.op_key(run_id), Status.INTENT)  # as if killed before the ledger update
    conn.commit()
    assert _step(run_id, comment_id) == "CONFIRMED"
    assert len(fake.journal.writes_of("comment_edit")) == 1


def test_an_edit_made_by_ddra_5_is_not_written_again(conn: Conn, setup: tuple[FakeGitHub, str, int]) -> None:
    """ddra-5 wrote the run id with its slash replaced; a run that resumes after the upgrade still finds its edit."""
    fake, run_id, comment_id = setup
    old = f"<!-- ddra:outcome run={run_id.replace('/', '_')} -->\n### ddra: run ended (NEEDS_HUMAN)\n"
    fake.repo(REPO).comments[7][0].body = old + fake.repo(REPO).comments[7][0].body
    assert _step(run_id, comment_id) == "CONFIRMED"
    assert fake.journal.writes_of("comment_edit") == []


def test_a_deleted_proposal_is_recorded_not_raised(conn: Conn, setup: tuple[FakeGitHub, str, int]) -> None:
    fake, run_id, comment_id = setup
    fake.repo(REPO).comments[7].clear()
    assert _step(run_id, comment_id) == "REJECTED"
    assert fake.journal.writes_of("comment_edit") == []


def test_the_outcome_text_carries_no_free_text() -> None:
    body = outcome.render("ddra:v1:o/r:1:h", "NEEDS_HUMAN", "x`<script>` @everyone", "not-a-sha")
    assert "<script>" not in body
    assert "@everyone" not in body
    assert "not-a-sha" not in body


def test_an_overlong_proposal_keeps_its_head_and_fits_the_limit() -> None:
    section = outcome.render("r", "NEEDS_HUMAN", "ci_failed")
    proposal = "<!-- ddra:proposal run=r sha=abc -->\n" + "+x\n" * 40_000
    body = outcome_steps.with_outcome(section, proposal)
    assert len(body) <= outcome_steps.COMMENT_MAX_CHARS
    assert body.startswith(section)
    assert "<!-- ddra:proposal run=r sha=abc -->" in body
    assert body.endswith("comment limit)\n")
    assert outcome_steps.with_outcome(section, "short") == section + "\n---\n\nshort"
