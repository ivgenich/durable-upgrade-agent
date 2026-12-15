"""Retry a model call on the provider's transient errors, with backoff; anything else fails at once.

Used inside the model-turn step, so a retry is invisible to the workflow record: only the reply that
finally came back is recorded. A failed attempt is taken as not billed, so retries add no usage rows. For an error
the API returned (429, 5xx) that holds. A request the client gave up on (REQUEST_TIMEOUT_S, 300 s) is assumed
unbilled too, which is not known: if the API billed it, it is not counted. With the workflow's own outage retries,
one turn can make up to MAX_ATTEMPTS x 9 = 54 attempts.
"""

import random
import time
from collections.abc import Callable

import anthropic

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
        except TRANSIENT_MODEL_ERRORS:
            if attempt == attempts:
                raise
            sleep(backoff_s(attempt))
    raise AssertionError("unreachable")
