"""Kill a repair round at each failpoint, restart, and check: same patch, and one usage row per PAID call.

Needs Postgres (DDRA_TEST_DATABASE_URL) and Docker. The model is scripted, so it costs $0.
"""

import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from ddra.core.images import NODE_IMAGE
from ddra.storage.db import Conn
from tests.faults.recovery import Recorder, Restart
from tests.helpers import require_docker

pytestmark = pytest.mark.integration
FIXTURE = Path(__file__).parents[1] / "fixtures" / "rename_api"
IMAGE = NODE_IMAGE  # pinned by digest, as every image that runs repository code


def _docker_ok() -> bool:
    return (
        shutil.which("docker") is not None and subprocess.run(["docker", "info"], capture_output=True).returncode == 0
    )


def _db_url(conn: Conn) -> str:
    i = conn.info
    return f"postgresql://{i.user}:{i.password}@{i.host}:{i.port}/{i.dbname}"


def _spec(tmp_path: Path, run_id: str) -> dict[str, Any]:
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE, repo)
    return {
        "run_id": run_id,
        "repo_dir": str(repo),
        "snapshot_dir": str(tmp_path / "snapshot"),
        "image": IMAGE,
        "test_cmd": "npm test",
        "package": "fmt",
        "old_version": "1.4.0",
        "new_version": "2.0.0",
        "max_usd": 1.0,
    }


def _worker(conn: Conn, spec: dict[str, Any], failpoint: str | None) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "DDRA_FAILPOINT"}
    if failpoint:
        env["DDRA_FAILPOINT"] = failpoint
    argv = [sys.executable, "-m", "tests.faults.round_worker", _db_url(conn), f"wf-{spec['run_id']}", json.dumps(spec)]
    return subprocess.run(argv, env=env, capture_output=True, text=True, timeout=300, check=False)


def _seed_run(conn: Conn, run_id: str) -> None:
    conn.execute(
        "INSERT INTO repair_runs (run_id, repo, pr_number, initial_head_sha, base_sha, state)"
        " VALUES (%s, 'acme/widget', 1, 'h', 'b', 'REPAIRING')",
        (run_id,),
    )
    conn.commit()


# Rows expected per failpoint. The script has 4 turns; a kill fires during turn 1's step.
#   None / after_first_check: no model call was in flight, so 4 calls are paid and 4 rows written.
#   before_usage_recorded: turn 1 was paid, then killed before its row committed; the restart pays turn 1 again.
#     5 calls were paid but only 4 rows exist: the one gap no in-process bookkeeping can close (the API bills
#     even if we die before writing anything); bounded by one call per crash.
#   after_model_call: turn 1 was paid AND its row committed, then killed before DBOS recorded the step; the
#     restart pays turn 1 again under a new request id, so 5 paid calls -> 5 rows, two of them for turn 1.
EXPECTED_ROWS = {None: 4, "round.after_first_check": 4, "round.before_usage_recorded": 4, "round.after_model_call": 5}


@pytest.mark.parametrize("failpoint", list(EXPECTED_ROWS))
def test_round_survives_kill(conn: Conn, tmp_path: Path, failpoint: str | None, recovery_times: Recorder) -> None:
    require_docker()
    run_id = f"kill{abs(hash(failpoint)) % 10_000:04d}"
    _seed_run(conn, run_id)
    spec = _spec(tmp_path, run_id)
    try:
        if failpoint:
            killed = _worker(conn, spec, failpoint)
            assert killed.returncode == -signal.SIGKILL, killed.stderr[-2000:]
        restart = Restart.now()
        done = _worker(conn, spec, None)
        assert done.returncode == 0, done.stderr[-3000:]
        if failpoint:
            recovery_times(_db_url(conn), f"round:{failpoint}", restart, run_id=run_id, workflow_id=f"wf-{run_id}")
        result = json.loads(done.stdout.strip().splitlines()[-1])
    finally:
        subprocess.run(["docker", "volume", "rm", "-f", *_volumes(run_id)], capture_output=True)
    assert result["outcome"] == "done"
    assert list(result["patch"]) == ["src/greet.js"]
    rows = conn.execute(
        "SELECT call_key, count(*) FROM usage_records WHERE run_id = %s GROUP BY call_key ORDER BY call_key", (run_id,)
    ).fetchall()
    per_turn = {str(k).rsplit(":", 1)[1]: cast(int, n) for k, n in rows}
    assert sum(per_turn.values()) == EXPECTED_ROWS[failpoint]
    assert per_turn == {"1": EXPECTED_ROWS[failpoint] - 3, "2": 1, "3": 1, "4": 1}  # only turn 1 can be paid twice


def _volumes(run_id: str) -> list[str]:
    out = subprocess.run(["docker", "volume", "ls", "-q", "--filter", "label=ddra=1"], capture_output=True, text=True)
    return [v for v in out.stdout.split() if run_id in v]
