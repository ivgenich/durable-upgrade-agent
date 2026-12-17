"""A value refreshed at most once per TTL, by one caller at a time.

While a refresh runs, other callers do not wait for it: they get the last value (None if there is none yet). So a
caller that asks in a tight loop, or many callers at once, hold at most one worker thread and one database
connection, and cannot fill the thread pool that webhook deliveries also use.
"""

import threading
import time
from collections.abc import Callable


class SingleFlight[T]:
    def __init__(self, compute: Callable[[], T], ttl_s: float, now: Callable[[], float] = time.monotonic) -> None:
        self._compute = compute
        self._ttl_s = ttl_s
        self._now = now
        self._lock = threading.Lock()
        self._value: T | None = None
        self._at: float | None = None
        self._running = False

    def get(self) -> T | None:
        with self._lock:
            if self._at is not None and self._now() - self._at < self._ttl_s:
                return self._value
            if self._running:
                return self._value  # stale or None; never wait for the refresh in flight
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
