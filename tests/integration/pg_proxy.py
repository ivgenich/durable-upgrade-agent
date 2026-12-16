"""Test helper: a tiny TCP forwarder in front of Postgres that can be cut for N seconds: models a Postgres restart
(every connection dropped, new connections refused, then service again) without touching the shared server."""

import contextlib
import socket
import threading
import time


class PgProxy:
    def __init__(self, target_host: str, target_port: int) -> None:
        self.target = (target_host, target_port)
        self._pairs: list[tuple[socket.socket, socket.socket]] = []
        self._lock = threading.Lock()
        self._listener: socket.socket | None = None
        self.port = 0
        self._listen(0)

    def _listen(self, port: int) -> None:
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        s.listen(64)
        self.port = s.getsockname()[1]
        self._listener = s
        threading.Thread(target=self._accept, args=(s,), daemon=True).start()

    def _accept(self, listener: socket.socket) -> None:
        while True:
            try:
                client, _ = listener.accept()
            except OSError:
                return
            try:
                upstream = socket.create_connection(self.target)
            except OSError:
                client.close()
                continue
            with self._lock:
                self._pairs.append((client, upstream))
            for a, b in ((client, upstream), (upstream, client)):
                threading.Thread(target=self._pump, args=(a, b), daemon=True).start()

    @staticmethod
    def _pump(src: socket.socket, dst: socket.socket) -> None:
        try:
            while data := src.recv(65536):
                dst.sendall(data)
        except OSError:
            pass
        for s in (src, dst):
            with contextlib.suppress(OSError):
                s.close()

    def cut(self, seconds: float) -> None:
        """Drop every connection and refuse new ones for `seconds`, then listen again (in the background)."""
        port = self.port
        assert self._listener is not None
        _stop_listening(self._listener)
        with self._lock:
            pairs, self._pairs = self._pairs, []
        for a, b in pairs:
            for s in (a, b):
                with contextlib.suppress(OSError):
                    s.shutdown(socket.SHUT_RDWR)
                s.close()

        def back() -> None:
            time.sleep(seconds)
            self._listen(port)

        threading.Thread(target=back, daemon=True).start()

    def close(self) -> None:
        if self._listener is not None:
            _stop_listening(self._listener)


def _stop_listening(listener: socket.socket) -> None:
    """On Linux, close() alone leaves the socket listening while a thread is blocked in accept(), so a "refused"
    connect still gets through; shutdown() first stops it there. macOS refuses after close() and raises on
    shutdown() of a listening socket, which is ignored."""
    with contextlib.suppress(OSError):
        listener.shutdown(socket.SHUT_RDWR)
    listener.close()
