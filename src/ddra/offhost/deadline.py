"""One total deadline over a whole HTTP request: connect, TLS, sending the body, the answer's headers and its body.

httpx's timeouts are per network operation, so a server that sends one header byte a minute would hold a request
for weeks. Here a timer thread shuts the request's socket down when the deadline passes: the blocked read or write
returns at once and httpx raises. The socket is found through httpx's `trace` extension, after the TCP connect and
again after the TLS handshake (the TLS socket replaces the plain one). Connecting itself is bounded by httpx's
connect timeout.
"""

import contextlib
import socket
import threading
import time
from types import TracebackType
from typing import Any

from ddra.offhost.transport import CopyError

STREAM_EVENTS = ("connection.connect_tcp.complete", "connection.start_tls.complete")


class Deadline:
    def __init__(self, seconds: float, what: str) -> None:
        self.seconds, self.what = seconds, what
        self.at = time.monotonic() + seconds
        self.expired = False
        self._socks: list[socket.socket] = []
        self._lock = threading.Lock()
        self._timer = threading.Timer(max(seconds, 0.0), self._fire)
        self._timer.daemon = True

    def __enter__(self) -> Deadline:
        self._timer.start()
        return self

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        self._timer.cancel()

    def trace(self, event: str, info: dict[str, Any]) -> None:
        """httpx `trace` extension: remember each socket the request uses."""
        if event not in STREAM_EVENTS:
            return
        stream = info.get("return_value")
        sock = stream.get_extra_info("socket") if stream is not None else None
        if not isinstance(sock, socket.socket):
            return
        with self._lock:
            self._socks.append(sock)
            late = self.expired
        if late:
            _shut(sock)

    def _fire(self) -> None:
        with self._lock:
            self.expired = True
            socks = list(self._socks)
        for sock in socks:
            _shut(sock)

    def error(self) -> CopyError:
        return CopyError(f"{self.what} took over {self.seconds:.0f} s")

    def check(self) -> None:
        """Between chunks: raise once the deadline has passed."""
        if self.expired or time.monotonic() > self.at:
            raise self.error()


def _shut(sock: socket.socket) -> None:
    with contextlib.suppress(OSError):  # already closed
        sock.shutdown(socket.SHUT_RDWR)
