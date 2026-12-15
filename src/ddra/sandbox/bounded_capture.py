"""Run one host command and keep only the tail of its output, with an optional cap on the bytes it may write.

`subprocess.run(capture_output=True)` holds everything a command prints in memory. A sandboxed test can write to
PID 1's stdout (`/proc/1/fd/1`), which `docker run` relays to the host, so that buffer had no bound. Here two
drain threads read stdout and stderr in 64 KiB chunks and each keeps only its last `keep_bytes` (memory per stream
is at most `2 * keep_bytes` plus one chunk). A third thread writes stdin, so a command that never reads it cannot
deadlock the host. With `max_bytes`, once the command has written more than that in all, the host kills it and
calls `on_overflow` (for `docker run`: remove the container, which killing the CLI does not do). The cap is
checked after each read, so a command can get a little past it before it is stopped.

All threads are daemons and share one join deadline, so a descendant that keeps a pipe open cannot hold the
caller for more than `JOIN_GRACE_S` after the command itself has ended.
"""

import contextlib
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import IO

CHUNK = 64 * 1024
JOIN_GRACE_S = 5.0
POLL_S = 0.05

# Called once on overflow, after the command was killed, with the seconds left before the caller's timeout.
OnOverflow = Callable[[float], None]


@dataclass(frozen=True)
class Captured:
    returncode: int
    stdout: bytes  # the last keep_bytes (at most) of stdout
    stderr: bytes
    total_bytes: int  # everything read from both streams, kept or not
    duration_s: float
    timed_out: bool
    overflowed: bool


class _Tail:
    def __init__(self, keep: int) -> None:
        self.keep = keep
        self.total = 0
        self._buf = bytearray()
        self._lock = threading.Lock()

    def add(self, chunk: bytes) -> None:
        with self._lock:
            self.total += len(chunk)
            self._buf += chunk
            if len(self._buf) > 2 * self.keep:  # amortised trim
                del self._buf[: len(self._buf) - self.keep]

    def bytes(self) -> bytes:
        with self._lock:
            return bytes(self._buf[-self.keep :]) if self.keep else b""


def _drain(stream: IO[bytes], tail: _Tail, tails: tuple[_Tail, ...], over: threading.Event, cap: int | None) -> None:
    try:
        while chunk := stream.read1(CHUNK):  # type: ignore[attr-defined]
            tail.add(chunk)
            if cap is not None and sum(t.total for t in tails) > cap:
                over.set()
    except OSError, ValueError:
        pass  # the pipe was closed under us (the command was killed)


def _feed(stream: IO[bytes], data: bytes) -> None:
    try:
        stream.write(data)
    except OSError, ValueError:
        pass  # the command exited or closed stdin without reading it all
    finally:
        with contextlib.suppress(OSError):
            stream.close()


def _overflow_cleanup(on_overflow: OnOverflow | None, budget_s: float) -> None:
    if on_overflow is None:
        return
    with contextlib.suppress(Exception):  # best effort; the sweep removes what is left
        on_overflow(max(0.0, budget_s))


def capture(
    argv: list[str],
    *,
    timeout_s: float,
    keep_bytes: int,
    stdin: bytes | None = None,
    max_bytes: int | None = None,
    on_overflow: OnOverflow | None = None,
) -> Captured:
    """Run argv (never through a shell) and return the output tails. On timeout the command is killed and
    `timed_out` is set; on overflow it is killed, `on_overflow` runs, and `overflowed` is set."""
    start = time.monotonic()
    deadline = start + timeout_s
    proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
        argv,
        stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    out, err, over = _Tail(keep_bytes), _Tail(keep_bytes), threading.Event()
    tails = (out, err)
    assert proc.stdout is not None
    assert proc.stderr is not None
    threads = [
        threading.Thread(target=_drain, args=(proc.stdout, out, tails, over, max_bytes), daemon=True),
        threading.Thread(target=_drain, args=(proc.stderr, err, tails, over, max_bytes), daemon=True),
    ]
    if stdin is not None:
        assert proc.stdin is not None
        threads.append(threading.Thread(target=_feed, args=(proc.stdin, stdin), daemon=True))
    for t in threads:
        t.start()
    timed_out = overflowed = False
    while proc.poll() is None:
        if over.is_set():
            overflowed = True
            proc.kill()
            _overflow_cleanup(on_overflow, deadline - time.monotonic())
            break
        if time.monotonic() > deadline:
            timed_out = True
            proc.kill()
            break
        over.wait(POLL_S)
    proc.wait()
    join_until = time.monotonic() + JOIN_GRACE_S
    for t in threads:
        t.join(timeout=max(0.0, join_until - time.monotonic()))
    total = out.total + err.total
    if not (timed_out or overflowed) and max_bytes is not None and total > max_bytes:
        overflowed = True  # it wrote past the cap and exited before the poll saw it
    return Captured(
        returncode=proc.returncode,
        stdout=out.bytes(),
        stderr=err.bytes(),
        total_bytes=total,
        duration_s=round(time.monotonic() - start, 2),
        timed_out=timed_out,
        overflowed=overflowed,
    )
