"""The reservation for one shadow model call: its worst case, derived from the request, as the service derives it.

The benchmarks reserve a fixed $0.40 a call (agent.budget.FIXED_CALL_USD). One real call can cost more: with the
refusal fallback on, up to 2 x 16,000 output tokens and the request billed twice. So shadow mode reserves what
workflows/reserve_steps.worst_case_usd reserves for the service: the API's input count for this request (both
attempts, AnthropicProvider.count_input_tokens) plus its margin, every input token at the dearest input rate, and
the full max_tokens at the output rate. A call starts only if what the case has spent plus that worst case fits
under the case cap (agent.budget.Budget).

If the count fails, the request is estimated at one token per 3 characters (reserve_steps.local_estimate), counted
once per attempt. That estimate is not a bound; the docs say so.
"""

import logging
from typing import Any

from ddra.agent.anthropic_provider import local_estimate
from ddra.agent.pricing import PriceTable
from ddra.agent.provider import TokenCounter
from ddra.bench.agents import Reserve

log = logging.getLogger(__name__)


def counted_input(provider: TokenCounter, system: str, tools: list[dict[str, Any]],
                  messages: list[dict[str, Any]]) -> int:  # fmt: skip
    """The input one call can bill, every attempt included: the API's count, else the local estimate per attempt."""
    try:
        return provider.count_input_tokens(system=system, tools=tools, messages=messages)
    except Exception as exc:  # an outage or a refused count: reserve from the estimate, never fail the case on it
        log.warning("count_tokens failed (%s); reserving from a local estimate", type(exc).__name__)
        estimate = local_estimate(system, tools, messages)
        per_call = getattr(provider, "per_call_input", None)  # AnthropicProvider: once per attempt, plus slack
        return int(per_call(estimate)) if callable(per_call) else estimate


def derived(provider: TokenCounter, prices: PriceTable) -> Reserve:
    """reserve(system, tools, messages) -> the next call's worst case in USD. The model must be in the price table."""
    from ddra.workflows.reserve_steps import worst_case_usd  # the service's own derivation

    def reserve(system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> float:
        counted = counted_input(provider, system, tools, messages)
        return worst_case_usd(prices, provider.model, counted_input=counted, max_tokens=provider.max_tokens)

    return reserve
