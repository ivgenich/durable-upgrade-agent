"""A beat into service_heartbeat every minute while the service runs, from its own task: the drain loop can be busy
for a long pass, and a monitor must not read that as the service being down."""

import asyncio
import contextlib
import logging

from ddra.storage import heartbeat
from ddra.storage.db import connect

log = logging.getLogger(__name__)
INTERVAL_S = 60.0


class Heartbeat:
    def __init__(self, database_url: str, *, version: str, ingest: str, interval_s: float = INTERVAL_S) -> None:
        self._url = database_url
        self._version = version
        self._ingest = ingest
        self._interval_s = interval_s
        self._task: asyncio.Task[None] | None = None

    def beat(self, *, started: bool = False) -> None:
        with connect(self._url) as conn:
            heartbeat.beat(conn, version=self._version, ingest=self._ingest, started=started)

    def start(self) -> None:
        """The loop; the caller records the first beat (`beat(started=True)`, on a worker thread)."""
        self._task = asyncio.create_task(self._run(), name="ddra-heartbeat")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self._interval_s)
            try:
                await asyncio.to_thread(self.beat)
            except Exception:
                log.exception("heartbeat failed; next try in %.0fs", self._interval_s)
