"""When to try again, in memory: per run after a failed write, per account after a rate limit or a missing
permission. A restart forgets it, which costs one more try each."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field

FIRST_DELAY_S = 30.0
MAX_DELAY_S = 900.0
MAX_REFUSALS = 5  # definite refusals (404, 422, ...) of one write, then it is left; also failed proposal lookups


@dataclass
class _Retry:
    at: float
    delay: float
    refusals: int


@dataclass
class Backoff:
    clock: Callable[[], float] = time.monotonic
    _runs: dict[str, _Retry] = field(default_factory=dict)
    _accounts: dict[str, float] = field(default_factory=dict)  # repo owner, lower case -> paused until

    def ready(self, run_id: str, repo: str) -> bool:
        now = self.clock()
        retry = self._runs.get(run_id)
        return self._accounts.get(owner(repo), 0.0) <= now and (retry is None or retry.at <= now)

    def pause_account(self, repo: str, seconds: float) -> None:
        """A rate limit and the App's permissions belong to the installation: one per repo owner."""
        self._accounts[owner(repo)] = self.clock() + seconds

    def failed(self, run_id: str, *, refused: bool) -> bool:
        """Note a failed write. True: it was refused MAX_REFUSALS times, so leave it."""
        old = self._runs.get(run_id)
        delay = FIRST_DELAY_S if old is None else min(old.delay * 2, MAX_DELAY_S)
        refusals = (old.refusals if old else 0) + refused
        if refusals >= MAX_REFUSALS:
            del self._runs[run_id]
            return True
        self._runs[run_id] = _Retry(self.clock() + delay, delay, refusals)
        return False

    def worked(self, run_id: str) -> None:
        self._runs.pop(run_id, None)

    def keep_only(self, run_ids: set[str]) -> None:
        self._runs = {k: v for k, v in self._runs.items() if k in run_ids}


def owner(repo: str) -> str:
    return repo.split("/", 1)[0].lower()
