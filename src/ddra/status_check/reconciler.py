"""One pass over the runs: make each run's check on GitHub match its state in Postgres.

One process at a time: a pass holds a Postgres advisory lock, and a second process skips its pass. Bounded: at most
MAX_RUNS_PER_PASS runs are tried per pass. GitHub's limits on writes are shared with the repairs, so the cap is low.
Errors stay here: they are logged once per kind, and the run is tried again later (backoff.py).
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

import psycopg

from ddra.core.states import TERMINAL, State
from ddra.github.client import DEFAULT_RATE_LIMIT_WAIT_S, GitHubClient
from ddra.github.errors import RateLimitedError, RequestRejectedError
from ddra.status_check import api, records, sync
from ddra.status_check.backoff import Backoff, owner
from ddra.status_check.records import DueRun
from ddra.status_check.targets import Allowed, Target, targets
from ddra.storage.db import Conn
from ddra.storage.lock_conn import connect_for_lock

log = logging.getLogger(__name__)
LOCK = "ddra:status-check"
LOCK_APPLICATION = "ddra-status-check"  # the session's name in pg_stat_activity
BUSY_PASSES = 8  # passes in a row that found the lock taken, before it is said (about 2 minutes)
MAX_RUNS_PER_PASS = 3
PERMISSION_PAUSE_S = 3600.0
BEFORE_PROPOSAL = frozenset({State.RECEIVED, State.PREFLIGHT, State.REPAIRING, State.VERIFYING})

ProposalId = Callable[[str], int | None]  # run id -> its proposal comment's id, once recorded


@dataclass
class Reconciler:
    database_url: str
    clients: Callable[[str], GitHubClient]
    app_id: int
    web: str  # https://github.com, for the links
    allowed: Allowed
    proposal_id: ProposalId
    backoff: Backoff = field(default_factory=Backoff)
    stopping: threading.Event = field(default_factory=threading.Event)
    _no_permission: set[str] = field(default_factory=set)  # repo owners it was said for, until a write works there
    _trouble: bool = False  # trouble was said, until a write works
    _no_link: set[str] = field(default_factory=set)  # ended runs whose proposal lookup was given up
    _no_proposal: dict[str, State] = field(default_factory=dict)  # run id -> the state a lookup found none in
    _busy: int = 0  # passes in a row that found the lock taken

    def run_once(self) -> int:
        """How many runs were written."""
        # Autocommit: a record is durable before the next GitHub call.
        with connect_for_lock(self.database_url, LOCK_APPLICATION) as conn:
            row = conn.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (LOCK,)).fetchone()
            if not (row and row[0]):
                self._say_busy()
                return 0  # another process is on it
            self._busy = 0  # the lock goes with this connection
            due = records.due(conn)
            self.backoff.keep_only({r.run_id for r in due})
            self._no_link &= {r.run_id for r in due}
            self._no_proposal = {r.run_id: s for r in due if (s := self._no_proposal.get(r.run_id)) is not None}
            # A check GitHub would not let us close waits behind the runs that have news.
            return self._pass(conn, sorted(due, key=lambda r: any(w.left_open for w in r.written.values())))

    def _pass(self, conn: Conn, due: list[DueRun]) -> int:
        tried = done = 0
        for run in due:
            if self.stopping.is_set() or tried >= MAX_RUNS_PER_PASS:
                break
            if not self.backoff.ready(run.run_id, run.repo):
                continue
            try:
                proposal = None if run.run_id in self._no_link else self._proposal(run)
            except Exception as exc:  # an ended run is written once: wait for its link, but not with the check open
                self._say_trouble(run, exc)
                if not self.backoff.failed(run.run_id, refused=True):
                    continue
                self._no_link.add(run.run_id)  # a refused write after this must not start the lookups again
                proposal = None  # it failed MAX_REFUSALS times: close the check without the link
            wanted = targets(run, self.web, proposal=proposal, listed=self.allowed(run.repo))
            stale, left = sync.stale(run, wanted), sync.still_open(run, wanted)
            again = [t for t in left if self.backoff.close_now(run.run_id, t.sha)]
            if not stale and not again:
                continue
            tried += 1
            done += self._write(conn, run, again, stale, {t.sha for t in stale + left}, proposal)
        return done

    def _write(
        self, conn: Conn, run: DueRun, again: list[Target], stale: list[Target], open_: set[str], proposal: int | None
    ) -> bool:
        """True: something was written and nothing is left to try soon. `again`: checks GitHub refused to close before.
        `open_`: every commit of the run whose check is not right yet; the run is final only when none is left."""
        wrote = False
        target = (again + stale)[0]
        try:
            gh = self.clients(run.repo)
            for target in again + stale:
                try:
                    sync.write(conn, gh, self.app_id, run, target, proposal=proposal, last=open_ == {target.sha})
                except RequestRejectedError as exc:
                    if target not in again or not api.about_this_check(exc):
                        raise
                    self.backoff.close_later(run.run_id, target.sha)  # recorded and said once already
                    continue
                open_.discard(target.sha)
                wrote = True
        except psycopg.Error:
            raise  # the database: the whole pass fails, and the loop tries again
        except RateLimitedError as exc:
            self.backoff.pause_account(run.repo, exc.retry_after_s)
            self._say_trouble(run, exc)
            return False
        except RequestRejectedError as exc:
            if api.lacks_permission(exc):
                self.backoff.pause_account(run.repo, PERMISSION_PAUSE_S)
                self._say_no_permission(run)
            elif api.secondary_rate_limit(exc):
                self.backoff.pause_account(run.repo, DEFAULT_RATE_LIMIT_WAIT_S)
                self._say_trouble(run, exc)
            elif self.backoff.failed(run.run_id, refused=not api.bad_credentials(exc)):
                then = ""
                if sync.give_up(conn, run, target, proposal=proposal, last=open_ == {target.sha}):
                    self.backoff.close_later(run.run_id, target.sha)
                    then = "; it is still open, so closing it is tried again every hour"
                log.warning("run %s: status check left as it is, GitHub refused it: %s%s", run.run_id, exc, then)
            return False
        except Exception as exc:  # GitHub down, an answer of another shape, the App key: never the run's problem
            self.backoff.failed(run.run_id, refused=False)
            self._say_trouble(run, exc)
            return False
        if wrote:
            self.backoff.worked(run.run_id)
            self._no_permission.discard(owner(run.repo))
            self._trouble = False
        return wrote

    def _proposal(self, run: DueRun) -> int | None:
        """None: the run has no proposal. While the run is open it may also mean that the lookup failed: the state is
        still shown, and the link follows. For an ended run a failed lookup raises.

        A miss holds until the state changes: a lookup reads the run's steps, and a run on the auto route has no
        proposal for days. Not while the run waits for approval: the comment is posted a little after that state."""
        if run.proposal is not None or run.state in BEFORE_PROPOSAL:
            return run.proposal
        if self._no_proposal.get(run.run_id) is run.state:
            return None
        try:
            found = self.proposal_id(run.run_id)
            if found is None and run.state is not State.AWAITING_APPROVAL:
                self._no_proposal[run.run_id] = run.state
            return found
        except Exception as exc:
            if run.state in TERMINAL:
                raise
            log.debug("run %s: its proposal comment id was not read (%s)", run.run_id, type(exc).__name__)
            return None

    def _say_busy(self) -> None:
        self._busy += 1
        if self._busy == BUSY_PASSES:
            log.warning(
                "status checks are not written: another session has held the lock %s for %d passes in a row"
                " (application %s in pg_stat_activity); trying again every pass",
                LOCK,
                BUSY_PASSES,
                LOCK_APPLICATION,
            )

    def _say_no_permission(self, run: DueRun) -> None:
        if owner(run.repo) not in self._no_permission:
            log.warning(
                "status checks are not written: the App's installation lacks the permission checks: write (seen on"
                " %s). Runs go on without them. `ddra-admin doctor %s` says how to add it; tried again every hour",
                run.repo,
                run.repo,
            )
        self._no_permission.add(owner(run.repo))

    def _say_trouble(self, run: DueRun, exc: Exception) -> None:
        if not self._trouble:
            log.warning("run %s: status check not written (%s); trying again later", run.run_id, exc)
        self._trouble = True
