"""The room a daily cap needs before a new run may start (storage/cap_room.py), and what its opening call reserves.

Every call reserves its worst case under the caps (workflows/reserve_steps.py). For a run that has not started, the
request is not known yet, so this prices the largest usual one: the system prompt, the tools and a test output of full
length. `ddra-admin runs retry` uses a lower bound instead (admin/retry_call_usd.py). Here a lower bound would be
wrong: the 24-hour window frees room in small steps, so a run started at the lower bound would nearly always find a
little too little room for its real call, after its install. The call itself still reserves its own exact amount.
"""

from typing import Any, cast

from ddra.agent.anthropic_provider import AnthropicProvider
from ddra.pricing import load_prices
from ddra.sandbox.docker_runner import OUTPUT_LIMIT
from ddra.workflows.reserve_steps import local_estimate, worst_case_usd

START_CALLS = 2.5  # the room a new run waits for, in reservations of its opening call


def start_room_usd(model: str, *, fallback: bool) -> float:
    """What a whole run is expected to need: its last call's reservation, and before it the spend of the run's other
    calls, taken as one more reservation. No repair run recorded in results/ cost more than one reservation (the
    dearest with claude-sonnet-5-5: $0.1896). The half on top is for reservations that grow with the conversation."""
    return START_CALLS * opening_call_usd(model, fallback=fallback)


def opening_call_usd(model: str, *, fallback: bool) -> float:
    """`fallback`: the server-side refusal fallback is on, so a call reserves two attempts."""
    provider = AnthropicProvider(cast(Any, None), model=model, fallback=fallback)  # no client: nothing is called
    tokens = local_estimate([{"role": "user", "content": "x" * OUTPUT_LIMIT}])
    return worst_case_usd(
        load_prices(), model, counted_input=provider.per_call_input(tokens), max_tokens=provider.max_tokens
    )
