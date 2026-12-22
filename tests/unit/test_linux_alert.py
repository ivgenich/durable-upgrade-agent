"""`ddra-alert`: the Mac checks plus /healthz, sent through a stub command and a stub webhook (real processes and a
real local HTTP server, no outside service)."""

import json
import stat
import threading
from collections.abc import Iterator, Mapping
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
from pathlib import Path
from typing import ClassVar

import pytest

from ddra.alert import cli, healthz
from ddra.alert.channel import Channel
from ddra.core.config import Settings
from ddra.mac.alerts import Alert


class _Stub(BaseHTTPRequestHandler):
    """Answers GET /healthz with `status`/`body`, and records every POST body."""

    status: ClassVar[int] = 200
    body: ClassVar[object] = {"status": "ok", "failing": []}
    posts: ClassVar[list[tuple[str, bytes]]] = []
    hosts: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        type(self).hosts.append(self.headers.get("Host", ""))
        data = json.dumps(self.body).encode()
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        type(self).posts.append((self.path, self.rfile.read(length)))
        self.send_response(204 if self.path == "/hook" else 500)
        self.end_headers()

    def log_message(self, *_: object) -> None:
        return


@pytest.fixture
def server() -> Iterator[str]:
    _Stub.status, _Stub.body, _Stub.posts, _Stub.hosts = 200, {"status": "ok", "failing": []}, [], []
    httpd = HTTPServer(("127.0.0.1", 0), _Stub)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _stub_command(tmp_path: Path, exit_code: int = 0) -> tuple[str, Path]:
    """A notifier script that appends its title and stdin to a file, adding nothing: the newline must come from us."""
    out = tmp_path / "sent.txt"
    script = tmp_path / "notify.sh"
    script.write_text(f'#!/bin/sh\n{{ printf "%s|" "$DDRA_ALERT_TITLE"; cat; }} >> "{out}"\nexit {exit_code}\n')
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script), out


def _run(env: Mapping[str, str], found: list[Alert], now: float = 1000.0) -> tuple[int, str]:
    out = StringIO()
    code = cli.main(["check"], env=env, settings=Settings, out=out, collect=lambda _s, _e: found, now=lambda: now)
    return code, out.getvalue()


def test_healthz_ok_is_no_alert_and_sends_a_loopback_host(server: str) -> None:
    assert healthz.check(f"{server}/healthz") is None
    assert _Stub.hosts == ["127.0.0.1"]  # the service refuses any other Host on /healthz


def test_healthz_503_names_the_failing_checks(server: str) -> None:
    _Stub.status, _Stub.body = 503, {"status": "failing", "failing": ["drain_loop", "database"]}
    alert = healthz.check(f"{server}/healthz")
    assert alert == Alert("healthz:database, drain_loop", "ddra: /healthz answered 503, failing: database, drain_loop")


def test_healthz_not_answering_is_an_alert() -> None:
    alert = healthz.check("http://127.0.0.1:9/healthz")  # discard port: nothing listens
    assert alert is not None
    assert alert.key == "healthz:unreachable"


def test_command_gets_the_text_on_stdin_and_repeats_are_held_back(tmp_path: Path) -> None:
    command, sent = _stub_command(tmp_path)
    env = {"DDRA_ALERT_COMMAND": command, "DDRA_ALERT_STATE": str(tmp_path / "state" / "sent.json")}
    found = [Alert("stuck:r1", "Run stuck in RUNNING for 2.5 h: r1")]
    assert _run(env, found) == (0, "alert: Run stuck in RUNNING for 2.5 h: r1\n")
    assert sent.read_text() == "ddra alert|Run stuck in RUNNING for 2.5 h: r1\n"
    code, out = _run(env, found, now=1000.0 + 60)
    assert (code, out) == (0, "ddra-alert: nothing due\n")
    assert sent.read_text().count("stuck") == 1


def test_webhook_gets_json_and_the_url_is_never_printed(tmp_path: Path, server: str) -> None:
    env = {"DDRA_ALERT_WEBHOOK_URL": f"{server}/hook", "DDRA_ALERT_STATE": str(tmp_path / "sent.json")}
    code, out = _run(env, [Alert("down:never", "No heartbeat")])
    assert code == 0
    assert [(path, json.loads(body)) for path, body in _Stub.posts] == [("/hook", {"text": "ddra alert: No heartbeat"})]
    assert server not in out


def test_a_failed_send_exits_1_and_is_tried_again_next_time(tmp_path: Path, server: str) -> None:
    command, sent = _stub_command(tmp_path, exit_code=3)
    state = tmp_path / "sent.json"
    env = {"DDRA_ALERT_COMMAND": command, "DDRA_ALERT_STATE": str(state)}
    found = [Alert("db:unreachable", "database not reachable")]
    assert _run(env, found) == (1, "alert NOT sent: database not reachable\n")
    assert not state.exists()  # nothing sent: nothing recorded, so nothing written
    assert _run(env, found, now=1060.0)[0] == 1  # not held back: it was never delivered
    assert sent.read_text().count("database") == 2
    hook = {"DDRA_ALERT_WEBHOOK_URL": f"{server}/broken", "DDRA_ALERT_STATE": str(tmp_path / "other.json")}
    assert _run(hook, found)[0] == 1  # HTTP 500 from the webhook


def test_no_channel_is_an_error(tmp_path: Path) -> None:
    code, out = _run({"DDRA_ALERT_STATE": str(tmp_path / "s.json")}, [])
    assert code == 1
    assert "no channel" in out


def test_test_command_sends_at_once(tmp_path: Path) -> None:
    command, sent = _stub_command(tmp_path)
    out = StringIO()
    assert cli.main(["test"], env={"DDRA_ALERT_COMMAND": command}, out=out) == 0
    assert sent.read_text() == f"ddra alert|{cli.TEST_TEXT}\n"
    assert out.getvalue().startswith("sent (command ")


def test_gather_adds_healthz_to_the_database_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "database_alerts", lambda _s: [Alert("down:never", "No heartbeat")])
    seen: list[str] = []

    def health(url: str, _github_after_h: float) -> list[Alert]:
        seen.append(url)
        return [Alert("healthz:unreachable", "no answer")]

    found = cli.gather(Settings(), {"DDRA_HEALTHZ_URL": "http://ddra:8000/healthz"}, health)
    assert [a.key for a in found] == ["down:never", "healthz:unreachable"]
    assert seen == ["http://ddra:8000/healthz"]
    cli.gather(Settings(), {}, health)
    assert seen[-1] == healthz.DEFAULT_URL


def test_the_channel_description_names_no_url() -> None:
    channel = Channel("mail -s ddra-alert ops@example.org", "https://hooks.example.org/secret-path")
    assert channel.describe() == "command mail, webhook"
