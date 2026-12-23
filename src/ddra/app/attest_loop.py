"""The loop in ddra-serve that signs approval records (attest/signer.py). Built only with DDRA_ATTEST_KEY_PATH set.

The key is read here, once, before the service starts: a file that cannot be used stops the start."""

import asyncio
import contextlib
import logging

from ddra.attest import keys
from ddra.attest.signer import Signer
from ddra.core.config import Settings

log = logging.getLogger(__name__)
INTERVAL_S = 30.0


def build(settings: Settings) -> AttestLoop | None:
    if settings.attest_key_path is None:
        return None
    key = keys.load_private(settings.attest_key_path.expanduser())
    log.info("approval records are signed with the key %s", key.key_id)
    return AttestLoop(Signer(settings.database_url, key))


class AttestLoop:
    def __init__(self, signer: Signer, interval_s: float = INTERVAL_S) -> None:
        self._signer = signer
        self._interval_s = interval_s
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="ddra-attest")

    async def stop(self) -> None:
        self._signer.stopping.set()  # a pass on its worker thread ends after the run it is on
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _run(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self._signer.run_once)
            except Exception:
                log.exception("approval records: the pass failed; retrying in %.0fs", self._interval_s)
            await asyncio.sleep(self._interval_s)
