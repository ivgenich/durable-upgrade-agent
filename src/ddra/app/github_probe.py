"""One small GitHub read when nothing else has reached GitHub for a while, so that the age of the last contact says
whether GitHub can be reached with working credentials, and not how busy the service is.

In webhook mode an idle service may not call GitHub for hours. Without this read its age would grow like that of a
service whose App key was revoked, and the alert (alert/github_contact.py) would be false. With it, an idle service
makes one request every 15 minutes, and a busy or polling one makes none.

The read is `GET /repos/{a listed repo}` with that repo's installation token, as a run makes it. `GET /app` would be
cheaper still, but it works for an App that was suspended or uninstalled. After a failure the next repo is asked, so one
repo that was deleted or left the installation is no outage. It has a loop of its own: the heartbeat and the inbox must
not wait for a GitHub that does not answer.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable

from ddra.core.outside_calls import GITHUB, Calls
from ddra.github.client import GitHubClient
from ddra.github.errors import RateLimitedError

log = logging.getLogger(__name__)
TICK_S = 60.0
QUIET_S = 900.0  # ask only when there was no contact for this long

Clients = Callable[[str], GitHubClient]


class GitHubProbe:
    def __init__(
        self,
        repos: tuple[str, ...],
        clients: Callable[[], Clients],
        *,
        calls: Calls = GITHUB,
        clock: Callable[[], float] = time.monotonic,
        tick_s: float = TICK_S,
    ) -> None:
        self._repos = repos
        self._make_clients = clients  # made at the first probe: a service that never needs one needs no App key for it
        self._clients: Clients | None = None
        self._calls = calls
        self._clock = clock
        self._tick_s = tick_s
        self._next = 0
        self._not_before = 0.0
        self._failing = False
        self._task: asyncio.Task[None] | None = None

    def probe_once(self) -> None:
        age = self._calls.age_s()
        if age is not None and age < QUIET_S:
            self._failing = False
            return
        if self._clock() < self._not_before:  # GitHub said how long to wait
            return
        repo = self._repos[self._next % len(self._repos)]
        try:
            if self._clients is None:
                self._clients = self._make_clients()
            self._clients(repo).get(f"/repos/{repo}")
        except Exception as exc:  # GitHub down, a refusal, a key that cannot be read: all are "no contact"
            self._next += 1
            if isinstance(exc, RateLimitedError):
                self._not_before = self._clock() + exc.retry_after_s
            if not self._failing:
                log.warning("no contact with GitHub for %.0f min: %s: %s", (age or 0.0) / 60, type(exc).__name__, exc)
            self._failing = True
            return
        if self._failing:
            log.info("GitHub answers again")
        self._failing = False

    def start(self) -> None:
        self._calls.contact()  # the age counts from the start of the service
        self._task = asyncio.create_task(self._run(), name="ddra-github-probe")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self._tick_s)
            await asyncio.to_thread(self.probe_once)
