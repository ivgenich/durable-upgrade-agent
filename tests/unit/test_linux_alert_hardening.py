"""ddra-alert: a channel setting that cannot be used, one of two channels failing, the alert command's environment,
and settings that do not validate."""

import json
import os
import stat
import sys
from collections.abc import Mapping
from io import StringIO
from pathlib import Path

import pytest

from ddra.alert import cli
from ddra.alert.channel import Channel, run_command
from ddra.core.config import Settings
from ddra.mac.alerts import Alert
from ddra.offhost import cli as offhost_cli

FOUND = [Alert("db:unreachable", "database not reachable")]


def _settings() -> Settings:
    """The environment only: no .env, no ~/.config/ddra/ddra.env."""
    return Settings(_env_file=None)  # type: ignore[call-arg]


def _run(env: Mapping[str, str], now: float = 1000.0, pings: list[str] | None = None, **kw: object) -> tuple[int, str]:
    out = StringIO()

    def ping(url: str) -> bool:
        (pings if pings is not None else []).append(url)
        return True

    code = cli.main(
        ["check"],
        env=env,
        settings=_settings,
        out=out,
        collect=lambda _s, _e: FOUND,
        now=lambda: now,
        ping=ping,
    )
    return code, out.getvalue()


@pytest.mark.parametrize(
    ("setting", "value"),
    [("DDRA_ALERT_WEBHOOK_URL", "http://[::1/"), ("DDRA_ALERT_COMMAND", '"x'), ("DDRA_ALERT_HEARTBEAT_URL", "x")],
)
def test_a_bad_channel_setting_fails_every_pass_and_records_nothing(tmp_path: Path, setting: str, value: str) -> None:
    state = tmp_path / "sent.json"
    env = {"DDRA_ALERT_COMMAND": "true", setting: value, "DDRA_ALERT_STATE": str(state)}
    if setting != "DDRA_ALERT_HEARTBEAT_URL":
        env["DDRA_ALERT_HEARTBEAT_URL"] = "http://dead-man.invalid/ping"
    pings: list[str] = []
    for now in (1000.0, 1300.0):  # two passes, 5 minutes apart: the second must not say "nothing due"
        code, out = _run(env, now=now, pings=pings)
        assert code == 1
        assert out == f"ddra-alert: bad {setting}: " + out.split(f"bad {setting}: ", 1)[1]
        assert out.count("\n") == 1
        assert "[::1" not in out
    assert not state.exists() or "db:unreachable" not in state.read_text()
    assert pings == []


def test_a_bad_channel_at_send_time_is_a_failed_send_not_an_exception() -> None:
    calls: list[list[str]] = []

    def run(argv: list[str], _stdin: bytes, _env: Mapping[str, str]) -> int:
        calls.append(argv)
        return 0

    assert Channel(webhook_url="http://[::1/").send("x") is False
    assert Channel(command='"x').send("x", run=run) is False
    assert calls == []


def test_with_two_channels_only_the_failed_one_is_tried_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runs: list[list[str]] = []
    posts: list[str] = []
    state = tmp_path / "sent.json"
    env = {
        "DDRA_ALERT_COMMAND": "notify-me",
        "DDRA_ALERT_WEBHOOK_URL": "https://hooks.example.org/x",
        "DDRA_ALERT_STATE": str(state),
    }

    def run(argv: list[str], _stdin: bytes, _env: Mapping[str, str]) -> int:
        runs.append(argv)
        return 0

    def post(url: str, _body: dict[str, str]) -> int:
        posts.append(url)
        return -1

    real = Channel.send_to

    def send_to(self: Channel, name: str, text: str, **_: object) -> bool:
        return real(self, name, text, run=run, post=post)

    monkeypatch.setattr(Channel, "send_to", send_to)
    outs = [_run(env, now=1000.0 + 300 * i) for i in range(3)]
    assert [code for code, _ in outs] == [1, 1, 1]
    assert runs == [["notify-me"]]
    assert len(posts) == 3
    assert outs[0][1] == "alert sent (command), NOT sent (webhook): database not reachable\n"
    assert outs[1][1] == "alert NOT sent: database not reachable\n"
    assert set(json.loads(state.read_text())) == {"db:unreachable|command"}


def test_the_alert_command_does_not_get_ddras_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dump = tmp_path / "env.json"
    script = tmp_path / "dump-env.py"
    script.write_text(f"import json, os\nopen({str(dump)!r}, 'w').write(json.dumps(dict(os.environ)))\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    secrets = {
        "DDRA_DATABASE_URL": "postgresql://u:hunter2@db/ddra",
        "DDRA_ALERT_WEBHOOK_URL": "https://hooks.example.org/secret",
        "DDRA_ALERT_HEARTBEAT_URL": "https://ping.example.org/secret",
        "DDRA_DATABASE_URL_FILE": "/run/secrets/database-url",
        "ANTHROPIC_API_KEY": "sk-test",
        "ANTHROPIC_API_KEY_FILE": "/run/secrets/key",
    }
    for k, v in {**secrets, "HTTPS_PROXY": "http://proxy:3128", "NTFY_TOKEN": "theirs"}.items():
        monkeypatch.setenv(k, v)
    assert run_command([sys.executable, str(script)], b"", {"DDRA_ALERT_TITLE": "ddra alert"}) == 0
    seen = json.loads(dump.read_text())
    assert not set(secrets) & set(seen)
    assert seen["HTTPS_PROXY"] == "http://proxy:3128"
    assert seen["NTFY_TOKEN"] == "theirs"
    assert seen["PATH"] == os.environ["PATH"]
    assert seen["DDRA_ALERT_TITLE"] == "ddra alert"


def test_settings_that_do_not_validate_are_one_line_and_one_alert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DDRA_BUDGET_USD_PER_DAY", "-1")
    sent = tmp_path / "sent.txt"
    state = tmp_path / "sent.json"
    env = {"DDRA_ALERT_COMMAND": f"sh -c 'cat >> {sent}'", "DDRA_ALERT_STATE": str(state)}
    why = "bad setting: DDRA_BUDGET_USD_PER_DAY: Input should be greater than 0"
    code, out = _run(env)
    assert code == 1
    assert out.splitlines() == [f"ddra-alert: {why}", f"alert: ddra: ddra-alert cannot run its checks, {why}"]
    assert _run(env, now=1300.0)[0] == 1  # the next pass: the line again, the alert not repeated
    assert sent.read_text().count("cannot run") == 1
    off = StringIO()
    assert offhost_cli.main(["copy"], settings=_settings, out=off) == 1
    assert off.getvalue() == f"ddra-offhost: {why}\n"
