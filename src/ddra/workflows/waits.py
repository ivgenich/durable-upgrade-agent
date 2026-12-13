"""Durable waiting: check, then sleep on a wake message or a poll timeout, until decided or the deadline.

The clock is read through a step, so a restarted workflow keeps its original deadline (spike check A).
A burst of webhooks (one push can bring dozens of check_run events) queues many wake messages; after one wakes
the wait, the rest are drained without waiting, so the burst costs one check instead of one per event.
"""

from collections.abc import Callable

from dbos import DBOS

from ddra.workflows.pr_steps import now_step

WAKE_TOPIC = "wake"


def wait_for[T](check: Callable[[], T | None], *, poll_s: float, deadline_s: float) -> T | None:
    started = now_step()
    while True:
        result = check()
        if result is not None:
            return result
        remaining = deadline_s - (now_step() - started)
        if remaining <= 0:
            return None
        if DBOS.recv(WAKE_TOPIC, timeout_seconds=min(poll_s, remaining)) is not None:
            drain_wakes()


def drain_wakes(limit: int = 1000) -> int:
    """Consume wake messages already queued (timeout 0: never waits). Each recv is recorded, so replay matches."""
    drained = 0
    while drained < limit and DBOS.recv(WAKE_TOPIC, timeout_seconds=0) is not None:
        drained += 1
    return drained
