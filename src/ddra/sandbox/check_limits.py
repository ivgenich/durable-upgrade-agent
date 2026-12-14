"""Process-wide limits for check containers: the size of the work tmpfs and how many checks run at once.

A check's work area is a tmpfs (sandbox.checks), so what the tests write is memory, counted against the container's
memory limit (3 GiB + the work area). Several checks at once multiply that, and the host's memory is shared with
Postgres and the service itself. So the work area is sized by setting (DDRA_CHECK_WORK_BYTES, default 2 GiB) and
checks take a slot from a process-wide semaphore (DDRA_MAX_CONCURRENT_CHECKS, default 1) before they start.

A repo whose node_modules does not fit gets SETUP_FAILED, an infrastructure error, not a red test. promptfoo's
node_modules is about 2.5 GB, so the real benchmark asks for REAL_SUITE_WORK_BYTES; a service that upgrades repos
that large needs DDRA_CHECK_WORK_BYTES raised the same way.
"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

DEFAULT_WORK_BYTES = 2 * 1024**3
REAL_SUITE_WORK_BYTES = 4 * 1024**3  # promptfoo's ~2.5 GB node_modules plus what its tests write
MIN_WORK_BYTES = 256 * 1024**2
DEFAULT_MAX_CONCURRENT = 1

_lock = threading.Lock()
_work_bytes = DEFAULT_WORK_BYTES
_slots = threading.BoundedSemaphore(DEFAULT_MAX_CONCURRENT)


def configure(*, work_bytes: int = DEFAULT_WORK_BYTES, max_concurrent: int = DEFAULT_MAX_CONCURRENT) -> None:
    """Set both limits for this process (service start). Call before any check runs."""
    global _work_bytes, _slots
    if work_bytes < MIN_WORK_BYTES or max_concurrent < 1:
        raise ValueError(f"work_bytes must be >= {MIN_WORK_BYTES} and max_concurrent >= 1")
    with _lock:
        _work_bytes = work_bytes
        _slots = threading.BoundedSemaphore(max_concurrent)


def work_bytes() -> int:
    return _work_bytes


@contextmanager
def slot() -> Iterator[None]:
    """Hold one of the process's check slots while a check container runs."""
    slots = _slots
    with slots:
        yield
