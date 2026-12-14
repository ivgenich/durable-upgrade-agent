"""The budget reservation for one model call, as a recorded step: what the call can cost at most, and whether the
spend cap across all runs still allows it.

The worst case is derived, not assumed: the request's input tokens as the API counts them (plus a margin, since
the API calls its count an estimate), every input token at the dearest input rate, and the full max_tokens at the
output rate, all from the price table for the requested model. Recorded, so a replay reserves the same amount.
"""

import json
import math
from typing import Any

from dbos import DBOS

from ddra.agent.budget import FIXED_CALL_USD
from ddra.agent.pricing import SCRIPTED_MODELS, PriceTable
from ddra.agent.prompt import SYSTEM
from ddra.agent.provider import TokenCounter
from ddra.agent.tool_schemas import TOOLS
from ddra.storage.db import connect
from ddra.workflows import runtime
from ddra.workflows.durable_retry import ModelUnavailableError
from ddra.workflows.model_retry import TRANSIENT_MODEL_ERRORS, call_with_retry
from ddra.workflows.step_trace import annotate, traced
from ddra.workflows.usage import spent_since

COUNT_MARGIN = 1.05  # the API's token count is an estimate: reserve 5% more ...
COUNT_SLACK_TOKENS = 1_000  # ... plus a fixed slack for the request's framing
DAY_S = 24 * 3600.0


def input_bound(counted: int) -> int:
    return math.ceil(counted * COUNT_MARGIN) + COUNT_SLACK_TOKENS


def worst_case_usd(prices: PriceTable, model: str | None, *, counted_input: int, max_tokens: int) -> float:
    """Unpriced model: the fixed charge such a call is recorded at (the round then stops). Scripted model: $0."""
    if model is None or model in SCRIPTED_MODELS:
        return 0.0
    if model not in prices.models:
        return FIXED_CALL_USD
    return prices.worst_case_usd(model, input_tokens=input_bound(counted_input), max_output_tokens=max_tokens)


def _byte_bound(messages: list[dict[str, Any]]) -> int:
    """A provider that cannot count (the scripted test model): the request's size in bytes."""
    return len(json.dumps({"system": SYSTEM, "tools": TOOLS, "messages": messages}).encode())


@DBOS.step()
@traced
def reserve_call_step(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """{"usd": this call's worst case, "day_spent": all runs' spend in the last 24 h, "day_cap": the cap or None}."""
    rt = runtime.current()
    provider = rt.provider
    if isinstance(provider, TokenCounter):
        try:
            counted = call_with_retry(
                lambda: provider.count_input_tokens(system=SYSTEM, tools=TOOLS, messages=messages)
            )
        except TRANSIENT_MODEL_ERRORS as exc:  # the round waits durably and calls this step again
            raise ModelUnavailableError(type(exc).__name__) from None
        usd = worst_case_usd(rt.prices, provider.model, counted_input=counted, max_tokens=provider.max_tokens)
    else:
        counted = _byte_bound(messages)
        usd = worst_case_usd(rt.prices, getattr(provider, "model", None), counted_input=counted, max_tokens=0)
    day_spent = None
    if rt.budget_usd_per_day is not None:
        with connect(rt.database_url) as conn:
            day_spent = spent_since(conn, DAY_S)
    annotate(input_tokens=counted, reserve_usd=round(usd, 6), day_spent=day_spent)
    return {"usd": usd, "day_spent": day_spent, "day_cap": rt.budget_usd_per_day}
