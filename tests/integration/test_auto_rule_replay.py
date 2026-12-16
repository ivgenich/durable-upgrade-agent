"""Changing DDRA_AUTO_RULE while a run is in flight (workflows/auto_route.py, dbos_setup.py): the resumed run's
replay meets a step it did not record and DBOS stops it, before any push. Each case is a real DBOS run in a worker
process (auto_rule_worker.py), killed in its durable wait and recovered with the other setting. SQLite system
database: needs neither Postgres nor Docker."""

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration


def _worker(tmp: Path, setting: str, canary: str, mode: str) -> subprocess.Popen[str]:
    url = f"sqlite:///{tmp / 'dbos.sqlite'}"
    argv = [sys.executable, "-m", "tests.integration.auto_rule_worker", url, "wf-1", setting, canary, str(tmp), mode]
    return subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _run(tmp: Path, before: str, after: str, canary: str) -> dict[str, object]:
    first = _worker(tmp, before, canary, "start")
    deadline = time.time() + 60
    while not (tmp / "parked").exists():
        assert first.poll() is None, first.communicate()[1][-3000:]
        assert time.time() < deadline, "the run never parked"
        time.sleep(0.1)
    first.send_signal(signal.SIGKILL)
    first.wait(10)
    second = _worker(tmp, after, canary, "resume")
    out, err = second.communicate(timeout=120)
    assert second.returncode == 0, err[-3000:]
    return dict(json.loads(out.strip().splitlines()[-1]))


def _count(tmp: Path, name: str) -> int:
    path = tmp / name
    return len(path.read_text().splitlines()) if path.exists() else 0


def test_control_the_same_setting_resumes_and_follows_the_recorded_route(tmp_path: Path) -> None:
    assert _run(tmp_path, "pristine_canary", "pristine_canary", "passed") == {
        "result": {"policy": "approve_first", "rule": "auto_rule_canary_not_failed"}
    }
    assert _count(tmp_path, "deciding") == 1  # recorded once, replayed from the record
    assert _count(tmp_path, "published") == 0


@pytest.mark.parametrize(
    ("before", "after", "canary"),
    [
        ("off", "pristine_canary", "failed"),  # recorded without the deciding step; the replay now calls it
        ("pristine_canary", "off", "failed"),  # recorded `auto` after a passing rule; the replay skips the step
        ("pristine_canary", "off", "passed"),
    ],
)
def test_a_setting_changed_mid_run_stops_the_replay_with_no_push(
    tmp_path: Path, before: str, after: str, canary: str
) -> None:
    found = _run(tmp_path, before, after, canary)
    assert found == {"error": "DBOSUnexpectedStepError"}
    assert _count(tmp_path, "published") == 0
