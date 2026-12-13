"""Kill a worker at each point, restart it clean, and count side effects from the external ledger."""

import os
import subprocess
import sys
import time
from typing import Any

from spike.common import jsonl
from spike.dbos_kill.settings import KILL_ENV, KILL_POINTS, LEDGER

COUNTED = ("step_one", "step_two", "step_three", "recv_start", "result")


def spawn_worker(wf_id: str, kill_at: str | None) -> int:
    env = {k: v for k, v in os.environ.items() if k != KILL_ENV}
    if kill_at:
        env[KILL_ENV] = kill_at
    cmd = [sys.executable, "-m", "spike.dbos_kill", "worker", wf_id]
    return subprocess.run(cmd, env=env, timeout=120, check=False).returncode


def first_time(events: list[dict[str, Any]], name: str) -> float | None:
    return next((e["t"] for e in events if e["event"] == name), None)


def scenario(kill_at: str, tag: str) -> dict[str, Any]:
    wf_id = f"spike-{kill_at}-{tag}"
    offset = LEDGER.stat().st_size if LEDGER.exists() else 0
    rc_killed = spawn_worker(wf_id, kill_at)
    rc_restart = spawn_worker(wf_id, None)
    events = [e for e in jsonl.read(LEDGER, offset) if e.get("wf") == wf_id]
    counts = {name: sum(e["event"] == name for e in events) for name in COUNTED}
    start, end = first_time(events, "recv_start"), first_time(events, "recv_end")
    wait = round(end - start, 1) if start and end else None
    return {"kill_at": kill_at, "rc_killed": rc_killed, "rc_restart": rc_restart, **counts, "recv_wait_s": wait}


def run_all() -> list[dict[str, Any]]:
    tag = str(int(time.time()))
    return [scenario(point, tag) for point in KILL_POINTS]
