"""How this process's calls to GitHub and to the model API went: failures by kind, and the last contact.

Kept in memory for /metrics and /healthz, and starts again at a restart. The kinds are a fixed list: no repository name,
URL or error text gets in here.
"""

import threading
import time
from collections.abc import Callable

KINDS = ("auth", "rate_limit", "server", "network", "other")
AGE_FIELD = "github_contact_age_s"  # in the /healthz body; ddra-alert reads it


class Calls:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()  # workflow threads, the poller and the status check all count here
        self._failed = dict.fromkeys(KINDS, 0)
        self._contact_at: float | None = None

    def failed(self, kind: str) -> None:
        with self._lock:
            self._failed[kind if kind in KINDS else "other"] += 1

    def contact(self) -> None:
        """The other side did what we asked. Also set once at the start, so that the age of the last contact grows from
        there when there never is one."""
        with self._lock:
            self._contact_at = self._clock()

    def failures(self) -> dict[str, int]:
        with self._lock:
            return dict(self._failed)

    def age_s(self) -> float | None:
        with self._lock:
            return None if self._contact_at is None else max(0.0, self._clock() - self._contact_at)


GITHUB = Calls()
MODEL = Calls()
