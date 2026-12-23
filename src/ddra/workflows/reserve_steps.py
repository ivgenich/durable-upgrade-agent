"""The budget reservation for one model call, as a recorded step: what the call can cost at most, and whether the
spend caps across runs still have room for it (taken atomically, storage/spend.py). Recorded, so a replay does not
ask again: the model step itself checks the caps on every attempt (storage/replay_check.py).

The worst case is derived, not assumed: the request's input tokens as the API counts them (plus a margin, since
the API calls its count an estimate; if the count fails, a local estimate of one token per 3 characters), every
input token at the dearest input rate, and the full max_tokens at the output rate, all from the price table for the
requested model. Recorded, so a replay reserves the same amount.
"""

import json
import logging
import math
from typing import Any

from dbos import DBOS

from ddra.agent.budget import FIXED_CALL_USD
from ddra.agent.pricing import SCRIPTED_MODELS, PriceTable
from ddra.agent.prompt import SYSTEM
from ddra.agent.provider import TokenCounter
from ddra.agent.tool_schemas import TOOLS
from ddra.storage import spend
from ddra.workflows import runtime
from ddra.workflows.db_retry import with_db
from ddra.workflows.step_trace import annotate, traced

COUNT_MARGIN = 1.05  # the API's token count is an estimate: reserve 5% more ...
COUNT_SLACK_TOKENS = 1_000  # ... plus a fixed slack for the request's framing
log = logging.getLogger(__name__)


def input_bound(counted: int) -> int:
    return math.ceil(counted * COUNT_MARGIN) + COUNT_SLACK_TOKENS


def worst_case_usd(prices: PriceTable, model: str | None, *, counted_input: int, max_tokens: int) -> float:
    """Unpriced model: the fixed charge such a call is recorded at (the round then stops). Scripted model: $0."""
    if model is None or model in SCRIPTED_MODELS:
        return 0.0
    if model not in prices.models:
        return FIXED_CALL_USD
    return prices.worst_case_usd(model, input_tokens=input_bound(counted_input), max_output_tokens=max_tokens)


def local_estimate(messages: list[dict[str, Any]]) -> int:
    """Tokens when the API count is not available: the whole request (system prompt, tools, messages) at one token
    per 3 characters. An estimate, not a bound; code and JSON run near 3 to 4 characters per token."""
    text = json.dumps({"system": SYSTEM, "tools": TOOLS, "messages": messages}, ensure_ascii=False)
    return math.ceil(len(text) / 3)


def _count(provider: TokenCounter, messages: list[dict[str, Any]]) -> tuple[int, str]:
    try:
        return provider.count_input_tokens(system=SYSTEM, tools=TOOLS, messages=messages), "api"
    except Exception as exc:  # any failure: an outage, a refused request, an SDK change. Never fail the run on it.
        log.warning("count_tokens failed (%s); reserving from a local estimate", type(exc).__name__)
        local = local_estimate(messages)
        per_call = getattr(provider, "per_call_input", None)  # one call may bill the input once per model attempt
        return (per_call(local) if per_call else local), "local"


@DBOS.step()
@traced
def reserve_call_step(
    messages: list[dict[str, Any]],
    run_id: str,
    call_key: str,
    run_room_usd: float,
    repo: str | None = None,
    account_id: int | None = None,
) -> dict[str, Any]:
    """This call's worst case, and whether the spend caps across runs still have room for it: the service's daily
    cap, and the daily caps of the run's account (`account_id`) and repo (`repo`). `run_room_usd`
    is what the run's own cap has left: a call that does not fit there reserves nothing across runs (the round stops
    anyway).

    {"usd", "allowed", "day_spent" (what the refusing cap's scope committed, or None), "day_cap" (or None),
    "cap_label" (whose cap: "all runs", "account <id>", "repo <owner/name>"), "attempts" (the model attempts `usd`
    covers, or None for a provider without a fallback; the model step makes no more than that)}. A refusal also has
    "daily_cap": True."""
    rt = runtime.current()
    provider = rt.provider
    if isinstance(provider, TokenCounter):
        counted, source = _count(provider, messages)
        usd = worst_case_usd(rt.prices, provider.model, counted_input=counted, max_tokens=provider.max_tokens)
    else:  # the scripted test model: free, nothing to count
        counted, source = local_estimate(messages), "local"
        usd = worst_case_usd(rt.prices, getattr(provider, "model", None), counted_input=counted, max_tokens=0)
    caps = rt.spend_caps_for(repo, account_id)
    day_spent, allowed, cap_usd, label = None, True, caps[0].usd if caps else None, caps[0].label if caps else None
    if caps and usd <= run_room_usd:
        # Safe to repeat: the reservation is an upsert on call_key, under the caps' lock.
        got = with_db(
            rt.database_url, lambda conn: spend.reserve(conn, call_key=call_key, run_id=run_id, usd=usd, caps=caps)
        )
        allowed, day_spent = got.allowed, got.seen
        if got.cap is not None:
            cap_usd, label = got.cap.usd, got.cap.label
    annotate(input_tokens=counted, count_source=source, reserve_usd=round(usd, 6), day_spent=day_spent)
    out = {
        "usd": usd,
        "allowed": allowed,
        "day_spent": day_spent,
        "day_cap": cap_usd,
        "cap_label": label,
        "attempts": getattr(provider, "attempts", None),
    }
    # The round ends `daily_cap` only on this mark: a refusal recorded before v0.8.0 has none and keeps `agent_budget`.
    return out if allowed else {**out, "daily_cap": True}
