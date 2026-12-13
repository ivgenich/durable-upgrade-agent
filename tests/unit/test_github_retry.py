import pytest

from ddra.github import retry
from ddra.github.errors import RateLimitedError, RequestRejectedError, UnclearResponseError


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []
    monkeypatch.setattr("ddra.github.retry.time.sleep", slept.append)
    return slept


def test_transient_errors_are_retried_then_succeed(no_sleep: list[float]) -> None:
    outcomes: list[Exception | str] = [UnclearResponseError("502"), RateLimitedError(30.0), "ok"]

    @retry.transient_retry
    def call() -> str:
        item = outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    assert call() == "ok"
    assert no_sleep == [2.0, 30.0]  # backoff, then the server's retry-after


def test_real_errors_fail_at_once(no_sleep: list[float]) -> None:
    @retry.transient_retry
    def call() -> None:
        raise RequestRejectedError("404")

    with pytest.raises(RequestRejectedError):
        call()
    assert no_sleep == []


def test_gives_up_after_the_last_attempt(no_sleep: list[float]) -> None:
    @retry.transient_retry
    def call() -> None:
        raise UnclearResponseError("timeout")

    with pytest.raises(UnclearResponseError):
        call()
    assert no_sleep == list(retry.DELAYS_S)
