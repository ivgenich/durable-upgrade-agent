"""Instance-lock rules with no database: when a holder looks stale, the refusal text, a hung check, and the wait
for Postgres around the attempt."""

import threading
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest

from ddra.app import instance_lock
from ddra.app.instance_lock import Holder, InstanceLock, looks_stale


@pytest.mark.parametrize(
    ("holder", "beat_age", "stale"),
    [
        (None, 10.0, True),  # released meanwhile: try again
        (Holder(7, "ddra-serve-lock", 5.0), None, False),  # its watch asked 5 s ago: alive
        (Holder(7, "ddra-serve-lock", 46.0), 10.0, True),  # no query for 46 s: the watch would have asked
        (Holder(7, None, None), 30.0, False),  # idle time hidden: a fresh heartbeat decides
        (Holder(7, None, None), 151.0, True),
        (Holder(7, None, None), None, True),
    ],
)
def test_a_holder_looks_stale_by_its_idle_time_else_by_the_heartbeat(
    holder: Holder | None, beat_age: float | None, stale: bool
) -> None:
    assert looks_stale(holder, beat_age) is stale


def test_the_refusal_names_the_holder_and_the_wait() -> None:
    text = instance_lock._refusal(Holder(4242, "ddra-serve-lock", 3.0, "active"), 0.01)
    assert "backend pid 4242, application ddra-serve-lock, state active, last state change 3 s ago" in text
    assert "waited" not in text
    assert "waited 300 s" in instance_lock._refusal(None, 300.0)
    assert "holder unknown" in instance_lock._refusal(None, 0.0)


class _HungConn:
    def __init__(self) -> None:
        self.release = threading.Event()

    def execute(self, *_a: Any) -> Any:
        self.release.wait(5.0)
        raise psycopg.OperationalError("the connection is lost")


def test_a_hung_check_counts_as_lost_within_its_timeout() -> None:
    conn = _HungConn()
    lock = InstanceLock(conn, 1, datetime.now(UTC))  # type: ignore[arg-type]
    assert lock.held_within(0.1) is False
    conn.release.set()


def test_a_drop_while_taking_the_lock_waits_for_postgres_then_tries_again(monkeypatch: pytest.MonkeyPatch) -> None:
    sentinel = object()
    tries = iter([psycopg.OperationalError("... failed: Connection refused"), sentinel])
    waited: list[str] = []

    def acquire(url: str) -> object:
        got = next(tries)
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr(instance_lock, "acquire", acquire)
    monkeypatch.setattr(instance_lock, "wait_for_postgres", lambda url: waited.append(url))
    assert instance_lock.acquire_when_reachable("postgresql://x") is sentinel
    assert waited == ["postgresql://x"]


def test_a_configuration_error_is_not_waited_out(monkeypatch: pytest.MonkeyPatch) -> None:
    def acquire(url: str) -> object:
        raise psycopg.OperationalError('password authentication failed for user "x"')

    monkeypatch.setattr(instance_lock, "acquire", acquire)
    monkeypatch.setattr(instance_lock, "wait_for_postgres", lambda url: pytest.fail("waited"))
    with pytest.raises(psycopg.OperationalError):
        instance_lock.acquire_when_reachable("postgresql://x")


@pytest.mark.parametrize("error", [psycopg.errors.UndefinedTable, psycopg.errors.InsufficientPrivilege])
def test_an_unreadable_heartbeat_gives_no_age_not_an_error(error: type[Exception]) -> None:
    class _Conn:
        def execute(self, *_a: Any) -> Any:
            raise error("no")

    assert instance_lock._beat_age(_Conn()) is None  # type: ignore[arg-type]
