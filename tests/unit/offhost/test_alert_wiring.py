"""The alert jobs: ddra-alert (Linux) sends a stale-copy alert and prints "not configured" as a warning only; the
Mac's `ddra-mac alert` sends the stale-copy alert too."""

import io
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from ddra.alert import cli as alert_cli
from ddra.alert import host_checks
from ddra.core.config import Settings
from ddra.mac import cli as mac_cli
from ddra.mac import report
from ddra.offhost import status

H = 3600.0


def test_host_checks_alert_on_a_stale_copy_and_only_warn_when_none_is_configured(tmp_path: Path) -> None:
    (tmp_path / "ddra-1.dump").write_bytes(b"x")  # a fresh local backup: no "no backup" alert
    env = {"DDRA_BACKUP_DIR": str(tmp_path)}
    assert host_checks.check(env) == []
    assert host_checks.warnings(env) == [status.NOT_CONFIGURED]
    status.record_ok(tmp_path, name="a.enc", size=1, sha256="x", now=time.time() - 40 * H)
    assert [a.key for a in host_checks.check(env)] == [
        f"offhost:{time.strftime('%Y-%m-%d', time.gmtime(time.time() - 40 * H))}"
    ]
    assert host_checks.check({**env, "DDRA_BACKUP_COPY_MAX_AGE_H": "48"}) == []
    assert host_checks.warnings(env) == []


def test_ddra_alert_prints_the_warning_but_sends_nothing_for_it(tmp_path: Path) -> None:
    env = {"DDRA_ALERT_COMMAND": "true", "DDRA_ALERT_STATE": str(tmp_path / "s.json"), "DDRA_BACKUP_DIR": str(tmp_path)}
    out = io.StringIO()
    code = alert_cli.main(["check"], env=env, settings=Settings, out=out, collect=lambda _s, _e: [])
    assert code == 0
    assert out.getvalue() == f"warning: {status.NOT_CONFIGURED}\nddra-alert: nothing due\n"


def _record(sent: list[list[str]], argv: list[str]) -> int:
    sent.append(argv)
    return 0


def test_ddra_mac_alert_sends_a_stale_copy_alert(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_cli, "_summary", lambda _s, **_: report.Summary())
    status.record_ok(tmp_path, name="a.enc", size=1, sha256="x", now=time.time() - 40 * H)
    sent: list[list[str]] = []
    out = io.StringIO()
    code = mac_cli.main(
        ["alert"],
        settings=lambda: SimpleNamespace(
            database_url="x", budget_usd_per_day=None, backup_copy_max_age_h=36.0, alert_waiting_h=6.0
        ),  # type: ignore[arg-type,return-value]
        out=out,
        osascript=lambda argv: _record(sent, argv),
        alert_log=lambda: tmp_path / "sent.json",
        backups_dir=lambda: tmp_path,
    )
    assert code == 0
    assert "alert: ddra: last good off-host backup copy is 40 h old (limit 36 h)." in out.getvalue()
    assert len(sent) == 2  # the copy alert and "no heartbeat" (the stand-in summary has none)
