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
            return self._pass(conn, due)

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
            if not (stale := sync.stale(run, wanted)):
                continue
            tried += 1
            done += self._write(conn, run, stale, wanted[-1], proposal)
        return done

    def _write(self, conn: Conn, run: DueRun, stale: list[Target], last: Target, proposal: int | None) -> bool:
        """True: every stale check of the run was written."""
        target = stale[0]
        try:
            gh = self.clients(run.repo)
            for target in stale:
                sync.write(conn, gh, self.app_id, run, target, proposal=proposal, last=target is last)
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
                sync.give_up(conn, run, target, proposal=proposal, last=target is last)
                log.warning("run %s: status check left as it is, GitHub refused it: %s", run.run_id, exc)
            return False
        except Exception as exc:  # GitHub down, an answer of another shape, the App key: never the run's problem
            self.backoff.failed(run.run_id, refused=False)
            self._say_trouble(run, exc)
            return False
        self.backoff.worked(run.run_id)
        self._no_permission.discard(owner(run.repo))
        self._trouble = False
        return True

    def _proposal(self, run: DueRun) -> int | None:
        """None: the run has no proposal. While the run is open it may also mean that the lookup failed: the state is
        still shown, and the link follows. For an ended run a failed lookup raises."""
        if run.proposal is not None or run.state in BEFORE_PROPOSAL:
            return run.proposal
        try:
            return self.proposal_id(run.run_id)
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
