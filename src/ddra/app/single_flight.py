"""A value refreshed at most once per TTL, by one caller at a time.

While a refresh runs, other callers do not wait for it: they get the last value (None if there is none yet). So a
caller that asks in a tight loop, or many callers at once, hold at most one worker thread and one database
connection, and cannot fill the thread pool that webhook deliveries also use. If a refresh hangs, the old value is
served only up to max_age_s (10 TTLs by default); after that callers get None, not a value that no longer holds.
"""

import threading
import time
from collections.abc import Callable

MAX_AGE_TTLS = 10  # an old value is served while a refresh runs, up to this many TTLs old


class SingleFlight[T]:
    def __init__(
        self,
        compute: Callable[[], T],
        ttl_s: float,
        now: Callable[[], float] = time.monotonic,
        max_age_s: float | None = None,
    ) -> None:
        self._compute = compute
        self._ttl_s = ttl_s
        self._max_age_s = MAX_AGE_TTLS * ttl_s if max_age_s is None else max_age_s
        self._now = now
        self._lock = threading.Lock()
        self._value: T | None = None
        self._at: float | None = None
        self._running = False

    def get(self) -> T | None:
        with self._lock:
            if self._at is not None and self._now() - self._at < self._ttl_s:
                return self._value
            if self._running:  # never wait for the refresh in flight
                if self._at is None or self._now() - self._at > self._max_age_s:
                    return None  # too old to stand for now: the refresh may be hung
                return self._value
            self._running = True
        try:
            value = self._compute()
        except BaseException:
            with self._lock:
                self._running = False
            raise
        with self._lock:
            self._value, self._at, self._running = value, self._now(), False
        return value
