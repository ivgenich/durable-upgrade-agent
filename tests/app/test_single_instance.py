"""Two real ddra-serve processes (tests/app/serve_worker.py: the app factory under uvicorn, stub engine) against one
database: the second exits non-zero before it listens; once the running one is killed, a new one starts."""

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from ddra.storage.db import Conn
from tests.helpers import db_url

pytestmark = pytest.mark.integration
ROOT = Path(__file__).parents[2]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start(url: str, port: int) -> subprocess.Popen[bytes]:
    env = os.environ | {"DDRA_WORKER_DATABASE_URL": url}
    return subprocess.Popen(
        [sys.executable, "-m", "tests.app.serve_worker", str(port)],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _wait_healthy(proc: subprocess.Popen[bytes], port: int, timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        assert proc.poll() is None, "the service exited during start-up"
        try:
            if httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=2.0).status_code == 200:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.2)
    raise AssertionError("the service did not become healthy")


def _listening(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def _stop(proc: subprocess.Popen[bytes], sig: int = signal.SIGTERM) -> None:
    if proc.poll() is None:
        proc.send_signal(sig)
        proc.wait(timeout=30)


def test_the_second_process_refuses_and_a_restart_after_the_holder_dies_starts(conn: Conn) -> None:
    url = db_url(conn)
    holder_port, second_port = _free_port(), _free_port()
    holder = _start(url, holder_port)
    second = third = None
    try:
        _wait_healthy(holder, holder_port)
        second = _start(url, second_port)
        _, err = second.communicate(timeout=60)
        assert second.returncode != 0
        assert b"holds the ddra-serve instance lock" in err
        assert b"Traceback" not in err
        assert not _listening(second_port)  # it never bound its port
        assert httpx.get(f"http://127.0.0.1:{holder_port}/healthz", timeout=5.0).status_code == 200

        _stop(holder, signal.SIGKILL)  # no clean shutdown: Postgres drops the lock with the dead connection
        third = _start(url, second_port)
        _wait_healthy(third, second_port)
    finally:
        for proc in (holder, second, third):
            if proc is not None:
                _stop(proc)


def test_a_wrong_password_is_one_line_and_never_shown(conn: Conn) -> None:
    info = conninfo_to_dict(db_url(conn)) | {"password": "s3cr3t-wrong"}
    proc = _start(make_conninfo("", **info), _free_port())
    out, err = proc.communicate(timeout=60)
    assert proc.returncode == 3  # uvicorn's code for a failed start-up
    assert b"DDRA_DATABASE_URL" in err
    assert b"Traceback" not in err
    assert b"s3cr3t" not in out + err
