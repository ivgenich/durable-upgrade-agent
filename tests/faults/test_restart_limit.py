"""Restarts of the service while a run is in flight, counted against the workflows' recovery limits.

Needs Postgres (DDRA_TEST_DATABASE_URL) and Docker; the model is scripted ($0). DBOS counts one recovery per start of
the service for each workflow that is still PENDING. These tests set that count in DBOS's own table and then do one
real restart, in place of some twenty real restarts.
"""

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows.recovery_limit import EXCEEDED_REASON, MAX_RECOVERY_ATTEMPTS, PR_RUN_MAX_RECOVERY_ATTEMPTS
from tests.faults.humans import REPO, Maintainer
from tests.faults.test_pr_kill import _run, _seed
from tests.faults.test_round_kill import _volumes
from tests.helpers import db_url, require_docker

pytestmark = pytest.mark.integration


def _state(conn: Conn, run_id: str) -> str:
    row = conn.execute("SELECT state, reason_code FROM repair_runs WHERE run_id = %s", (run_id,)).fetchone()
    conn.commit()
    assert row is not None
    return str(row[0]) if row[1] is None else f"{row[0]}:{row[1]}"


def _workflows(conn: Conn, run_id: str) -> dict[str, tuple[str, int]]:
    """{function name: (DBOS status, starts counted)} for the run's workflow and its repair round."""
    rows = conn.execute(
        "SELECT name, status, recovery_attempts FROM dbos.workflow_status"
        " WHERE workflow_uuid = %s OR workflow_uuid LIKE %s",
        (run_id, run_id + "-%"),
    ).fetchall()
    conn.commit()
    return {str(r[0]).rsplit(".", 1)[-1]: (str(r[1]), int(str(r[2]))) for r in rows}


def _set_starts(conn: Conn, run_id: str, name: str, starts: int) -> None:
    done = conn.execute(
        "UPDATE dbos.workflow_status SET recovery_attempts = %s"
        " WHERE (workflow_uuid = %s OR workflow_uuid LIKE %s) AND name LIKE %s AND status = 'PENDING'",
        (starts, run_id, run_id + "-%", "%" + name),
    )
    conn.commit()
    assert done.rowcount == 1


def _start_and_kill_once_waiting(conn: Conn, url: str, run_id: str, work: Path) -> None:
    """Run the worker with no maintainer until the run waits for approval, then SIGKILL it."""
    argv = [sys.executable, "-m", "tests.faults.pr_worker", db_url(conn), url, run_id, str(work / "runs")]
    with (work / "first.out").open("w") as out, (work / "first.err").open("w") as err:
        proc = subprocess.Popen(argv, stdout=out, stderr=err, text=True)
        try:
            deadline = time.time() + 240
            while _state(conn, run_id) != "AWAITING_APPROVAL":
                assert proc.poll() is None, (work / "first.err").read_text()[-3000:]
                assert time.time() < deadline, "the run never reached AWAITING_APPROVAL"
                time.sleep(0.3)
            time.sleep(1.0)  # the workflow is in its wait now, not between the transition and the wait
        finally:
            proc.kill()
            proc.wait(10)


def test_a_run_that_waits_for_approval_outlives_the_round_limit(conn: Conn, fake_url: str, tmp_path: Path) -> None:
    """21 starts of the service were counted while the run waited. With pr_run on the round's limit, the 22nd
    start ended it. It has its own limit, so the 22nd start recovers it and the approval is still honoured."""
    require_docker()
    pr = _seed(fake_url)
    run = runs.create(conn, repo=REPO, pr_number=7, head_sha=pr["head"], base_sha=pr["base"])
    assert run is not None
    conn.commit()
    try:
        _start_and_kill_once_waiting(conn, fake_url, run.run_id, tmp_path)
        assert _workflows(conn, run.run_id)["pr_run"] == ("PENDING", 1)
        _set_starts(conn, run.run_id, "pr_run", MAX_RECOVERY_ATTEMPTS + 1)
        code, out, err = _run(conn, fake_url, run.run_id, tmp_path, None, Maintainer(fake_url, 7), pr["head"])
    finally:
        subprocess.run(["docker", "volume", "rm", "-f", *_volumes(run.run_id.replace(":", "-"))], capture_output=True)
    assert code == 0, err[-3000:]
    assert json.loads(out.strip().splitlines()[-1])["state"] == "APPROVED_AWAITING_HUMAN_MERGE"
    assert _workflows(conn, run.run_id)["pr_run"] == ("SUCCESS", MAX_RECOVERY_ATTEMPTS + 2)
    writes = [w["kind"] for w in httpx.get(f"{fake_url}/_fake/journal", timeout=5).json()["writes"]]
    assert (writes.count("comment"), writes.count("commit")) == (1, 1), writes


def test_a_run_past_its_own_limit_is_left_to_the_drainer(conn: Conn, fake_url: str, tmp_path: Path) -> None:
    """pr_run still has a limit: one start past it, DBOS marks the workflow and nothing more is written."""
    require_docker()
    pr = _seed(fake_url)
    run = runs.create(conn, repo=REPO, pr_number=7, head_sha=pr["head"], base_sha=pr["base"])
    assert run is not None
    conn.commit()
    try:
        _start_and_kill_once_waiting(conn, fake_url, run.run_id, tmp_path)
        _set_starts(conn, run.run_id, "pr_run", PR_RUN_MAX_RECOVERY_ATTEMPTS + 1)
        code, _, _ = _run(conn, fake_url, run.run_id, tmp_path, None, Maintainer(fake_url, 7), pr["head"])
    finally:
        subprocess.run(["docker", "volume", "rm", "-f", *_volumes(run.run_id.replace(":", "-"))], capture_output=True)
    assert code != 0
    assert _workflows(conn, run.run_id)["pr_run"][0] == "MAX_RECOVERY_ATTEMPTS_EXCEEDED"
    assert _state(conn, run.run_id) == "AWAITING_APPROVAL"  # the drainer's reaper ends it (tests/app)
    writes = [w["kind"] for w in httpx.get(f"{fake_url}/_fake/journal", timeout=5).json()["writes"]]
    assert writes.count("commit") == 0, writes


def test_a_round_past_its_limit_ends_the_run_with_a_hand_over(conn: Conn, fake_url: str, tmp_path: Path) -> None:
    """The round is killed after its paid call, and 21 starts are counted for it. At the next start DBOS gives up
    on the round; the run, which has the higher limit, ends FAILED with the crash reason and tells the PR."""
    require_docker()
    pr = _seed(fake_url)
    run = runs.create(conn, repo=REPO, pr_number=7, head_sha=pr["head"], base_sha=pr["base"])
    assert run is not None
    conn.commit()
    human = Maintainer(fake_url, 7)
    try:
        code, _, err = _run(conn, fake_url, run.run_id, tmp_path, "round.before_usage_recorded", human, pr["head"])
        assert code == -signal.SIGKILL, err[-3000:]
        _set_starts(conn, run.run_id, "repair_round", MAX_RECOVERY_ATTEMPTS + 1)
        code, out, err = _run(conn, fake_url, run.run_id, tmp_path, None, human, pr["head"])
    finally:
        subprocess.run(["docker", "volume", "rm", "-f", *_volumes(run.run_id.replace(":", "-"))], capture_output=True)
    assert code == 0, err[-3000:]
    assert json.loads(out.strip().splitlines()[-1]) == {"state": "FAILED", "reason": EXCEEDED_REASON}
    assert _state(conn, run.run_id) == f"FAILED:{EXCEEDED_REASON}"
    flows = _workflows(conn, run.run_id)
    assert flows["repair_round"] == ("MAX_RECOVERY_ATTEMPTS_EXCEEDED", MAX_RECOVERY_ATTEMPTS + 2)
    assert flows["pr_run"] == ("SUCCESS", 2)
    writes = httpx.get(f"{fake_url}/_fake/journal", timeout=5).json()["writes"]
    assert [w["kind"] for w in writes] == ["comment"], writes  # no proposal, no commit
    posted = conn.execute("SELECT op_key, status FROM action_ledger WHERE run_id = %s", (run.run_id,)).fetchall()
    conn.commit()
    assert posted == [(f"{run.run_id}:handover", "CONFIRMED")]  # that comment is the hand-over
