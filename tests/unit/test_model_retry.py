"""Item: a model turn retries the provider's transient errors with backoff; other errors fail at once."""

from types import SimpleNamespace
from typing import Any, cast

import anthropic
import httpx
import pytest

from ddra.agent.provider import TIMEOUT_TEXT
from ddra.core.outside_calls import KINDS, Calls
from ddra.workflows import model_errors
from ddra.workflows.model_retry import MAX_DELAY_S, TRANSIENT_MODEL_ERRORS, backoff_s, call_with_retry

REQ = cast(Any, httpx.Request("POST", "https://api.anthropic.com/v1/messages"))  # the SDK types httpx2


def _status(cls: type[anthropic.APIStatusError], code: int) -> anthropic.APIStatusError:
    return cls("boom", response=cast(Any, httpx.Response(code, request=REQ)), body=None)


@pytest.mark.parametrize(
    "error",
    [
        anthropic.APIConnectionError(request=REQ),
        anthropic.APITimeoutError(REQ),
        _status(anthropic.RateLimitError, 429),
        _status(anthropic.InternalServerError, 500),
        _status(anthropic.OverloadedError, 529),
    ],
    ids=["connection", "timeout", "rate_limit", "server", "overloaded"],
)
def test_transient_errors_are_retried_with_backoff(error: Exception) -> None:
    calls: list[int] = []
    slept: list[float] = []

    def call() -> str:
        calls.append(1)
        if len(calls) < 3:
            raise error
        return "ok"

    assert call_with_retry(call, sleep=slept.append) == "ok"
    assert len(calls) == 3
    assert len(slept) == 2
    assert slept[0] < slept[1] * 2  # growing


@pytest.mark.parametrize(
    "error",
    [_status(anthropic.BadRequestError, 400), _status(anthropic.AuthenticationError, 401), ValueError("bug")],
    ids=["bad_request", "auth", "bug"],
)
def test_other_errors_fail_at_once(error: Exception) -> None:
    calls: list[int] = []
    slept: list[float] = []

    def call() -> str:
        calls.append(1)
        raise error

    with pytest.raises(type(error)):
        call_with_retry(call, sleep=slept.append)
    assert (len(calls), slept) == (1, [])


def test_gives_up_after_the_last_attempt() -> None:
    calls: list[int] = []

    def call() -> str:
        calls.append(1)
        raise _status(anthropic.OverloadedError, 529)

    with pytest.raises(anthropic.OverloadedError):
        call_with_retry(call, attempts=3, sleep=lambda _s: None)
    assert len(calls) == 3


def test_backoff_doubles_and_is_capped() -> None:
    assert backoff_s(1, rand=lambda: 1.0) == 2.0
    assert backoff_s(2, rand=lambda: 1.0) == 4.0
    assert backoff_s(2, rand=lambda: 0.0) == 2.0
    assert backoff_s(20, rand=lambda: 1.0) == MAX_DELAY_S


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (_status(anthropic.AuthenticationError, 401), "auth"),
        (_status(anthropic.PermissionDeniedError, 403), "auth"),
        (_status(anthropic.RateLimitError, 429), "rate_limit"),
        (_status(anthropic.OverloadedError, 529), "server"),
        (anthropic.APIConnectionError(request=REQ), "network"),
        (_status(anthropic.BadRequestError, 400), "other"),
    ],
)
def test_each_failed_call_is_counted_by_kind(monkeypatch: pytest.MonkeyPatch, error: Exception, kind: str) -> None:
    calls = Calls()
    monkeypatch.setattr(model_errors, "MODEL", calls)

    def call() -> str:
        raise error

    with pytest.raises(type(error)):
        call_with_retry(call, attempts=3, sleep=lambda _s: None)
    tries = 3 if isinstance(error, TRANSIENT_MODEL_ERRORS) else 1
    assert calls.failures() == dict.fromkeys(KINDS, 0) | {kind: tries}


def test_a_timed_out_call_counts_as_network(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = Calls()
    monkeypatch.setattr(model_errors, "MODEL", calls)
    model_errors.note(cast(Any, SimpleNamespace(text="done")))
    assert calls.failures()["network"] == 0
    model_errors.note(cast(Any, SimpleNamespace(text=TIMEOUT_TEXT)))
    assert calls.failures()["network"] == 1
