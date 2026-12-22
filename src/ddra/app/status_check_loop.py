"""The status check's own loop in ddra-serve (status_check/reconciler.py), apart from the drain loop, so a slow GitHub
answer here delays no run. Built only with DDRA_STATUS_CHECK=true; without it there is no loop and no GitHub call."""

import asyncio
import contextlib
import logging

from ddra.app.poller import Clients
from ddra.core.config import Settings
from ddra.status_check.reconciler import Reconciler
from ddra.status_check.targets import Allowed, web_base
from ddra.workflows.notice_steps import recorded_proposal_id

log = logging.getLogger(__name__)
INTERVAL_S = 15.0  # a state that lasts less than this may never show; the next one does


def build(settings: Settings, clients: Clients, allowed: Allowed) -> Reconciler:
    if settings.github_app_id is None:
        raise RuntimeError("DDRA_STATUS_CHECK needs DDRA_GITHUB_APP_ID: our checks are told from CI by the App's id")
    return Reconciler(
        settings.database_url,
        clients,
        settings.github_app_id,
        web_base(settings.github_api_url),
        allowed,
        recorded_proposal_id,
    )


class StatusCheckLoop:
    def __init__(self, reconciler: Reconciler, interval_s: float = INTERVAL_S) -> None:
        self._reconciler = reconciler
        self._interval_s = interval_s
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="ddra-status-check")

    async def stop(self) -> None:
        self._reconciler.stopping.set()  # a pass on its worker thread ends after the run it is on
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _run(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self._reconciler.run_once)
            except Exception:
                log.exception("status check pass failed; retrying in %.0fs", self._interval_s)
            await asyncio.sleep(self._interval_s)
