"""The lock connection (storage/lock_conn.py): server-side options when Postgres takes them, and one retry without
them when a pooler such as PgBouncer refuses the `options` startup parameter."""

from typing import Any

import psycopg
import pytest

from ddra.storage import lock_conn


def _record(monkeypatch: pytest.MonkeyPatch, fail_with: Exception | None) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def connect(url: str, **kwargs: Any) -> str:
        calls.append(kwargs)
        if fail_with is not None and "options" in kwargs:
            raise fail_with
        return "conn"

    monkeypatch.setattr(psycopg, "connect", connect)
    return calls


def test_options_are_sent_when_postgres_takes_them(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _record(monkeypatch, None)
    assert lock_conn.connect_for_lock("postgresql://x", "ddra-serve-lock") == "conn"  # type: ignore[comparison-overlap]
    assert len(calls) == 1
    assert calls[0]["options"] == lock_conn.SERVER_OPTIONS
    assert (calls[0]["tcp_user_timeout"], calls[0]["application_name"]) == (60000, "ddra-serve-lock")


def test_a_pooler_refusing_options_gets_one_retry_without_them(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    refusal = psycopg.OperationalError("connection failed: ERROR:  unsupported startup parameter: options")
    calls = _record(monkeypatch, refusal)
    monkeypatch.setattr(lock_conn, "_warned", set())
    assert lock_conn.connect_for_lock("postgresql://x", "ddra-serve-lock") == "conn"  # type: ignore[comparison-overlap]
    assert len(calls) == 2
    assert "options" not in calls[1]
    assert calls[1]["keepalives"] == 1  # the client end keeps its keepalives
    assert "server-side keepalives" in caplog.text
    lock_conn.connect_for_lock("postgresql://x", "ddra-serve-lock")
    assert len(caplog.messages) == 1  # said once per lock: the status check connects on every pass


def test_any_other_connect_error_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _record(monkeypatch, psycopg.OperationalError('password authentication failed for user "x"'))
    with pytest.raises(psycopg.OperationalError, match="password"):
        lock_conn.connect_for_lock("postgresql://x", "ddra-serve-lock")
    assert len(calls) == 1
