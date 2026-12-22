"""The author check before the push, replayed: an output recorded before the check existed replays as it was (the run
goes on), and a recorded refusal stays one. A real DBOS run in a worker process, killed and recovered."""

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration


def _worker(tmp: Path, mode: str) -> subprocess.Popen[str]:
    url = f"sqlite:///{tmp / 'dbos.sqlite'}"
    argv = [sys.executable, "-m", "tests.integration.author_replay_worker", url, "wf-1", str(tmp), mode]
    return subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


@pytest.mark.parametrize(("start", "blocked"), [("start-old", None), ("start-new", "not_a_bump_pr")])
def test_the_recorded_answer_is_replayed(tmp_path: Path, start: str, blocked: str | None) -> None:
    run = _worker(tmp_path, start)
    deadline = time.time() + 60
    while not (tmp_path / "parked").exists():
        assert run.poll() is None, run.communicate()[1][-3000:]
        assert time.time() < deadline, "the run never parked"
        time.sleep(0.1)
    run.send_signal(signal.SIGKILL)
    run.wait(10)
    resumed = _worker(tmp_path, "resume")
    out, err = resumed.communicate(timeout=120)
    assert resumed.returncode == 0, err[-3000:]
    assert json.loads(out.strip().splitlines()[-1]) == {"blocked": blocked}
