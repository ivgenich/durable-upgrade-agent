"""`ddra-mac alert | notify | report` with the database down (a closed local port): no database is needed."""

import io
import socket
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest

from ddra.mac import cli, db_read


def _settings() -> SimpleNamespace:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return SimpleNamespace(
        database_url=f"postgresql://x@127.0.0.1:{port}/ddra", budget_usd_per_day=2.0, backup_copy_max_age_h=36.0
    )


def _run(cmd: str, log: Path, sent: list[list[str]]) -> tuple[int, str]:
    out = io.StringIO()
    settings = _settings()

    def osascript(argv: list[str]) -> int:
        sent.append(argv)
        return 0

    rc = cli.main(
        [cmd],
        settings=lambda: settings,  # type: ignore[arg-type,return-value]
        out=out,
        osascript=osascript,
        alert_log=lambda: log,
        backups_dir=lambda: log.parent,  # no off-host record there: no copy alert
    )
    return rc, out.getvalue()


def test_alert_sends_once_then_respects_the_repeat_limit(tmp_path: Path) -> None:
    sent: list[list[str]] = []
    rc, text = _run("alert", tmp_path / "sent.json", sent)
    assert rc == 0
    assert len(sent) == 1
    assert "database not reachable (OperationalError)" in text
    assert "ddra-mac install" in text
    rc, text = _run("alert", tmp_path / "sent.json", sent)
    assert rc == 0
    assert len(sent) == 1
    assert text == ""


def test_notify_and_report_say_it_too(tmp_path: Path) -> None:
    sent: list[list[str]] = []
    rc, text = _run("notify", tmp_path / "sent.json", sent)
    assert rc == 0
    assert len(sent) == 1
    assert text.startswith("sent: ddra: database not reachable")
    rc, text = _run("report", tmp_path / "sent.json", sent)
    assert rc == 1
    assert "database not reachable" in text
    assert len(sent) == 1


def test_a_wrong_password_names_the_setting_not_postgres(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(_settings: object, **_: object) -> None:
        raise psycopg.OperationalError('connection failed: FATAL:  password authentication failed for user "ddra"')

    monkeypatch.setattr(cli, "_summary", refused)
    sent: list[list[str]] = []
    rc, text = _run("alert", tmp_path / "sent.json", sent)
    assert rc == 0
    assert len(sent) == 1
    assert "check DDRA_DATABASE_URL" in text
    assert "Start Postgres" not in text


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (db_read.ReadTimeoutError("no answer"), "service: database did not answer in time (ReadTimeoutError)"),
        (psycopg.OperationalError("connection refused"), "service: database not reachable (OperationalError)"),
    ],
)
def test_status_tells_a_slow_database_from_an_unreachable_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception, said: str
) -> None:
    def fail(_settings: object, **_: object) -> None:
        raise error

    monkeypatch.setattr(cli, "_summary", fail)
    out = io.StringIO()
    rc = cli.main(
        ["status"],
        settings=_settings,  # type: ignore[arg-type]
        out=out,
        launchctl=lambda _argv: (113, ""),
        backups_dir=lambda: tmp_path,
    )
    assert rc == 0
    assert said in out.getvalue()
