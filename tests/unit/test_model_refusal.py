"""Which API errors are the operator's account or setup (`model_refused`), and which stay as they were."""

import pickle
from typing import Any, cast

import anthropic
import httpx
import pytest

from ddra.admin.retry_reasons import RETRYABLE
from ddra.workflows import durable_retry
from ddra.workflows import pr_workflow as wf
from ddra.workflows.durable_retry import ModelRefusedError, OutageError
from ddra.workflows.model_refusal import concerns_account
from ddra.workflows.model_retry import call_with_retry

REQ = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def _error(cls: type[anthropic.APIStatusError], code: int, kind: str | None, message: str = "x", error_code: str = ""):  # type: ignore[no-untyped-def]
    detail: dict[str, Any] = {"type": kind, "message": message}
    if error_code:
        detail["details"] = {"error_code": error_code}
    body = {"type": "error", "error": detail} if kind else "<html>blocked</html>"
    return cls(message, response=cast(Any, httpx.Response(code, request=REQ)), body=body)


CREDIT = (
    "Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing to upgrade or "
    "purchase credits."
)
BAD, INVALID = anthropic.BadRequestError, "invalid_request_error"
ACCOUNT = {
    "dead key": _error(anthropic.AuthenticationError, 401, "authentication_error"),
    "payment": _error(anthropic.APIStatusError, 402, "billing_error"),
    "no permission": _error(anthropic.PermissionDeniedError, 403, "permission_error"),
    "retired model": _error(anthropic.NotFoundError, 404, "not_found_error", "model: claude-old"),
    "no credit": _error(BAD, 400, INVALID, CREDIT),
    "own limit": _error(BAD, 400, INVALID, "You have reached your specified API usage limits. You will regain"),
    "workspace limit": _error(BAD, 400, INVALID, "You have reached your specified workspace API usage limits."),
    "disabled": _error(BAD, 400, INVALID, "This organization has been disabled."),
    "on hold": _error(BAD, 400, INVALID, "x", "organization_on_hold"),
    "spend cap": _error(anthropic.RateLimitError, 429, "rate_limit_error", "x", "enforced_spend_limit_reached"),
}
OTHER = {
    "long prompt": _error(BAD, 400, INVALID, "prompt is too long: 1200000 tokens > 1000000 maximum"),
    "quoted text": _error(BAD, 400, INVALID, f"messages.3: bad content near '{CREDIT}'"),
    "bare 400": _error(BAD, 400, None),
    "proxy 403": _error(anthropic.PermissionDeniedError, 403, None),
    "proxy 404": _error(anthropic.NotFoundError, 404, None),
    "too large": _error(anthropic.ContentTooLargeError, 413, "request_too_large"),
    "rate limit": _error(anthropic.RateLimitError, 429, "rate_limit_error"),
    "ramp limit": _error(anthropic.RateLimitError, 429, "rate_limit_error", "x", "ramp_limit_exceeded"),
    "overloaded": _error(anthropic.OverloadedError, 529, "overloaded_error"),
    "network": anthropic.APIConnectionError(request=cast(Any, REQ)),
    "bug": ValueError("x"),
}


@pytest.mark.parametrize("name", ACCOUNT)
def test_the_accounts_refusals_are_told_apart(name: str) -> None:
    assert concerns_account(ACCOUNT[name])


@pytest.mark.parametrize("name", OTHER)
def test_a_requests_own_error_or_an_outage_is_not_one(name: str) -> None:
    assert not concerns_account(OTHER[name])


def test_a_spend_cap_is_not_retried_inside_the_step() -> None:
    calls: list[int] = []

    def call() -> None:
        calls.append(1)
        raise ACCOUNT["spend cap"]

    with pytest.raises(anthropic.RateLimitError):
        call_with_retry(call, sleep=lambda _s: None)
    assert len(calls) == 1


def test_a_refusal_is_an_outage_that_nothing_waits_out_and_survives_the_record() -> None:
    def refused() -> None:
        raise ModelRefusedError("AuthenticationError")

    slept: list[float] = []
    with pytest.raises(ModelRefusedError):
        durable_retry.model(refused, sleep=slept.append)
    assert slept == []
    read_back = pickle.loads(pickle.dumps(ModelRefusedError("AuthenticationError")))  # noqa: S301 - our own bytes
    assert isinstance(read_back, OutageError)
    assert str(read_back) == "AuthenticationError"
    assert wf._error_reason(read_back) == ("model_refused", True)
    assert "model_refused" in RETRYABLE


def test_a_v070_record_keeps_its_reason() -> None:
    assert wf._error_reason(ACCOUNT["dead key"]) == ("internal_error:AuthenticationError", False)
