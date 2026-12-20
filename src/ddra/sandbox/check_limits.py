"""Process-wide limits for sandbox work: the size of the check work tmpfs, how many checks run at once, and how
many egress sessions (installs) are open at once.

A check's work area is a tmpfs (sandbox.checks), so what the tests write is memory, counted against the container's
memory limit (3 GiB + the work area). Several checks at once multiply that, and the host's memory is shared with
Postgres and the service itself. So the work area is sized by setting (DDRA_CHECK_WORK_BYTES, default 2 GiB) and
checks take a slot from a process-wide semaphore (DDRA_MAX_CONCURRENT_CHECKS, default 1) before they start.

A repo whose node_modules does not fit gets SETUP_FAILED, an infrastructure error, not a red test. promptfoo's
node_modules is about 2.5 GB, so the real benchmark asks for REAL_SUITE_WORK_BYTES; a service that upgrades repos
that large needs DDRA_CHECK_WORK_BYTES raised the same way.

Installs take no check slot: they have a limit of their own (DDRA_MAX_CONCURRENT_INSTALLS, default 4), held by
sandbox.egress_proxy.session for the life of the install's network and proxy. Each session makes a Docker network,
and Docker's default address pools hold about 30; the burst test ran out of them with no limit on installs
(docs/RESULTS-burst-1.md). A separate limit, not the check slot: an install waits on the registry and a check on
CPU and memory, so one of each can overlap, and a long install does not hold back every other run's checks.
"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

DEFAULT_WORK_BYTES = 2 * 1024**3
REAL_SUITE_WORK_BYTES = 4 * 1024**3  # promptfoo's ~2.5 GB node_modules plus what its tests write
MIN_WORK_BYTES = 256 * 1024**2
DEFAULT_MAX_CONCURRENT = 1
DEFAULT_MAX_INSTALLS = 4

_lock = threading.Lock()
_work_bytes = DEFAULT_WORK_BYTES
_slots = threading.BoundedSemaphore(DEFAULT_MAX_CONCURRENT)
_max_concurrent = DEFAULT_MAX_CONCURRENT
_in_use = 0  # slots held now, for /metrics
_installs = threading.BoundedSemaphore(DEFAULT_MAX_INSTALLS)
_max_installs = DEFAULT_MAX_INSTALLS
_installs_in_use = 0


def configure(
    *,
    work_bytes: int = DEFAULT_WORK_BYTES,
    max_concurrent: int = DEFAULT_MAX_CONCURRENT,
    max_installs: int = DEFAULT_MAX_INSTALLS,
) -> None:
    """Set the limits for this process (service start). Call before any check or install runs."""
    global _work_bytes, _slots, _max_concurrent, _installs, _max_installs
    if work_bytes < MIN_WORK_BYTES or max_concurrent < 1 or max_installs < 1:
        raise ValueError(f"work_bytes must be >= {MIN_WORK_BYTES}, max_concurrent and max_installs >= 1")
    with _lock:
        _work_bytes = work_bytes
        _slots = threading.BoundedSemaphore(max_concurrent)
        _max_concurrent = max_concurrent
        _installs = threading.BoundedSemaphore(max_installs)
        _max_installs = max_installs


def work_bytes() -> int:
    return _work_bytes


def max_concurrent() -> int:
    return _max_concurrent


def in_use() -> int:
    """How many checks hold a slot now."""
    return _in_use


def max_installs() -> int:
    return _max_installs


def installs_in_use() -> int:
    """How many egress sessions (installs) hold an install slot now."""
    return _installs_in_use


def _count(delta: int) -> None:
    global _in_use
    with _lock:
        _in_use += delta


def _count_installs(delta: int) -> None:
    global _installs_in_use
    with _lock:
        _installs_in_use += delta


@contextmanager
def slot() -> Iterator[None]:
    """Hold one of the process's check slots while a check container runs."""
    slots = _slots
    with slots:
        _count(1)
        try:
            yield
        finally:
            _count(-1)


@contextmanager
def install_slot() -> Iterator[None]:
    """Hold one of the process's install slots while an install's network and proxy exist."""
    slots = _installs
    with slots:
        _count_installs(1)
        try:
            yield
        finally:
            _count_installs(-1)
