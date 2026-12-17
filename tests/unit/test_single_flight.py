"""SingleFlight (app/single_flight.py): one refresh per TTL, and callers never wait for a refresh in flight."""

import threading

import pytest

from ddra.app.single_flight import SingleFlight


def test_the_value_is_kept_for_the_ttl() -> None:
    clock = [0.0]
    calls: list[int] = []

    def compute() -> int:
        calls.append(1)
        return len(calls)

    cache = SingleFlight(compute, 5.0, now=lambda: clock[0])
    assert cache.get() == 1
    clock[0] = 4.9
    assert cache.get() == 1
    clock[0] = 5.0
    assert cache.get() == 2


def test_a_caller_during_a_refresh_gets_the_old_value_or_none_without_waiting() -> None:
    started, finish = threading.Event(), threading.Event()
    values = iter(["one", "two"])

    def slow() -> str:
        started.set()
        assert finish.wait(5.0)
        return next(values)

    clock = [0.0]
    cache = SingleFlight(slow, 1.0, now=lambda: clock[0])
    out: list[str | None] = []
    t = threading.Thread(target=lambda: out.append(cache.get()))
    t.start()
    assert started.wait(5.0)
    assert cache.get() is None  # no value yet, and the refresh in flight is not waited for
    finish.set()
    t.join(5.0)
    assert out == ["one"]

    started.clear()
    finish.clear()
    clock[0] = 2.0
    t = threading.Thread(target=lambda: out.append(cache.get()))
    t.start()
    assert started.wait(5.0)
    assert cache.get() == "one"  # stale while the refresh runs
    finish.set()
    t.join(5.0)
    assert out == ["one", "two"]


def test_a_failed_refresh_lets_the_next_caller_try() -> None:
    answers: list[object] = [RuntimeError("boom"), "ok"]

    def compute() -> str:
        got = answers.pop(0)
        if isinstance(got, Exception):
            raise got
        assert isinstance(got, str)
        return got

    cache = SingleFlight(compute, 5.0)
    with pytest.raises(RuntimeError):
        cache.get()
    assert cache.get() == "ok"


def test_a_hung_refresh_stops_the_old_value_after_the_max_age() -> None:
    started, finish = threading.Event(), threading.Event()
    answers = iter(["old", "new"])

    def compute() -> str:
        value = next(answers)
        if value == "new":
            started.set()
            assert finish.wait(5.0)
        return value

    clock = [0.0]
    cache = SingleFlight(compute, 1.0, now=lambda: clock[0])
    assert cache.get() == "old"
    clock[0] = 2.0
    t = threading.Thread(target=cache.get)
    t.start()
    assert started.wait(5.0)
    assert cache.get() == "old"  # 2 s old: within 10 TTLs
    clock[0] = 10.1
    assert cache.get() is None  # over 10 TTLs while the refresh hangs: no stale "ok"
    finish.set()
    t.join(5.0)
