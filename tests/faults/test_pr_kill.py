"""Kill the whole-PR run at each failpoint while a scripted maintainer approves, then restart it.

Counted by the fake's journal, not by our own ledger: exactly one proposal comment and one commit, and the run
still ends in APPROVED_AWAITING_HUMAN_MERGE. Needs Postgres and Docker; the model is scripted ($0).
"""

import json
import os
import signal
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import httpx
import pytest

from ddra.core.tracing import read_spans, span_file
from ddra.storage import runs
from ddra.storage.db import Conn
from tests.faults.humans import REPO, Maintainer
from tests.faults.recovery import Recorder, Restart
from tests.faults.test_round_kill import FIXTURE, _volumes
from tests.helpers import db_url, declared_bump_lock, require_docker

pytestmark = pytest.mark.integration
OLD_FMT = "'use strict';\nfunction oldFormat(name) {\n  return `Hello, ${name}!`;\n}\nmodule.exports = { oldFormat };\n"
FAILPOINTS = [
    None,
    "pr.after_proposal_post",
    "publish.after_write_before_ledger",
    "pr.waiting_ci",
    "pr.after_outcome_edit",  # the proposal edited with the outcome, the ledger not updated yet
]


def _lock(fmt_range: str) -> str:
    return declared_bump_lock("rename-api-fixture", "fmt", fmt_range)


def _files(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text() for p in root.rglob("*") if p.is_file()}


def _seed(url: str) -> dict[str, str]:
    head = _files(FIXTURE)
    body = {
        "repo": REPO,
        "number": 7,
        "branch": "dependabot/npm_and_yarn/fmt-2.0.0",
        "base_files": {**head, "vendor/fmt.js": OLD_FMT, "package-lock.json": _lock("^1.4.0")},
        "head_files": {**head, "package-lock.json": _lock("^2.0.0")},
        "title": "Bump fmt from 1.4.0 to 2.0.0",
    }
    seeded = httpx.post(f"{url}/_fake/seed", json=body, timeout=5).json()
    httpx.post(f"{url}/_fake/act", json={"op": "role", "user": "maintainer", "role": "write", "repo": REPO}, timeout=5)
    return {"head": seeded["head_sha"], "base": seeded["base_sha"]}


def _run(
    conn: Conn,
    url: str,
    run_id: str,
    work: Path,
    failpoint: str | None,
    human: Maintainer,
    head: str,
    timeout: float = 240,
) -> tuple[int, str, str]:
    """Start a worker and play the maintainer until it exits. Output goes to files: a full pipe would block it."""
    env = {k: v for k, v in os.environ.items() if k != "DDRA_FAILPOINT"}
    if failpoint:
        env["DDRA_FAILPOINT"] = failpoint
    argv = [sys.executable, "-m", "tests.faults.pr_worker", db_url(conn), url, run_id, str(work / "runs")]
    out_path, err_path = work / f"{failpoint}.out", work / f"{failpoint}.err"
    with out_path.open("w") as out, err_path.open("w") as err:
        proc = subprocess.Popen(argv, env=env, stdout=out, stderr=err, text=True)
        deadline = time.time() + timeout
        while proc.poll() is None:
            if time.time() > deadline:
                proc.kill()
                logs = out_path.read_text()[-2000:] + err_path.read_text()[-2000:]
                raise AssertionError(f"PR run timed out:\n{logs}")
            human.step(head)
            time.sleep(0.3)
    return proc.returncode, out_path.read_text(), err_path.read_text()


@pytest.mark.parametrize("failpoint", FAILPOINTS)
def test_pr_run_survives_kill(
    conn: Conn, fake_url: str, tmp_path: Path, failpoint: str | None, recovery_times: Recorder
) -> None:
    require_docker()
    pr = _seed(fake_url)
    run = runs.create(conn, repo=REPO, pr_number=7, head_sha=pr["head"], base_sha=pr["base"])
    assert run is not None
    conn.commit()  # the worker is another process: it must see the run row
    human = Maintainer(fake_url, 7)
    try:
        if failpoint:
            code, _, err = _run(conn, fake_url, run.run_id, tmp_path, failpoint, human, pr["head"])
            assert code == -signal.SIGKILL, err[-3000:]
        restart = Restart.now()
        code, out, err = _run(conn, fake_url, run.run_id, tmp_path, None, human, pr["head"])
        assert code == 0, err[-3000:]
        if failpoint:
            recovery_times(db_url(conn), f"pr:{failpoint}", restart, run_id=run.run_id, workflow_id=run.run_id)
    finally:
        subprocess.run(["docker", "volume", "rm", "-f", *_volumes(run.run_id.replace(":", "-"))], capture_output=True)
    result = json.loads(out.strip().splitlines()[-1])
    assert result["state"] == "APPROVED_AWAITING_HUMAN_MERGE", result
    writes = httpx.get(f"{fake_url}/_fake/journal", timeout=5).json()["writes"]
    assert [w["kind"] for w in writes].count("commit") == 1, writes
    assert [w["kind"] for w in writes].count("comment") == 1, writes  # the proposal, never posted twice
    assert [w["kind"] for w in writes].count("comment_edit") == 1, writes  # the outcome, written exactly once
    # Every failpoint kills inside a step body before its span is written, or between steps: so the replay traces
    # each step exactly once, and the steps that completed before the kill are not traced again.
    spans = read_spans(span_file(tmp_path / "runs" / "traces", run.run_id))
    keys = Counter((sp["workflow_id"], sp["function_id"]) for sp in spans)
    assert [k for k, n in keys.items() if n > 1] == [], spans
    assert "publish_step" in {sp["name"] for sp in spans}
