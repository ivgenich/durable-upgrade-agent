"""The alert passes' database read is bounded as a whole: a server that takes the connection and then never
answers is the "database did not answer" alert in seconds, not a pass held until systemd stops it."""

import socket
import threading
import time
from collections.abc import Iterator

import pytest

from ddra.alert import cli
from ddra.core.config import Settings
from ddra.mac import db_read


@pytest.fixture
def hung_server() -> Iterator[str]:
    """A TCP server that accepts every connection and never sends a byte."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    held: list[socket.socket] = []
    stop = threading.Event()

    def accept() -> None:
        srv.settimeout(0.2)
        while not stop.is_set():
            try:
                held.append(srv.accept()[0])
            except TimeoutError:
                continue

    t = threading.Thread(target=accept, daemon=True)
    t.start()
    yield f"postgresql://x@127.0.0.1:{srv.getsockname()[1]}/ddra?sslmode=disable"
    stop.set()
    t.join()
    for c in held:
        c.close()
    srv.close()


def test_a_server_that_never_answers_is_the_timeout_alert_within_the_limit(
    hung_server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(db_read, "LIMIT_S", 1.0)  # the connect bound (10 s) is longer: the whole-read bound acts
    started = time.monotonic()
    found = cli.database_alerts(Settings(_env_file=None, database_url=hung_server))  # type: ignore[call-arg]
    assert time.monotonic() - started < 5
    assert [a.key for a in found] == ["db:timeout"]
    assert "did not answer in time (ReadTimeoutError)" in found[0].text
    assert "restart ddra-serve" in found[0].text
