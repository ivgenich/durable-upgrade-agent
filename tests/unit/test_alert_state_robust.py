"""The alert passes keep sending when their state file is broken or cannot be written, and a malformed
DDRA_HEALTHZ_URL is reported up front: bad input never stops a pass before its alerts go out."""

import io
import os
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from ddra.alert import cli, healthz
from ddra.alert.channel import Channel
from ddra.core.config import Settings
from ddra.mac import cli as mac_cli
from ddra.mac.alerts import Alert

FOUND = [Alert("db:unreachable", "database not reachable"), Alert("disk:/", "disk nearly full")]
needs_non_root = pytest.mark.skipif(os.geteuid() == 0, reason="root can write a read-only folder")


def _settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


def _sent(monkeypatch: pytest.MonkeyPatch, *, ok: bool = True) -> list[str]:
    sent: list[str] = []

    def send_to(_self: Channel, _name: str, text: str, **_: object) -> bool:
        sent.append(text)
        return ok

    monkeypatch.setattr(Channel, "send_to", send_to)
    return sent


def _check(state: Path, env: dict[str, str] | None = None) -> tuple[int, str]:
    out = io.StringIO()
    env = {"DDRA_ALERT_COMMAND": "true", "DDRA_ALERT_STATE": str(state), **(env or {})}
    rc = cli.main(["check"], env=env, settings=_settings, out=out, collect=lambda _s, _e: FOUND, now=lambda: 1.0)
    return rc, out.getvalue()


def _read_only(folder: Path) -> Path:
    folder.mkdir()
    folder.chmod(0o500)
    return folder / "sent.json"


@needs_non_root
def test_an_unwritable_state_file_still_sends_every_alert_then_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _sent(monkeypatch)
    rc, text = _check(_read_only(tmp_path / "ro"))
    assert rc == 1
    assert sent[:2] == ["database not reachable", "disk nearly full"]  # the later one is sent too
    assert len(sent) == 3
    assert sent[2].startswith("ddra: alert state cannot be written (PermissionError)")
    assert "ddra-alert: alert state cannot be written (PermissionError)" in text


@needs_non_root
def test_an_unwritable_state_file_after_a_failed_send_does_not_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _sent(monkeypatch, ok=False)
    rc, text = _check(_read_only(tmp_path / "ro"))
    assert rc == 1
    assert sent == ["database not reachable", "disk nearly full"]
    assert "alert NOT sent: disk nearly full" in text


@pytest.mark.parametrize("raw", ["[]", '{"db:unreachable|command": "soon"}', "not json", '"x"'])
def test_a_malformed_state_file_is_read_as_empty_with_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    sent = _sent(monkeypatch)
    state = tmp_path / "sent.json"
    state.write_text(raw)
    rc, text = _check(state)
    assert rc == 0
    assert sent == ["database not reachable", "disk nearly full"]
    assert text.startswith(f"warning: alert state {state} is not ")
    rc, _ = _check(state)  # rewritten as a good log: the repeat limit works again
    assert rc == 0
    assert len(sent) == 2


@pytest.mark.parametrize("url", ["http://[::1", "ftp://ddra/healthz", "not a url", "127.0.0.1:8000/healthz"])
def test_a_malformed_healthz_url_is_a_healthz_alert_and_the_rest_still_go_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    """A typo in DDRA_HEALTHZ_URL must not silence the other alerts: it is one failed /healthz check."""
    sent = _sent(monkeypatch)
    monkeypatch.setattr(cli, "database_alerts", lambda _s: FOUND)
    out = io.StringIO()
    env = {"DDRA_ALERT_COMMAND": "true", "DDRA_ALERT_STATE": str(tmp_path / "sent.json"), "DDRA_HEALTHZ_URL": url}
    rc = cli.main(["check"], env=env, settings=_settings, out=out, now=lambda: 1.0)
    assert rc == 0
    assert sent[:2] == ["database not reachable", "disk nearly full"]
    assert len(sent) == 3
    assert sent[2].startswith("ddra: /healthz did not answer (")


@pytest.mark.parametrize(
    ("url", "why"), [("http://[::1", "InvalidURL"), ("not a url", "UnsupportedProtocol"), ("http://", "")]
)
def test_healthz_check_turns_a_malformed_url_into_a_failed_check(url: str, why: str) -> None:
    found = healthz.check(url)
    assert found is not None
    assert found.key == "healthz:unreachable"
    assert why in found.text


# --- the Mac's `ddra-mac alert` --------------------------------------------------------------------------------


def _mac_alert(log: Path, shown: list[str]) -> tuple[int, str]:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    settings = SimpleNamespace(  # a closed port: the database-down alert
        database_url=f"postgresql://x@127.0.0.1:{port}/ddra", budget_usd_per_day=2.0, backup_copy_max_age_h=36.0
    )

    def osascript(argv: list[str]) -> int:
        shown.append(" ".join(argv))
        return 0

    out = io.StringIO()
    rc = mac_cli.main(
        ["alert"],
        settings=lambda: settings,  # type: ignore[arg-type,return-value]
        out=out,
        osascript=osascript,
        alert_log=lambda: log,
        backups_dir=lambda: log.parent.parent,
    )
    return rc, out.getvalue()


@needs_non_root
def test_mac_an_unwritable_sent_log_still_shows_the_alert_then_says_so(tmp_path: Path) -> None:
    shown: list[str] = []
    rc, text = _mac_alert(_read_only(tmp_path / "ro"), shown)
    assert rc == 1
    assert len(shown) == 2
    assert "database not reachable" in shown[0]
    assert "alert state cannot be written" in shown[1]
    assert "ddra-mac: alert state cannot be written (PermissionError)" in text


def test_mac_a_malformed_sent_log_is_read_as_empty(tmp_path: Path) -> None:
    (tmp_path / "state").mkdir()
    log = tmp_path / "state" / "sent.json"
    log.write_text("[]")
    shown: list[str] = []
    rc, text = _mac_alert(log, shown)
    assert rc == 0
    assert len(shown) == 1
    assert text.startswith(f"warning: alert state {log} is not a JSON object of times")
