"""The start-up wait: a refused connection is waited out; a configuration error fails at once."""

import psycopg
import pytest

from ddra.app import db_wait


class _Conn:
    def __enter__(self) -> _Conn:
        return self

    def __exit__(self, *a: object) -> None:
        return None

    def execute(self, _sql: str) -> None:
        return None


def test_waits_while_refused_then_returns(monkeypatch: pytest.MonkeyPatch) -> None:
    tries = iter([psycopg.OperationalError("... failed: Connection refused")] * 3 + [None])

    def connect(url: str, connect_timeout: int) -> _Conn:
        err = next(tries)
        if err is not None:
            raise err
        return _Conn()

    monkeypatch.setattr(db_wait, "connect", connect)
    sleeps: list[float] = []
    assert db_wait.wait_for_postgres("x", sleep=sleeps.append) == 3
    assert sleeps == [1.0, 2.0, 4.0]


def test_a_wrong_password_fails_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    def connect(url: str, connect_timeout: int) -> _Conn:
        raise psycopg.OperationalError('... failed: FATAL:  password authentication failed for user "ddra"')

    monkeypatch.setattr(db_wait, "connect", connect)
    sleeps: list[float] = []
    with pytest.raises(psycopg.OperationalError):
        db_wait.wait_for_postgres("x", sleep=sleeps.append)
    assert sleeps == []
