"""Retry a GitHub call on transient failures only: timeouts, 5xx, and rate limits. A real error fails at once.

Callers must be safe to repeat (reads, the marker-checked proposal post, the ledger-reconciled publish).
"""

import functools
import time
from collections.abc import Callable

from ddra.github.errors import RateLimitedError, UnclearResponseError

TRANSIENT = (UnclearResponseError, RateLimitedError)
DELAYS_S = (2.0, 6.0, 18.0, 54.0)
MAX_RATE_LIMIT_WAIT_S = 300.0


def transient_retry[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        for delay in DELAYS_S:
            try:
                return fn(*args, **kwargs)
            except RateLimitedError as exc:
                time.sleep(min(max(exc.retry_after_s, delay), MAX_RATE_LIMIT_WAIT_S))
            except UnclearResponseError:
                time.sleep(delay)
        return fn(*args, **kwargs)

    return wrapper
