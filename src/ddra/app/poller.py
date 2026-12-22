"""Poll mode (DDRA_INGEST=poll): list GitHub instead of receiving webhooks, so no public endpoint is needed.

Every DDRA_POLL_S seconds, for each repo in DDRA_REPOS, the poller lists:
- the open PRs (the ones by the repo's update bots become `pull_request` events);
- for each PR with an active run: its comments and reviews, and the check suites on the commits we pushed;
- a PR with an active run that is no longer open, to see that it was closed.

It writes each as a synthetic delivery into the same `webhook_inbox` (github/poll_events.py: deterministic ids, so
the existing dedup and router work unchanged) and asks the drainer for a pass. Lists use ETags and are read page by
page (github/conditional.py). Comments are listed from the newest one already seen (`since` moves forward), so a
long PR thread never hides a new `/ddra approve`. A rate limit (403/429) backs that repo off for the Retry-After
time. Any other error on one PR's lists is logged and that PR skipped for this pass; the repo's other PRs go on.

Names: every event carries the repo's name as GitHub spells it (read each pass with a conditional GET), as a
webhook does, so a repo listed in another case is served and one PR never gets a run per spelling.

Old PRs: a bump PR opened more than DDRA_POLL_START_MAX_AGE_H hours ago (default 72), or before the service first
ran against this database, gets no run from polling. Switching poll mode on must not start a paid run on every old
bump PR. A PR that has ever had a run, active or ended, is still followed: a new head on it (Dependabot rebased it)
starts a run, as a webhook would; the same head never starts a second one. Start an old one by hand with
`ddra-live`.

One event the inbox cannot store (or any other error on it) is logged and skipped: the pass goes on with the rest
of that repo and with the other repos. Any other error on one repo (a GitHub answer of a shape the code does not
expect, say) skips that repo for the pass; the other repos are still polled. Only a lost database connection fails
the whole pass.

A renamed or transferred repo: GitHub answers its old name with 301. The client does not follow it (MovedError,
github/client.py), so the repo is skipped each pass with a warning that names it until the settings list the new
name.

The first pass runs at once when the service starts (the catch-up): a Mac that slept or rebooted loses nothing,
because everything still open on GitHub is listed again and the inbox drops what it has already seen.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from ddra.core.update_bots import BotsFor, default_bots
from ddra.github import poll_events
from ddra.github.client import GitHubClient
from ddra.github.conditional import ConditionalCache
from ddra.github.errors import GitHubError, RateLimitedError
from ddra.github.poll_events import PollEvent
from ddra.storage import heartbeat, inbox, poll_targets
from ddra.storage.db import Conn, connect

log = logging.getLogger(__name__)
PER_PAGE = 100
SINCE_MARGIN = timedelta(minutes=10)  # comments a little older than the run: clock skew between GitHub and the Mac

Clients = Callable[[str], GitHubClient]


@dataclass
class PassResult:
    stored: int = 0  # new inbox rows
    seen: int = 0  # synthetic events built (new or not)
    skipped: list[str] = field(default_factory=list)  # repos backed off or failed this pass


class Poller:
    def __init__(
        self,
        database_url: str,
        repos: tuple[str, ...],
        clients: Clients,
        *,
        interval_s: float,
        nudge: Callable[[], None] = lambda: None,
        clock: Callable[[], float] = time.monotonic,
        start_max_age_h: float = 72.0,
        wall: Callable[[], datetime] = lambda: datetime.now(UTC),
        bots_for: BotsFor = default_bots,
    ) -> None:
        self._bots_for = bots_for  # the repo's update bots; the service always sets it (app/main.py)
        self._max_age = timedelta(hours=start_max_age_h)
        self._wall = wall
        self._comments_since: dict[str, str] = {}  # run id -> updated_at of the newest comment seen
        self._url = database_url
        self._repos = repos
        self._clients = clients
        self._interval_s = interval_s
        self._nudge = nudge
        self._clock = clock
        self.cache = ConditionalCache()
        self.backoff_until: dict[str, float] = {}
        self._failing: dict[str, str] = {}  # repo -> the unexpected error its last pass logged with a traceback
        self.last_pass_at: float | None = None  # time.monotonic() after the last pass, failed or not, for /healthz
        self._task: asyncio.Task[None] | None = None

    def poll_once(self) -> PassResult:
        result = PassResult()
        with connect(self._url) as conn:
            for repo in self._repos:
                self._poll_repo(conn, repo, result)
        if result.stored:
            self._nudge()
        return result

    def not_before(self, conn: Conn) -> datetime:
        """The cut-off for starting runs: the later of (now - max age) and the service's first start."""
        cutoff = self._wall() - self._max_age
        first = heartbeat.first_started(conn)
        conn.commit()
        return cutoff if first is None else max(cutoff, first)

    def _poll_repo(self, conn: Conn, repo: str, result: PassResult) -> None:
        if self.backoff_until.get(repo, 0.0) > self._clock():
            result.skipped.append(repo)
            return
        try:
            for event in self._events(conn, repo):
                result.seen += 1
                result.stored += self._store(conn, repo, event)
        except RateLimitedError as exc:
            self.backoff_until[repo] = self._clock() + exc.retry_after_s
            log.warning("poll %s: rate limited, backing off %.0fs", repo, exc.retry_after_s)
            result.skipped.append(repo)
        except GitHubError as exc:  # a renamed or moved repo too (MovedError names it)
            log.warning("poll %s: %s; trying again next pass", repo, exc)
            result.skipped.append(repo)
        except Exception as exc:
            if conn.closed or conn.broken:
                raise  # the database is gone: the whole pass fails and the loop tries again
            conn.rollback()  # a failed statement must not block the next repo's reads
            self._unexpected(repo, exc)
            result.skipped.append(repo)
        else:
            self._failing.pop(repo, None)

    def _unexpected(self, repo: str, exc: Exception) -> None:
        """The traceback once; the same error again on later passes is one line, until a pass on the repo works."""
        said = f"{type(exc).__name__}: {exc}"
        if self._failing.get(repo) == said:
            log.warning("poll %s: unexpected error again (%s); skipping this repo for this pass", repo, said)
            return
        self._failing[repo] = said
        log.exception("poll %s: unexpected error; skipping this repo for this pass", repo)

    @staticmethod
    def _store(conn: Conn, repo: str, event: PollEvent) -> bool:
        """One event; an error on it is logged and skipped, never the rest of the pass (inbox.store runs in its own
        transaction, so the connection is usable after)."""
        try:
            return inbox.store(conn, delivery_id=event.delivery_id, event=event.event, payload=event.payload)
        except Exception:
            if conn.closed or conn.broken:
                raise  # the database is gone: the whole pass fails and the loop tries again
            log.exception("poll %s: event %s not stored; skipped", repo, event.delivery_id)
            return False

    def canonical(self, gh: GitHubClient, listed: str) -> str:
        """The repo's name as GitHub spells it (GET /repos/{repo}, a conditional request: unchanged, it costs no
        rate limit). Its webhooks carry that spelling, and run ids and the one-run-per-PR index use it, so a repo
        listed as `Acme/Widget` must give the same events as GitHub's `acme/widget`. A name that differs by more than
        case (a renamed repo) is not adopted: the listed one is kept."""
        name = (self.cache.get(gh, f"/repos/{listed}") or {}).get("full_name")
        return name if isinstance(name, str) and name.lower() == listed.lower() else listed

    def _events(self, conn: Conn, listed: str) -> Iterator[PollEvent]:
        """Yielded list by list and stored as they come: a rate limit half-way keeps what was already stored."""
        gh = self._clients(listed)
        repo = self.canonical(gh, listed)
        watched = poll_targets.active(conn, repo)
        not_before = self.not_before(conn)
        pulls = self.cache.get_all(gh, f"/repos/{repo}/pulls", state="open", per_page=PER_PAGE)
        known = poll_targets.known_prs(conn, repo)  # active or ended: a new head on any of them may start a run
        conn.commit()
        bots = self._bots_for(repo)
        yield from poll_events.from_open_pulls(repo, pulls, bots=bots, not_before=not_before, watched=known)
        open_numbers = {int(p["number"]) for p in pulls}
        for run in watched:
            try:
                yield from self._run_events(gh, repo, run, open_numbers)
            except RateLimitedError:
                raise  # the whole repo backs off
            except GitHubError as exc:  # one bad PR (a 404 for a gone commit) must not hide the others
                log.warning("poll %s#%d: %s; skipping this PR for this pass", repo, run.pr_number, exc)

    def _run_events(
        self, gh: GitHubClient, repo: str, run: poll_targets.Watched, open_numbers: set[int]
    ) -> Iterator[PollEvent]:
        n = run.pr_number
        if n not in open_numbers:
            yield from poll_events.from_closed_pull(repo, self.cache.get(gh, f"/repos/{repo}/pulls/{n}"))
        start = (run.created_at - SINCE_MARGIN).strftime("%Y-%m-%dT%H:%M:%SZ")
        since = max(start, self._comments_since.get(run.run_id, start))
        comments = self.cache.get_all(gh, f"/repos/{repo}/issues/{n}/comments", since=since, per_page=PER_PAGE)
        yield from poll_events.from_comments(repo, n, comments)
        stamps = [str(c.get("updated_at") or c.get("created_at") or "") for c in comments]
        if newest := max(stamps, default=""):
            self._comments_since[run.run_id] = max(since, newest)  # GitHub's `since` is inclusive: no gap
        reviews = self.cache.get_all(gh, f"/repos/{repo}/pulls/{n}/reviews", per_page=PER_PAGE)
        yield from poll_events.from_reviews(repo, n, reviews)
        for sha in run.our_commits:
            suites = self.cache.get_all(
                gh, f"/repos/{repo}/commits/{sha}/check-suites", key="check_suites", per_page=PER_PAGE
            )
            yield from poll_events.from_check_suites(repo, suites)

    # ---- the loop ---------------------------------------------------------------------------------

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="ddra-poll")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def catch_up(self) -> PassResult | None:
        """One pass now, at service start, before the loop's first wait. A failure is logged, never fatal: the
        loop's next pass tries again."""
        try:
            done = await asyncio.to_thread(self.poll_once)
        except Exception:
            log.exception("catch-up poll failed; the next pass is in %.0fs", self._interval_s)
            return None
        finally:
            self.last_pass_at = time.monotonic()
        log.info("catch-up poll: %d new events from %d seen, skipped %s", done.stored, done.seen, done.skipped)
        return done

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self._interval_s)
            try:
                done = await asyncio.to_thread(self.poll_once)
                if done.stored:
                    log.info("poll: %d new events from %d seen", done.stored, done.seen)
            except Exception:
                log.exception("poll pass failed; retrying in %.0fs", self._interval_s)
            self.last_pass_at = time.monotonic()
