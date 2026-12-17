"""What one shadow repair has spent on model calls, kept outside the attempt so it is still known after an exception.

The paid provider is wrapped in `MeteredProvider`: each call is marked as started before it is sent and priced when
its answer comes back, with the same price table the agent's budget uses. `SpendMeter.booking` is what a failed
attempt books against the night:

  no call started                       $0 (the failure came before any paid work)
  every started call came back          the sum of those calls' prices
  a call the API refused with a status  $0 for that call (a 4xx other than 408, or 529: `not_billed`)
  a call started and never came back    the case cap: its usage is unknown. In shadow mode the agent's budget
                                        lets a call start only if its derived worst case fits under the case cap
                                        (ddra.shadow.reserve), so the cap bounds the case, within the limits
                                        that module names (the API's token count is an estimate)

The rule for the unknown call is the old rule (count the whole case cap), kept only for the case where a price
really is missing. The meter is reset before each case.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import anthropic

from ddra.agent.provider import Provider, Turn


def not_billed(exc: BaseException) -> bool:
    """The API refused the request with a status before any model work: a 4xx other than 408 (request timeout),
    or 529 (overloaded). Such a call is not charged, so it is not an unknown spend."""
    if not isinstance(exc, anthropic.APIStatusError):
        return False
    status = exc.status_code
    return (400 <= status < 500 and status != 408) or status == 529


@dataclass(slots=True)
class SpendMeter:
    started: int = 0  # calls sent
    priced: int = 0  # calls whose answer came back and was priced
    known_usd: float = 0.0

    def reset(self) -> None:
        self.started = self.priced = 0
        self.known_usd = 0.0

    @property
    def unknown(self) -> bool:
        """A call was started and its price is not known (it raised, or is still in flight)."""
        return self.started > self.priced

    def booking(self, case_usd: float) -> float:
        """What a failed attempt books: the known spend, or the case cap when a started call's usage is unknown."""
        if self.unknown:
            return round(max(case_usd, self.known_usd), 6)
        return round(self.known_usd, 6)


class MeteredProvider:
    """A provider that tells `meter` about every call: started before it is sent, priced when it returns."""

    def __init__(self, inner: Provider, meter: SpendMeter, cost_of: Callable[[Turn], float]) -> None:
        self.inner = inner
        self.meter = meter
        self.cost_of = cost_of

    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn:
        self.meter.started += 1
        try:
            turn = self.inner.complete(system=system, tools=tools, messages=messages)
        except Exception as exc:
            if not_billed(exc):
                self.meter.priced += 1  # refused before any model work: known, at $0
            raise
        cost = self.cost_of(turn)
        self.meter.known_usd += cost
        self.meter.priced += 1
        return turn
