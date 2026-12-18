"""Workflow upgrades: what happens to a run parked in its approval wait when the process dies and comes back.

- Back at the SAME application version: DBOS recovers the workflow, it resumes in its wait, the maintainer's
  approval goes through, and GitHub sees one proposal and one commit.
- Back at a NEW version: DBOS only recovers its own version, so nothing resumes the old workflow. The drainer's
  reaper ends the run `workflow_version_retired` (FAILED: nothing was pushed) and cancels the workflow, which frees
  the PR: a new run for it is created and runs under the new version. The reaper's notice workflow edits the old
  run's proposal to say so, once.

No Docker: the sandbox is faked (tests/integration/upgrade_worker.py), everything else is the real workflow.
"""

import json
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest
from dbos import DBOS, SetWorkflowID

from ddra.app import drainer as drainer_module
from ddra.app.drainer import Drainer
from ddra.sandbox import checks
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows import dbos_setup
from ddra.workflows.notice_ids import notice_id
from ddra.workflows.pr_workflow import pr_run
from ddra.workflows.workflow_health import DBOSWorkflows
from tests.app.test_service import StubEngine
from tests.faults.conftest import fake_url as fake_url
from tests.faults.humans import REPO, Maintainer
from tests.helpers import db_url
from tests.integration import upgrade_worker as w

pytestmark = pytest.mark.integration
OLD, NEW = "ddra-test-A", "ddra-test-B"
# The real bumps: a run parked by the older service, then the newer code deployed (the old process's code is today's,
# under the old version name: DBOS tells versions apart only by that name).
BUMPS = [(OLD, NEW), ("ddra-8", "ddra-9"), ("ddra-9", "ddra-10"), ("ddra-10", "ddra-11")]


def test_the_shipped_version_is_ddra_11() -> None:
    assert dbos_setup.APPLICATION_VERSION == "ddra-11"


def _writes(url: str) -> list[str]:
    return [x["kind"] for x in httpx.get(f"{url}/_fake/journal", timeout=5).json()["writes"]]


def test_same_version_restart_resumes_the_wait(conn: Conn, fake_url: str, tmp_path: Path) -> None:
    run_id, pr = w.seed_run(conn, fake_url)
    work = tmp_path / "runs"
    first = w.spawn(conn, fake_url, run_id, work, OLD, "first")
    w.kill_while_awaiting_approval(conn, run_id, first, work, "first")
    assert _writes(fake_url).count("comment") == 1

    second = w.spawn(conn, fake_url, run_id, work, OLD, "second")
    result = json.loads(w.finish(second, Maintainer(fake_url, w.PR), pr["head"], work, "second"))
    assert result["state"] == "APPROVED_AWAITING_HUMAN_MERGE", result
    writes = _writes(fake_url)
    assert (writes.count("comment"), writes.count("commit")) == (1, 1), writes  # the proposal was not posted again


@pytest.fixture
def new_version(
    conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_url: str
) -> Iterator[Callable[[str], str]]:
    """This test process as the redeployed service: the version given, same DBOS name, same database. Started only
    once the test calls it, after the old process is dead."""
    url = db_url(conn)
    monkeypatch.setattr(dbos_setup, "APPLICATION_VERSION", dbos_setup.APPLICATION_VERSION)  # restored afterwards
    for name, fn in w.fake_sandbox().items():
        monkeypatch.setattr(checks, name, fn)
    launched: list[bool] = []

    def launch(version: str) -> str:
        monkeypatch.setattr(drainer_module, "APPLICATION_VERSION", version)
        w.configure(url, fake_url, tmp_path / "runs-new", version)
        DBOS.launch()
        launched.append(True)
        return url

    try:
        yield launch
    finally:
        if launched:
            # A run left in its approval wait would keep polling a dropped database after destroy: stop it first.
            for wf in DBOS.list_workflows(status="PENDING", load_input=False, load_output=False):
                DBOS.cancel_workflow(wf.workflow_id)
            time.sleep(1.5)  # its next poll (wait_poll_s = 1) sees the cancellation and the thread ends
            DBOS.destroy()


@pytest.mark.parametrize(("old_version", "new_version_name"), BUMPS)
def test_new_version_retires_the_run_and_frees_the_pr(
    conn: Conn,
    fake_url: str,
    tmp_path: Path,
    new_version: Callable[[str], str],
    old_version: str,
    new_version_name: str,
) -> None:
    run_id, _ = w.seed_run(conn, fake_url)
    work = tmp_path / "runs"
    old = w.spawn(conn, fake_url, run_id, work, old_version, "old")
    w.kill_while_awaiting_approval(conn, run_id, old, work, "old")

    url = new_version(new_version_name)
    status = DBOS.get_workflow_status(run_id)
    assert status is not None
    assert (status.status, status.app_version) == ("PENDING", old_version)  # the new version did not recover it

    engine = StubEngine()
    cleaned: list[str] = []
    reaper = Drainer(url, engine, cleanup=cleaned.append, workflows=DBOSWorkflows(url, w.NAME))
    assert reaper.resume_active() == 0
    ended = runs.get(conn, run_id)
    conn.commit()
    assert ended is not None
    assert (ended.state.value, ended.reason_code) == ("FAILED", "workflow_version_retired")
    assert cleaned == [run_id]
    assert engine.started == []
    cancelled = DBOS.get_workflow_status(run_id)
    assert cancelled is not None
    assert cancelled.status == "CANCELLED"  # if anything ever ran it again, it stops at its next step

    # The PR is told: the notice workflow (this version) edits the old run's proposal, once.
    notice: object = DBOS.retrieve_workflow(notice_id(run_id)).get_result()
    assert notice == {"notice": "outcome", "status": "CONFIRMED"}
    assert reaper.resume_active() == 0  # a second pass posts nothing more
    comments = httpx.get(f"{fake_url}/repos/{REPO}/issues/{w.PR}/comments", timeout=5).json()
    [edited] = [c["body"] for c in comments if c["body"].startswith("<!-- ddra:outcome")]
    assert "Reason: `workflow_version_retired`" in edited
    assert "ddra was upgraded while this run was in flight" in edited
    assert "<!-- ddra:proposal run=" in edited  # the proposal stays below the ending
    assert _writes(fake_url).count("comment_edit") == 1

    assert runs.active_for(conn, REPO, w.PR) is None  # the PR is free
    fresh = runs.create(conn, repo=REPO, pr_number=w.PR, head_sha=ended.initial_head_sha, base_sha=ended.base_sha)
    conn.commit()
    assert fresh is not None
    assert fresh.run_id == f"{run_id}:g1"
    with SetWorkflowID(fresh.run_id):
        DBOS.start_workflow(pr_run, fresh.run_id)
    w.wait_state(conn, fresh.run_id, "AWAITING_APPROVAL", None)
    fresh_status = DBOS.get_workflow_status(fresh.run_id)
    assert fresh_status is not None
    assert fresh_status.app_version == new_version_name
    assert _writes(fake_url).count("commit") == 0  # nothing was ever pushed
