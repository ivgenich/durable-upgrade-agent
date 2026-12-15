"""with_db: a lost connection is waited out, a real error raised at once, a long outage exits (fake clock)."""

import socket

import psycopg
import pytest

from ddra.workflows import db_retry
from ddra.workflows.db_retry import with_db


def _closed_port_url() -> str:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()  # nothing listens here: Connection refused
    return f"postgresql://postgres:x@127.0.0.1:{port}/ddra"


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.t += s

    def now(self) -> float:
        return self.t


class _DiedError(Exception):
    pass


def _die(message: str) -> None:
    raise _DiedError(message)


def test_a_database_that_stays_away_exits_after_the_wait() -> None:
    clock = _Clock()
    with pytest.raises(_DiedError, match="unreachable for over 120 s"):
        with_db(_closed_port_url(), lambda c: 1, sleep=clock.sleep, clock=clock.now, die=_die)
    assert sum(clock.sleeps) <= db_retry.WAIT_S
    assert clock.sleeps[:3] == [0.5, 1.0, 2.0]
    assert max(clock.sleeps) == db_retry.MAX_DELAY_S


def test_no_limit_never_exits(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock()

    def sleep(s: float) -> None:
        clock.sleep(s)
        if clock.t > 3600:
            raise KeyboardInterrupt  # an hour of waiting and still no exit: stop the test

    with pytest.raises(KeyboardInterrupt):
        with_db(_closed_port_url(), lambda c: 1, wait_s=None, sleep=sleep, clock=clock.now, die=_die)


def test_a_real_error_inside_the_block_is_raised_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeConn:
        def __enter__(self) -> FakeConn:
            return self

        def __exit__(self, *a: object) -> None:
            return None

        def commit(self) -> None:
            raise AssertionError("not reached")

    monkeypatch.setattr(db_retry, "connect", lambda url, connect_timeout: FakeConn())
    clock = _Clock()

    def block(_c: object) -> None:
        raise psycopg.errors.DiskFull("could not extend file")

    with pytest.raises(psycopg.errors.DiskFull):
        with_db("x", block, sleep=clock.sleep, clock=clock.now, die=_die)
    assert clock.sleeps == []


def test_a_lost_connection_runs_the_whole_block_again(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    class FakeConn:
        def __enter__(self) -> FakeConn:
            return self

        def __exit__(self, *a: object) -> None:
            return None

        def commit(self) -> None:
            if len(calls) == 1:
                raise psycopg.OperationalError("the connection is lost")

    monkeypatch.setattr(db_retry, "connect", lambda url, connect_timeout: FakeConn())
    clock = _Clock()
    out = with_db("x", lambda c: calls.append(1) or len(calls), sleep=clock.sleep, clock=clock.now, die=_die)  # type: ignore[func-returns-value]
    assert out == 2
    assert clock.sleeps == [0.5]
