"""The status check beside a real workflow at $0 (fake GitHub, Docker sandbox, DBOS + Postgres, scripted model).

The repo has no CI, so the only check on our commit is our own: the run must still end `no_ci`. The proposal link
comes from the comment id DBOS recorded."""

import re
import threading

import pytest
from dbos import DBOS, SetWorkflowID

from ddra.github.client import GitHubClient
from ddra.status_check import view
from ddra.status_check.reconciler import Reconciler
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows import runtime
from ddra.workflows.notice_steps import recorded_proposal_id
from ddra.workflows.pr_workflow import pr_run
from ddra.workflows.waits import WAKE_TOPIC
from tests.e2e.test_pr_flow import REPO, _until
from tests.e2e.test_pr_flow import script as script  # fixtures
from tests.e2e.test_pr_flow import world as world
from tests.fakes import FakeGitHub
from tests.fakes.ci_state import OWN_APP
from tests.helpers import db_url

pytestmark = pytest.mark.integration


def test_our_check_shows_the_run_and_does_not_count_as_ci(world: tuple[FakeGitHub, Conn]) -> None:
    fake, conn = world
    repo = fake.repo(REPO)
    repo.ci_on_push = None
    repo.check_runs.clear()
    rt = runtime.current()
    rt.app_id, rt.ci_settle_s = OWN_APP, 3.0  # our check is on the commit before the second CI read
    reconciler = Reconciler(
        db_url(conn),
        lambda _repo: GitHubClient(fake.client()),
        OWN_APP,
        "https://github.com",
        lambda _repo: True,
        recorded_proposal_id,
    )
    done = threading.Event()

    def loop() -> None:
        while not done.wait(0.2):
            reconciler.run_once()

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    try:
        head = repo.pulls[7].head_sha
        run = runs.create(conn, repo=REPO, pr_number=7, head_sha=head, base_sha=repo.branches["main"])
        conn.commit()
        assert run is not None
        with SetWorkflowID(run.run_id):
            handle = DBOS.start_workflow(pr_run, run.run_id)

        _until("the check links the proposal", lambda: "#issuecomment-" in _details(fake, head))
        comment = repo.comments[7][0]
        assert _details(fake, head) == f"https://github.com/{REPO}/pull/7#issuecomment-{comment.id}"
        found = re.search(r"sha=([0-9a-f]{64})", comment.body)
        assert found is not None
        fake.add_comment(7, f"/ddra approve {found[1]}", user="maintainer", repo=REPO)
        DBOS.send(run.run_id, "approved", WAKE_TOPIC)
        _until("our commit", lambda: len(fake.journal.writes_of("commit")) == 1)
        ours = repo.pulls[7].head_sha
        _until("the check on our commit", lambda: bool(repo.check_runs.get(ours)))
        assert repo.check_runs[ours][0].status == "in_progress"

        _until("the run to end", lambda: _ended(conn, run.run_id), timeout=60)
        assert handle.get_result()["reason"] == "no_ci"
        _until("the check to close", lambda: repo.check_runs[ours][0].status == "completed", timeout=10)
    finally:
        done.set()
        thread.join(timeout=30)
    assert [c.conclusion for c in (*repo.check_runs[head], *repo.check_runs[ours])] == ["neutral", "neutral"]
    assert "`no_ci`" in str(repo.check_runs[ours][0].output["summary"])
    assert repo.check_runs[head][0].output["title"] == view.MOVED_TITLE


def _details(fake: FakeGitHub, sha: str) -> str:
    found = fake.repo(REPO).check_runs.get(sha)
    return found[0].details_url if found else ""


def _ended(conn: Conn, run_id: str) -> bool:
    row = conn.execute("SELECT terminal FROM repair_runs WHERE run_id = %s", (run_id,)).fetchone()
    conn.commit()
    return bool(row and row[0])
