import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator

import httpx
import pytest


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
