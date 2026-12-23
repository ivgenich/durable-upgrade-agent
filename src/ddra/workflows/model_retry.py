"""Retry a model call on the provider's transient errors, with backoff; anything else fails at once.

Used inside the model-turn step, so a retry is invisible to the workflow record: only the reply that
finally came back is recorded. An error the API request itself raised (429, 5xx, a lost connection) is taken as
not billed, so these retries add no usage rows (round_steps releases the call intent only for such errors). With the
workflow's own outage retries, one turn can make up to MAX_ATTEMPTS x 9 = 54 attempts of this kind.

A request the client gave up on (REQUEST_TIMEOUT_S, 300 s) never reaches this retry: the provider
(agent/anthropic_provider.py) turns it into a turn charged at its reserved worst case, and the round reserves again
and retries it once; a second timeout ends the round for a human (agent/loop.py).
"""

import random
import time
from collections.abc import Callable

import anthropic

from ddra.workflows import model_errors
from ddra.workflows.model_refusal import concerns_account

TRANSIENT_MODEL_ERRORS: tuple[type[Exception], ...] = (
    anthropic.APIConnectionError,  # includes APITimeoutError
    anthropic.RateLimitError,  # 429
    anthropic.InternalServerError,  # 5xx, includes OverloadedError (529)
)
MAX_ATTEMPTS = 6
BASE_DELAY_S = 2.0
MAX_DELAY_S = 60.0


def backoff_s(attempt: int, *, rand: Callable[[], float] = random.random) -> float:
    """Exponential backoff with full jitter on the upper half: attempt 1 -> 1-2 s, 2 -> 2-4 s, ... capped."""
    ceiling = min(MAX_DELAY_S, BASE_DELAY_S * 2.0 ** (attempt - 1))
    return ceiling / 2 + rand() * ceiling / 2


def call_with_retry[T](
    call: Callable[[], T],
    *,
    attempts: int = MAX_ATTEMPTS,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    for attempt in range(1, attempts + 1):
        try:
            return call()
        except anthropic.APIError as exc:
            model_errors.failed(exc)
            # A spend cap is a 429 too, and does not clear by itself in minutes.
            if attempt == attempts or not isinstance(exc, TRANSIENT_MODEL_ERRORS) or concerns_account(exc):
                raise
            sleep(backoff_s(attempt))
    raise AssertionError("unreachable")
