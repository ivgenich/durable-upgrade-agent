"""The spend meter: $0 before any call, the priced calls after them, the case cap only for a call with unknown usage."""

from typing import Any

import pytest

from ddra.agent.mock_provider import MockProvider, final_turn
from ddra.agent.provider import Turn
from ddra.shadow.spend import MeteredProvider, SpendMeter


class Broken:
    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn:
        raise RuntimeError("connection reset")


def test_no_call_books_nothing() -> None:
    assert SpendMeter().booking(0.5) == 0.0


def test_priced_calls_book_their_sum() -> None:
    meter = SpendMeter()
    provider = MeteredProvider(MockProvider([final_turn("a"), final_turn("b")]), meter, lambda _t: 0.03)
    for _ in range(2):
        provider.complete(system="s", tools=[], messages=[])
    assert (meter.started, meter.priced) == (2, 2)
    assert meter.booking(0.5) == pytest.approx(0.06)


def test_a_call_that_never_came_back_books_the_case_cap() -> None:
    meter = SpendMeter()
    with pytest.raises(RuntimeError, match="connection reset"):
        MeteredProvider(Broken(), meter, lambda _t: 0.03).complete(system="s", tools=[], messages=[])
    assert meter.unknown
    assert meter.booking(0.5) == 0.5


def test_a_call_whose_price_failed_is_unknown() -> None:
    def no_price(_t: Turn) -> float:
        raise ValueError("no price row")

    meter = SpendMeter()
    with pytest.raises(ValueError, match="no price row"):
        MeteredProvider(MockProvider([final_turn("a")]), meter, no_price).complete(system="s", tools=[], messages=[])
    assert meter.booking(0.5) == 0.5


def test_reset_clears_the_last_case() -> None:
    meter = SpendMeter(started=2, priced=1, known_usd=0.2)
    meter.reset()
    assert meter.booking(0.5) == 0.0


def _status_error(status: int) -> Exception:
    import anthropic
    import httpx2 as httpx

    request = httpx.Request("POST", "https://api.anthropic.invalid/v1/messages")
    response = httpx.Response(status, request=request)
    return anthropic.APIStatusError("refused", response=response, body=None)


class Refused:
    def __init__(self, status: int) -> None:
        self.status = status

    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn:
        raise _status_error(self.status)


@pytest.mark.parametrize("status", [400, 413, 429, 529])
def test_a_call_the_api_refused_costs_nothing(status: int) -> None:
    meter = SpendMeter()
    with pytest.raises(Exception, match="refused"):
        MeteredProvider(Refused(status), meter, lambda _t: 0.03).complete(system="s", tools=[], messages=[])
    assert not meter.unknown
    assert meter.booking(0.5) == 0.0


@pytest.mark.parametrize("status", [408, 500, 503])
def test_a_timeout_or_server_error_stays_unknown(status: int) -> None:
    meter = SpendMeter()
    with pytest.raises(Exception, match="refused"):
        MeteredProvider(Refused(status), meter, lambda _t: 0.03).complete(system="s", tools=[], messages=[])
    assert meter.unknown
    assert meter.booking(0.5) == 0.5
