import json
import os
import socket
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.faults import recovery


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def fake_url() -> Iterator[str]:
    """The fake GitHub as its own process, so it outlives the killed service."""
    port = _free_port()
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
        proc.kill()  # a hung fault request would block a graceful shutdown
        proc.wait(5)


KILL_REPEATS = int(os.environ.get("DDRA_KILL_REPEATS", "1"))


@pytest.fixture(autouse=True)
def kill_repeat(request: pytest.FixtureRequest) -> int:
    """Which repetition this is. DDRA_KILL_REPEATS=10 runs every kill test 10 times, each on a fresh DB and fake."""
    return int(getattr(request, "param", 0))


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if KILL_REPEATS > 1 and "kill_repeat" in metafunc.fixturenames:
        metafunc.parametrize("kill_repeat", range(KILL_REPEATS), indirect=True, ids=lambda i: f"rep{i}")


WRITES_LOG_ENV = "DDRA_KILL_WRITES_LOG"


@pytest.fixture(autouse=True)
def github_writes_log(request: pytest.FixtureRequest) -> Iterator[None]:
    """With DDRA_KILL_WRITES_LOG set, append each fake-GitHub test's writes, counted by the fake (not by our ledger),
    as one JSON line: the nightly summary's duplicate-write number comes from these (tests/faults/summary.py)."""
    log_path = os.environ.get(WRITES_LOG_ENV)
    url = request.getfixturevalue("fake_url") if log_path and "fake_url" in request.fixturenames else None
    yield
    if log_path is None or url is None:
        return
    try:
        writes = httpx.get(f"{url}/_fake/journal", timeout=5).json()["writes"]
    except httpx.HTTPError:
        writes = None  # the fake is gone: recorded as unknown, which the summary counts as a failure
    commits = Counter(w["op_key"] for w in writes or [] if w["kind"] == "commit")
    comments = sum(1 for w in writes or [] if w["kind"] == "comment")
    duplicates = None if writes is None else sum(n - 1 for n in commits.values()) + max(comments - 1, 0)
    record = {"test": request.node.nodeid, "commits": sum(commits.values()), "comments": comments}
    with Path(log_path).open("a") as f:
        f.write(json.dumps({**record, "duplicate_writes": duplicates}) + "\n")


@pytest.fixture
def recovery_times(request: pytest.FixtureRequest) -> recovery.Recorder:
    """Call after the restarted process exited: measures recovery (tests/faults/recovery.py) and, with
    DDRA_KILL_WRITES_LOG set, appends it to the sibling times log the summary reads."""

    def measure_and_record(
        database_url: str, kill_point: str, restart: recovery.Restart, *, run_id: str, workflow_id: str | None
    ) -> dict[str, Any]:
        row = recovery.measure(database_url, kill_point, restart, run_id=run_id, workflow_id=workflow_id)
        recovery.record(os.environ.get(WRITES_LOG_ENV), request.node.nodeid, row)
        return row

    return measure_and_record
