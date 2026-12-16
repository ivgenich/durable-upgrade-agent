"""A run stopped by a gate before any proposal hands the PR over in exactly one comment, also when the process is
killed after the post and before the ledger write (pr.after_handover_post), then restarted. Out-of-process fake
GitHub, real Docker sandbox, DBOS + Postgres, scripted model ($0)."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from ddra.approval import handover
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows import handover_steps
from tests.faults.test_round_kill import FIXTURE, _volumes
from tests.helpers import db_url, declared_bump_lock, require_docker

pytestmark = pytest.mark.integration
REPO = "acme/widget"
OLD_FMT = "'use strict';\nfunction oldFormat(name) {\n  return `Hello, ${name}!`;\n}\nmodule.exports = { oldFormat };\n"
FAILPOINT = "pr.after_handover_post"


@pytest.fixture
def fake_url() -> Iterator[str]:
    """The fake GitHub as its own process, so it outlives the killed service."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    proc = subprocess.Popen([sys.executable, "-m", "tests.fakes.serve", "--port", str(port)])
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                httpx.get(f"{url}/_fake/journal", timeout=0.5)
                break
            except httpx.TransportError:
                time.sleep(0.05)
        yield url
    finally:
        proc.kill()
        proc.wait(5)


def _lock(fmt_range: str) -> str:
    return str(declared_bump_lock("rename-api-fixture", "fmt", fmt_range))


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
    return {"head": seeded["head_sha"], "base": seeded["base_sha"]}


def _run(conn: Conn, url: str, run_id: str, work: Path, failpoint: str | None) -> tuple[int, str, str]:
    env = {k: v for k, v in os.environ.items() if k != "DDRA_FAILPOINT"}
    if failpoint:
        env["DDRA_FAILPOINT"] = failpoint
    argv = [sys.executable, "-m", "tests.e2e.handover_worker", db_url(conn), url, run_id, str(work / "runs")]
    out_path, err_path = work / f"{failpoint}.out", work / f"{failpoint}.err"
    with out_path.open("w") as out, err_path.open("w") as err:
        done = subprocess.run(argv, env=env, stdout=out, stderr=err, text=True, timeout=300, check=False)
    return done.returncode, out_path.read_text(), err_path.read_text()


def test_a_kill_after_the_hand_over_post_still_leaves_one_comment(conn: Conn, fake_url: str, tmp_path: Path) -> None:
    require_docker()
    pr = _seed(fake_url)
    run = runs.create(conn, repo=REPO, pr_number=7, head_sha=pr["head"], base_sha=pr["base"])
    assert run is not None
    conn.commit()  # the worker is another process: it must see the run row
    try:
        code, _, err = _run(conn, fake_url, run.run_id, tmp_path, FAILPOINT)
        assert code == -signal.SIGKILL, err[-3000:]
        killed = ledger.get(conn, handover_steps.op_key(run.run_id))
        assert killed is not None
        assert killed.status is Status.INTENT  # posted, the ledger not updated: the case under test
        code, out, err = _run(conn, fake_url, run.run_id, tmp_path, None)
        assert code == 0, err[-3000:]
    finally:
        subprocess.run(["docker", "volume", "rm", "-f", *_volumes(run.run_id.replace(":", "-"))], capture_output=True)
    result = json.loads(out.strip().splitlines()[-1])
    assert result["state"] == "NEEDS_HUMAN", result
    assert result["reason"] == "empty_catch_added", result
    writes = httpx.get(f"{fake_url}/_fake/journal", timeout=5).json()["writes"]
    assert [w["kind"] for w in writes].count("comment") == 1, writes  # the hand-over, never posted twice
    assert [w["kind"] for w in writes].count("commit") == 0, writes  # nothing pushed
    comments = httpx.get(f"{fake_url}/_fake/pull", params={"repo": REPO, "number": 7}, timeout=5).json()["comments"]
    ours = [c["body"] for c in comments if c["body"].startswith(f"<!-- ddra:handover run={run.run_id} instance=")]
    assert len(ours) == 1, comments
    assert "Reason: `empty_catch_added`" in ours[0]
    assert "catch (e) {}" in ours[0]  # the patch, folded away under the not-pushed label
    assert handover.NOT_PUSHED in ours[0]
    assert "/ddra approve" not in ours[0]
    entry = ledger.get(conn, handover_steps.op_key(run.run_id))
    assert entry is not None
    assert entry.status is Status.CONFIRMED
