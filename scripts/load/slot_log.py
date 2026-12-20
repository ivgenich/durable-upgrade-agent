"""Times every check-slot hold in the service: how long a check waited for a slot and how long it held it.

service.py wraps ddra.sandbox.check_limits.slot (the call checks.py makes) when DDRA_LOAD_SLOT_LOG names a file.
One JSON line per hold: the DBOS workflow id (the run id, or a child workflow whose id starts with it), when the
wait began, the wait and the hold in seconds. The wrapper adds two clock reads and one file append per check.
"""

import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path

from dbos import DBOS

from ddra.sandbox import check_limits

_lock = threading.Lock()


def _workflow_id() -> str | None:
    try:
        return DBOS.workflow_id
    except Exception:  # outside a workflow (no DBOS context)
        return None


def timed(inner: Callable[[], AbstractContextManager[None]], path: Path) -> Callable[[], AbstractContextManager[None]]:
    @contextmanager
    def slot() -> Iterator[None]:
        asked, c0 = time.time(), time.perf_counter()
        with inner():
            got = time.perf_counter()
            try:
                yield
            finally:
                row = {"wf": _workflow_id(), "asked": asked, "wait_s": got - c0, "held_s": time.perf_counter() - got}
                with _lock, path.open("a") as f:
                    f.write(json.dumps(row) + "\n")

    return slot


def install(path: Path) -> None:
    check_limits.slot = timed(check_limits.slot, path)  # type: ignore[assignment]


def read(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]
