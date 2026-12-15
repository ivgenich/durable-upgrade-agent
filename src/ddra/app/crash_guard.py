"""Stop a crash loop under launchd: a service that keeps failing right after it starts gives up instead of being
restarted all day.

launchd restarts ddra-serve only after an unsuccessful exit (KeepAlive SuccessfulExit=false). Each exit within
FAST_S of the start is recorded in a small JSON file. After MAX_FAST fast failures within WINDOW_S the service exits
0, so launchd leaves it stopped: a missing setting or a dead database needs a person, and the 30-minute heartbeat
alert tells them. A run that lasted longer than FAST_S clears the record. `ddra-mac install` starts it again.

The launchd log (stderr, start-up tracebacks) is also rotated here, once at each start: launchd never rotates it.
"""

import json
import time
from collections.abc import Callable
from pathlib import Path

FAST_S = 120.0
WINDOW_S = 1800.0
MAX_FAST = 5
GAVE_UP = 0  # a successful exit: launchd does not restart it
FAILED = 1
LOG_MAX_BYTES = 5 * 1024 * 1024


def rotate(log: Path, max_bytes: int = LOG_MAX_BYTES) -> None:
    """Keep the file under max_bytes: past it, the old file becomes `<name>.1` (one kept)."""
    if log.is_file() and log.stat().st_size > max_bytes:
        log.replace(log.with_name(log.name + ".1"))


def _recent(record: Path, now: float) -> list[float]:
    try:
        stamps = json.loads(record.read_text())
    except FileNotFoundError, ValueError:
        return []
    return [float(t) for t in stamps if isinstance(t, (int, float)) and now - float(t) < WINDOW_S]


def after_exit(record: Path, started: float, failed: bool, *, now: Callable[[], float] = time.time) -> int:
    """The exit code for launchd after the service stopped."""
    t = now()
    if not failed:
        record.unlink(missing_ok=True)
        return 0
    if t - started > FAST_S:  # it ran for a while: a crash, not a loop
        record.unlink(missing_ok=True)
        return FAILED
    fast = [*_recent(record, t), t]
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(fast))
    return GAVE_UP if len(fast) >= MAX_FAST else FAILED


def gave_up_message(record: Path) -> str:
    return (
        f"ddra-serve failed {MAX_FAST} times within {FAST_S:.0f} s of starting: giving up so launchd stops "
        f"restarting it. Fix the error above, then run `ddra-mac install` (record: {record})."
    )
