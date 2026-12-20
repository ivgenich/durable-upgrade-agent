"""ddra-alert: an alert is recorded only after its send worked, so a pass stopped half-way (Ctrl-C, systemd's SIGTERM
at TimeoutStartSec) leaves it for the next pass; and the sends stay inside the pass's time budget."""

import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path

import pytest

from ddra.alert import cli
from ddra.alert.channel import Channel, post_json
from ddra.core.config import Settings
from ddra.mac.alerts import Alert

FOUND = [Alert("db:unreachable", "database not reachable"), Alert("down:never", "No heartbeat")]


def _settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


def _recorded(state: Path) -> set[str]:
    return set(json.loads(state.read_text())) if state.exists() else set()


def test_an_interrupted_send_leaves_that_alert_unrecorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = tmp_path / "sent.json"

    def send_to(_self: Channel, _name: str, text: str, **_: object) -> bool:
        if "heartbeat" in text:
            raise KeyboardInterrupt
        return True

    monkeypatch.setattr(Channel, "send_to", send_to)
    env = {"DDRA_ALERT_COMMAND": "true", "DDRA_ALERT_STATE": str(state)}
    with pytest.raises(KeyboardInterrupt):
        cli.main(["check"], env=env, settings=_settings, out=StringIO(), collect=lambda _s, _e: FOUND, now=lambda: 1.0)
    assert _recorded(state) == {"db:unreachable|command"}  # sent before the interrupt; the other one was not


def test_sigterm_during_a_send_records_nothing(tmp_path: Path) -> None:
    """The real tool in its own process group, stopped as systemd stops a unit: SIGTERM to every process in it (the
    notifier too), which ends Python at once."""
    started, state = tmp_path / "started", tmp_path / "sent.json"
    notifier = tmp_path / "slow.sh"
    notifier.write_text(f'#!/bin/sh\ntouch "{started}"\nexec sleep 5\n')
    notifier.chmod(0o755)
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "DDRA_ENV_FILES": "none",
        "DDRA_DATABASE_URL": "postgresql://u@127.0.0.1:1/x",  # nothing listens: the database-down alert
        "DDRA_HEALTHZ_URL": "http://127.0.0.1:9/healthz",
        "DDRA_ALERT_COMMAND": str(notifier),
        "DDRA_ALERT_STATE": str(state),
    }
    code = "import sys; from ddra.alert.cli import main; sys.exit(main(['check']))"
    proc = subprocess.Popen([sys.executable, "-c", code], env=env, cwd=tmp_path, start_new_session=True)
    try:
        deadline = time.monotonic() + 30
        while not started.exists() and time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.05)
        assert started.exists(), "the notifier never started"
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=10)
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
    assert _recorded(state) == set()


def test_the_sends_stop_at_the_pass_budget(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]
    sends: list[str] = []

    def send_to(_self: Channel, _name: str, text: str, **_: object) -> bool:
        sends.append(text)
        clock[0] += 10.0  # each send runs to its 10 s deadline
        return True

    def collect(_s: Settings, _e: object) -> list[Alert]:
        clock[0] += 50.0  # a slow database and /healthz
        return [Alert(f"stuck:r{i}", f"run {i} stuck") for i in range(6)]

    monkeypatch.setattr(Channel, "send_to", send_to)
    state = tmp_path / "sent.json"
    out = StringIO()
    code = cli.main(["check"], env={"DDRA_ALERT_COMMAND": "true", "DDRA_ALERT_STATE": str(state)},
                    settings=_settings, out=out, collect=collect, now=lambda: 1.0,
                    clock=lambda: clock[0])  # fmt: skip
    assert code == 1
    assert sends == ["run 0 stuck", "run 1 stuck", "run 2 stuck", "run 3 stuck"]  # sends at 50, 60, 70, 80 s
    assert clock[0] <= cli.PASS_BUDGET_S
    assert _recorded(state) == {f"stuck:r{i}|command" for i in range(4)}
    assert out.getvalue().count("left for the next pass") == 2


class _Drip(BaseHTTPRequestHandler):
    """Answers one byte every 0.2 s: never quiet for long enough to trip a per-phase timeout of 0.5 s."""

    def do_POST(self) -> None:
        for byte in b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n":
            try:
                self.wfile.write(bytes([byte]))
            except OSError:
                return
            time.sleep(0.2)

    def log_message(self, *_: object) -> None:
        return


@pytest.fixture
def drip() -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Drip)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/hook"
    httpd.shutdown()
    httpd.server_close()


def test_a_webhook_send_gives_up_at_its_deadline(drip: str) -> None:
    began = time.monotonic()
    assert post_json(drip, {"text": "x"}, deadline_s=0.5) == -1
    assert time.monotonic() - began < 2
