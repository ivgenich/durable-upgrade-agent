"""The least one model call of a new run reserves against the daily caps, for runs retry's early cap filter.

Every call first reserves its worst case under the caps (workflows/reserve_steps.py, reserve_call_step): its input
tokens with a margin, priced at the dearest input rate, plus the provider's full output allowance. The input count
depends on the request, which runs retry cannot know, so this takes zero counted input tokens: what is left (the
fixed slack and the whole output allowance, every fallback attempt included) is a lower bound on what the first call
reserves. The provider is built as ddra-serve builds it (app/runtime_factory.py), with no client: nothing is called.
"""

from typing import Any, cast

from ddra.agent.anthropic_provider import AnthropicProvider
from ddra.pricing import load_prices
from ddra.workflows.reserve_steps import worst_case_usd


def first_call_usd(model: str, *, fallback: bool) -> float:
    """`fallback`: DDRA_MODEL_FALLBACK. On, a call reserves two attempts; off, one."""
    provider = AnthropicProvider(cast(Any, None), model=model, fallback=fallback)
    return worst_case_usd(
        load_prices(), model, counted_input=provider.per_call_input(0), max_tokens=provider.max_tokens
    )
