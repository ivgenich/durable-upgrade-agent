"""Kill matrix for the publisher: SIGKILL at each failpoint, restart, count commits in the fake's journal."""

import json
import os
import signal
import subprocess
import sys
import time
from typing import Any

import httpx
import pytest

from ddra.storage.db import Conn
from tests.faults.recovery import Recorder, Restart
from tests.helpers import db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"
FAILPOINTS = ["publish.after_intent", "publish.before_write", "publish.after_write_before_ledger"]


def _prepare(conn: Conn, fake_url: str) -> dict[str, Any]:
    pr = httpx.post(f"{fake_url}/_fake/seed", json={"repo": REPO}).json()
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state)"
        " VALUES ('run-1', %s, 1, %s, 'b', 'PUBLISHING')",
        (REPO, pr["head_sha"]),
    )
    conn.commit()
    return {
        "run_id": "run-1",
        "repo": REPO,
        "branch": pr["head_ref"],
        "expected_head": pr["head_sha"],
        "headline": "Fix code for js-yaml 4",
        "op_key": "run-1:commit:1",
        "additions": {"src/config.js": "module.exports = 1\n"},
    }


def _worker(conn: Conn, fake_url: str, spec: dict[str, Any], failpoint: str | None) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "DDRA_FAILPOINT"}
    if failpoint:
        env["DDRA_FAILPOINT"] = failpoint
    argv = [sys.executable, "-m", "tests.faults.publish_worker", db_url(conn), fake_url, json.dumps(spec)]
    return subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60, check=False)


def _our_commits(fake_url: str) -> int:
    writes = httpx.get(f"{fake_url}/_fake/journal").json()["writes"]
    return sum(1 for w in writes if w["kind"] == "commit" and w["op_key"] == "run-1:commit:1")


@pytest.mark.parametrize("failpoint", FAILPOINTS)
def test_kill_then_restart_writes_exactly_once(
    conn: Conn, fake_url: str, failpoint: str, recovery_times: Recorder
) -> None:
    spec = _prepare(conn, fake_url)
    killed = _worker(conn, fake_url, spec, failpoint)
    assert killed.returncode == -signal.SIGKILL
    restart = Restart.now()
    restarted = _worker(conn, fake_url, spec, None)
    recovery_times(db_url(conn), f"publisher:{failpoint}", restart, run_id="run-1", workflow_id=None)
    assert restarted.returncode == 0, restarted.stderr
    assert json.loads(restarted.stdout)["status"] == "CONFIRMED"
    assert _our_commits(fake_url) == 1


def test_kill_while_the_commit_response_hangs(conn: Conn, fake_url: str, recovery_times: Recorder) -> None:
    spec = _prepare(conn, fake_url)
    rule = {"kind": "drop_response_after_apply", "route": "graphql.*", "times": 1, "hang_seconds": 30}
    httpx.post(f"{fake_url}/_fake/faults", json=rule).raise_for_status()
    env = {k: v for k, v in os.environ.items() if k != "DDRA_FAILPOINT"}
    argv = [sys.executable, "-m", "tests.faults.publish_worker", db_url(conn), fake_url, json.dumps(spec)]
    proc = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(500):  # wait until the write has landed on the fake, then kill mid-request
            if _our_commits(fake_url) == 1:
                break
            if proc.poll() is not None:
                break
            time.sleep(0.02)
        else:
            pytest.fail("the commit never landed on the fake within 10 s")
        # The point of the test: the worker must still be blocked on the hung response when it dies.
        assert proc.poll() is None, f"worker exited (rc={proc.returncode}) before the kill: no hang was exercised"
        assert _our_commits(fake_url) == 1
        proc.send_signal(signal.SIGKILL)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.communicate(timeout=10)
    assert proc.returncode == -signal.SIGKILL
    restart = Restart.now()
    restarted = _worker(conn, fake_url, spec, None)
    recovery_times(db_url(conn), "publisher:publish.response_hang", restart, run_id="run-1", workflow_id=None)
    assert restarted.returncode == 0, restarted.stderr
    assert json.loads(restarted.stdout)["status"] == "CONFIRMED"
    assert _our_commits(fake_url) == 1
