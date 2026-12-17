"""The drainer's notice, end to end with DBOS and the fake GitHub: the drainer ends a run from outside its workflow,
then the notice workflow edits the run's proposal or posts a hand-over, once, from what the run left on record."""

import base64
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from dbos import DBOS, SetWorkflowID

from ddra.agent.mock_provider import MockProvider
from ddra.app.drainer import Drainer
from ddra.approval import handover, proposal
from ddra.core.states import State
from ddra.github.client import GitHubClient
from ddra.pricing import load_prices
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows import notice_ids, notice_steps, pr_steps, run_endings, runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.notice_ids import notice_id, op_key
from ddra.workflows.workflow_health import DBOSWorkflows, WorkflowInfo
from tests.app.test_service import StubEngine
from tests.fakes import FakeGitHub
from tests.helpers import db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"
BOT = "ddra-app[bot]"
NAME = "ddra-notice-test"
PATCH = {"src/a.py": base64.b64encode(b"x = 2\n").decode()}
SHA = "ab" * 32
RETIRED = WorkflowInfo("PENDING", "ddra-old", "ddra-old-0", 60.0)


@DBOS.workflow()
def old_run_posts_its_proposal(run_id: str, head_dir: str) -> int:
    """Stands in for an old version's pr_run up to its proposal: DBOS records the post step's output (the id)."""
    return int(pr_steps.post_proposal_step(REPO, 7, run_id, SHA, head_dir, PATCH, "summary"))


@DBOS.workflow()
def left_behind(run_id: str) -> None:
    """Stands in for a notice an older version left behind (its status is then set by hand)."""
    return


@DBOS.workflow()
def round_child(run_id: str) -> None:
    """Stands in for a repair round."""


@DBOS.workflow()
def run_with_child(run_id: str) -> None:
    """Stands in for a run's workflow with its repair round as a child."""
    round_child(run_id)


@dataclass
class Reaped(DBOSWorkflows):
    """DBOS for the notice, but the run's workflow health is given: the drainer ends the run as it would."""

    infos: dict[str, WorkflowInfo] | None = None

    def info(self, run_id: str, *, idle_after_s: float) -> WorkflowInfo | None:
        if notice_ids.SUFFIX + ":" in run_id:  # a notice workflow: what DBOS says
            return super().info(run_id, idle_after_s=idle_after_s)
        return (self.infos or {}).get(run_id)

    def cancel(self, run_id: str) -> None:
        if notice_ids.SUFFIX + ":" in run_id:
            super().cancel(run_id)

    def executor_alive(self, executor_id: str | None) -> bool:
        return False

    def recover_dead_executors(self) -> list[str]:
        return []


@dataclass
class Env:
    fake: FakeGitHub
    url: str
    head: Path


@pytest.fixture
def env(conn: Conn, tmp_path: Path) -> Iterator[Env]:
    fake = FakeGitHub(author=BOT)
    fake.seed_pr(REPO, number=7)
    gh = GitHubClient(fake.client())
    url = db_url(conn)
    head = tmp_path / "head"
    (head / "src").mkdir(parents=True)
    (head / "src" / "a.py").write_text("x = 1\n")
    runtime.configure(
        runtime.Runtime(
            MockProvider([]), load_prices(), url, github=lambda _r: gh, work_dir=tmp_path / "runs", bot_login=BOT
        )
    )
    DBOS(config=dbos_config(url, name=NAME))
    DBOS.launch()
    try:
        yield Env(fake, url, head)
    finally:
        DBOS.destroy()


def _run(conn: Conn, head: str, *states: State) -> str:
    run = runs.create(conn, repo=REPO, pr_number=7, head_sha=head, base_sha="b")
    assert run is not None
    for state in states:
        runs.transition(conn, run.run_id, state)
    conn.commit()
    return run.run_id


def _reap(env: Env, run_id: str, info: WorkflowInfo) -> dict[str, object]:
    """One drainer pass that ends the run, then the notice workflow's result."""
    Drainer(
        env.url, StubEngine(), cleanup=lambda _r: None, workflows=Reaped(env.url, NAME, {run_id: info})
    ).resume_active()
    result: object = DBOS.retrieve_workflow(notice_id(run_id)).get_result()
    assert isinstance(result, dict)
    return result


def _bodies(env: Env, prefix: str) -> list[str]:
    return [c.body for c in env.fake.repo(REPO).comments.get(7, []) if c.body.startswith(prefix)]


def _steps(run_id: str) -> list[str]:
    return [st["function_name"].rsplit(".", 1)[-1] for st in DBOS.list_workflow_steps(notice_id(run_id))]


def _row(conn: Conn, run_id: str) -> Status | None:
    entry = ledger.get(conn, op_key(run_id))
    conn.commit()
    return None if entry is None else entry.status


TO_APPROVAL = (State.PREFLIGHT, State.REPAIRING, State.VERIFYING, State.AWAITING_APPROVAL)


def test_a_retired_runs_proposal_is_edited_once(conn: Conn, env: Env) -> None:
    run_id = _run(conn, "p1", *TO_APPROVAL)
    with SetWorkflowID(run_id):
        comment_id = DBOS.start_workflow(old_run_posts_its_proposal, run_id, str(env.head)).get_result()

    assert _reap(env, run_id, RETIRED) == {"notice": "outcome", "status": "CONFIRMED"}
    [body] = _bodies(env, "<!-- ddra:outcome")
    assert env.fake.repo(REPO).comments[7][0].id == comment_id  # the proposal itself, edited in place
    assert "### ddra: run ended (FAILED)" in body
    assert "Reason: `workflow_version_retired`" in body
    assert "Next step: Push a new commit, or close and reopen the PR, to get a new run." in body
    assert "ddra was upgraded while this run was in flight, and the new version cannot continue it." in body
    assert "`/ddra approve` and `/ddra reject` replies are no longer read" in body
    assert proposal.marker(run_id, SHA, runs.instance_id(conn, run_id)) in body  # the proposal is kept below
    assert _row(conn, run_id) is Status.CONFIRMED
    assert "find_proposal_step" not in _steps(run_id)  # the id came from DBOS's record of the old run's post

    # Another pass, and the notice started again by hand: still one edit, no new comment.
    Drainer(env.url, StubEngine(), workflows=Reaped(env.url, NAME, {})).resume_active()
    DBOSWorkflows(env.url, NAME).notice(run_id, 0)
    DBOS.retrieve_workflow(notice_id(run_id)).get_result()
    assert len(env.fake.journal.writes_of("comment_edit")) == 1
    assert len(env.fake.journal.writes_of("comment")) == 1  # the proposal only


def test_a_proposal_whose_record_was_lost_is_found_by_its_marker(conn: Conn, env: Env) -> None:
    run_id = _run(conn, "p2", *TO_APPROVAL)
    gh = runtime.current().github(REPO)
    instance = runs.instance_id(conn, run_id)
    body = proposal.marker(run_id, SHA, instance) + "\n### ddra: proposed repair (not pushed yet)\n"
    proposal.post_once(gh, REPO, 7, run_id, SHA, body, author=BOT, instance=instance)  # no DBOS record of it

    assert _reap(env, run_id, WorkflowInfo("ERROR")) == {"notice": "outcome", "status": "CONFIRMED"}
    [edited] = _bodies(env, "<!-- ddra:outcome")
    assert "Reason: `workflow_error`" in edited
    assert "find_proposal_step" in _steps(run_id)
    assert _bodies(env, "<!-- ddra:handover") == []


@pytest.mark.parametrize(
    ("info", "state", "reason"),
    [
        (WorkflowInfo("ERROR"), "FAILED", "workflow_error"),
        (RETIRED, "FAILED", "workflow_version_retired"),
        (WorkflowInfo("PENDING", None, None, 9 * 24 * 3600.0), "NEEDS_HUMAN", "workflow_stalled"),
    ],
)
def test_with_no_proposal_one_hand_over_is_posted(
    conn: Conn, env: Env, info: WorkflowInfo, state: str, reason: str
) -> None:
    run_id = _run(conn, "h1", State.PREFLIGHT, State.REPAIRING)
    assert _reap(env, run_id, info) == {"notice": "handover", "status": "CONFIRMED"}
    [body] = _bodies(env, "<!-- ddra:handover")
    assert body.startswith(handover.marker(run_id, runs.instance_id(conn, run_id)) + "\n")
    assert f"### ddra: handed over to a human ({state})" in body
    assert f"Reason: `{reason}`" in body
    assert "ddra posted no proposal on this PR, and it will not push anything for this run." in body
    assert "/ddra approve" not in body
    DBOSWorkflows(env.url, NAME).notice(run_id, 0)  # started again: attaches, posts nothing
    assert len(env.fake.journal.writes_of("comment")) == 1


def test_no_hand_over_once_the_push_had_started(conn: Conn, env: Env) -> None:
    run_id = _run(conn, "u1", State.PREFLIGHT, State.REPAIRING, State.VERIFYING, State.PUBLISHING)
    ledger.record_intent(conn, op_key=f"{run_id}:commit", run_id=run_id, repo=REPO, branch="b", parent_sha="p")
    conn.commit()
    assert _reap(env, run_id, WorkflowInfo("ERROR")) == {"notice": "none", "status": "CONFIRMED"}
    assert runs.get(conn, run_id) is not None
    assert env.fake.journal.writes_of("comment") == []
    assert _row(conn, run_id) is Status.CONFIRMED


def test_no_hand_over_before_the_trees_were_checked_out(conn: Conn, env: Env) -> None:
    run_id = _run(conn, "c1", State.PREFLIGHT)
    assert _reap(env, run_id, WorkflowInfo("CANCELLED")) == {"notice": "none", "status": "CONFIRMED"}
    assert env.fake.journal.writes_of("comment") == []


def test_a_locked_pr_is_skipped_and_logged(conn: Conn, env: Env, caplog: pytest.LogCaptureFixture) -> None:
    run_id = _run(conn, "l1", State.PREFLIGHT, State.REPAIRING)
    env.fake.faults.fail_before_apply("rest.create_comment", status=403, times=None)  # GitHub: issue is locked
    with caplog.at_level(logging.WARNING):
        assert _reap(env, run_id, WorkflowInfo("ERROR")) == {"notice": "handover", "status": "REJECTED"}
    assert env.fake.journal.writes_of("comment") == []
    assert _row(conn, run_id) is Status.REJECTED
    assert any("refused the handover notice" in r.getMessage() for r in caplog.records)


def _ended_by_drainer(conn: Conn, head: str) -> str:
    """A run the drainer ended (retired) with its notice row INTENT, as its transaction leaves them."""
    run_id = _run(conn, head, State.PREFLIGHT, State.REPAIRING)
    run_endings.end_after_error(conn, run_id, "workflow_version_retired", "started by ddra-old")
    notice_steps.record_due(conn, run_id, REPO)
    conn.commit()
    return run_id


def _pass(env: Env) -> None:
    Drainer(env.url, StubEngine(), workflows=Reaped(env.url, NAME, {})).resume_active()


def test_a_notice_row_with_no_workflow_is_started(conn: Conn, env: Env) -> None:
    """A crash between the ending's commit and the start, or a notice workflow pruned away: the row is enough."""
    run_id = _ended_by_drainer(conn, "n1")
    _pass(env)
    assert DBOS.retrieve_workflow(notice_id(run_id, 0)).get_result() == {"notice": "handover", "status": "CONFIRMED"}
    [body] = _bodies(env, "<!-- ddra:handover")
    assert "ddra was upgraded while this run was in flight" in body
    _pass(env)
    assert len(env.fake.journal.writes_of("comment")) == 1


@pytest.mark.parametrize("left", ["PENDING", "ERROR"])
def test_a_notice_lost_across_versions_or_to_an_error_is_followed_by_the_next(conn: Conn, env: Env, left: str) -> None:
    """PENDING: a notice that slept in an outage retry under ddra-10 when ddra-11 deployed (DBOS recovers only its
    own version). ERROR: a step outside its try raised. Either way number 1 posts it, once."""
    run_id = _ended_by_drainer(conn, f"l-{left}")
    lost = notice_id(run_id, 0)
    with SetWorkflowID(lost):
        DBOS.start_workflow(left_behind, run_id).get_result()
    conn.execute(
        "UPDATE dbos.workflow_status SET status = %s, application_version = 'ddra-old', executor_id = 'ddra-old-0'"
        " WHERE workflow_uuid = %s",
        (left, lost),
    )
    conn.commit()
    _pass(env)
    assert DBOS.retrieve_workflow(notice_id(run_id, 1)).get_result() == {"notice": "handover", "status": "CONFIRMED"}
    status = DBOS.get_workflow_status(lost)
    assert status is not None
    assert status.status == ("CANCELLED" if left == "PENDING" else "ERROR")
    _pass(env)
    assert len(env.fake.journal.writes_of("comment")) == 1
    assert _row(conn, run_id) is Status.CONFIRMED


def test_a_child_still_pending_under_a_cancelled_parent_is_cancelled(conn: Conn, env: Env) -> None:
    """A cancel cascade cut between levels: the parent CANCELLED, its repair round still PENDING. The pass cancels
    again, the cascade reaches the child, and prune is no longer held back."""
    run_id = _ended_by_drainer(conn, "k1")
    with SetWorkflowID(run_id):
        DBOS.start_workflow(run_with_child, run_id).get_result()
    [child] = [w.workflow_id for w in DBOS.list_workflows(parent_workflow_id=run_id, load_input=False)]
    conn.execute("UPDATE dbos.workflow_status SET status = 'CANCELLED' WHERE workflow_uuid = %s", (run_id,))
    conn.execute("UPDATE dbos.workflow_status SET status = 'PENDING' WHERE workflow_uuid = %s", (child,))
    conn.commit()
    workflows = DBOSWorkflows(env.url, NAME)
    assert workflows.active_descendant(run_id)
    Drainer(env.url, StubEngine(), workflows=workflows)._cancel_leftovers(conn)
    child_status = DBOS.get_workflow_status(child)
    assert child_status is not None
    assert child_status.status == "CANCELLED"
    assert not workflows.active_descendant(run_id)
