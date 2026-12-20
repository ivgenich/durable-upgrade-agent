"""On a real Postgres: a statement that runs too long or waits on a lock is the "database did not answer" alert
(statement_timeout and lock_timeout on the alert pass's session), for ddra-alert and ddra-mac alike."""

import threading
from collections.abc import Callable
from types import SimpleNamespace

import psycopg
import pytest

from ddra.alert import cli
from ddra.core.config import Settings
from ddra.mac import cli as mac_cli
from ddra.mac import db_read
from ddra.mac.alerts import Alert
from ddra.storage.db import Conn

pytestmark = pytest.mark.integration


def _sleep(conn: Conn) -> object:
    conn.execute("SELECT pg_sleep(5)")
    raise AssertionError("pg_sleep was not cancelled")


def test_a_slow_statement_is_cancelled_and_is_the_timeout_alert(conn: Conn) -> None:
    url = conn.info.dsn + f" password={conn.info.password}"
    _, down = db_read.summary_or_alert(
        lambda: db_read.summary(url, None, statement_s=1, gather=_sleep),  # type: ignore[arg-type]
        restart="x",
    )
    assert down is not None
    assert down.key == "db:timeout"
    assert "(QueryCanceled)" in down.text


def _held(url: str, run: Callable[[], list[Alert]]) -> list[Alert]:
    """Run `run` while another session holds repair_runs locked; fail (not hang) if it does not return in 20 s."""
    box: list[list[Alert]] = []
    with psycopg.connect(url) as locker:
        locker.execute("LOCK TABLE repair_runs IN ACCESS EXCLUSIVE MODE")
        t = threading.Thread(target=lambda: box.append(run()), daemon=True)
        t.start()
        t.join(20)
        locker.rollback()
    t.join(10)
    assert box, "the alert pass's read did not return while the table was locked"
    return box[0]


def test_ddra_alert_a_held_lock_is_the_timeout_alert(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db_read, "STATEMENT_S", 1.0)
    url = conn.info.dsn + f" password={conn.info.password}"
    settings = Settings(_env_file=None, database_url=url)  # type: ignore[call-arg]
    found = _held(url, lambda: cli.database_alerts(settings))
    assert [a.key for a in found] == ["db:timeout"]
    assert "did not answer in time" in found[0].text


def test_ddra_mac_a_held_lock_is_the_timeout_alert(conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db_read, "STATEMENT_S", 1.0)
    url = conn.info.dsn + f" password={conn.info.password}"
    settings = SimpleNamespace(database_url=url, budget_usd_per_day=None)

    def run() -> list[Alert]:
        _, down = mac_cli._summary_or_why(settings)  # type: ignore[arg-type]
        return [down] if down else []

    found = _held(url, run)
    assert [a.key for a in found] == ["db:timeout"]
