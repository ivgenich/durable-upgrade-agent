"""Background inbox drain: a pass every few seconds, and at once when a new delivery is stored.

Each pass opens its own connection, so a database restart costs one failed pass, not the loop.
Several passes (or several processes) may overlap: the processor claims rows with SKIP LOCKED.
"""

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import Callable

from ddra.app.engine import DBOSEngine, Engine
from ddra.app.run_cleanup import remove_run_leftovers
from ddra.core.states import TERMINAL, IllegalTransitionError, State
from ddra.publish import ledger
from ddra.storage import runs
from ddra.storage.db import Conn, connect
from ddra.storage.inbox_processor import Processed, drain
from ddra.storage.inbox_sweep import RETENTION_DAYS, Swept, sweep
from ddra.workflows import notice_ids, notice_steps, run_endings
from ddra.workflows.dbos_setup import APPLICATION_VERSION
from ddra.workflows.run_steps import SUCCESSOR_GRACE_S as SUCCESSOR_GRACE_S
from ddra.workflows.run_steps import create_successor
from ddra.workflows.workflow_health import ACTIVE, DBOSWorkflows, EngineWorkflows, WorkflowInfo, Workflows

Successor = Callable[[str, int, str], str | None]  # (repo, pr, ended run id) -> new run id or None

log = logging.getLogger(__name__)
DEAD_WORKFLOW = frozenset({"ERROR", "CANCELLED", "MAX_RECOVERY_ATTEMPTS_EXCEEDED"})
RESUME_EVERY_PASSES = 12  # also repair dead or never-started runs while the service stays up (about once a minute)
SUCCESSOR_WINDOW_S = 24 * 3600.0  # after this, an unsettled superseded PR is left alone
# A live workflow records a step at least every wait poll (15 min) and a repair round takes hours, so this long
# without any step means nothing is running it. Longer than the 7-day approval wait, to be safe.
STALL_S = 8 * 24 * 3600.0
NOTICE_WINDOW_S = 7 * 24 * 3600.0  # a notice still INTENT is started again for this long, then left alone


class Drainer:
    def __init__(
        self,
        database_url: str,
        engine: Engine,
        interval_s: float = 5.0,
        cleanup: Callable[[str], object] = remove_run_leftovers,
        successor: Successor = create_successor,
        workflows: Workflows | None = None,
        inbox_retention_days: float = RETENTION_DAYS,
    ) -> None:
        self._retention_days = inbox_retention_days
        self._url = database_url
        if workflows is None:
            dbos = isinstance(engine, DBOSEngine)
            workflows = DBOSWorkflows(database_url) if dbos else EngineWorkflows(engine)
        self._workflows = workflows
        self._slot_watch: threading.Event | None = None
        self._cleanup = cleanup
        self._successor = successor
        self._engine = engine
        self._interval_s = interval_s
        self._event = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[None] | None = None
        self.last_pass_at: float | None = None  # time.monotonic() after the loop's last pass, for /healthz

    def run_once(self) -> list[Processed]:
        with connect(self._url) as conn:
            return drain(conn, self._engine.start, self._engine.wake)

    def sweep_inbox(self) -> Swept:
        """Mark deliveries that used up their attempts dead (audited) and delete processed rows past retention."""
        with connect(self._url) as conn:
            swept = sweep(conn, retention_days=self._retention_days)
        if swept.dead:
            log.error("inbox deliveries marked dead after repeated failures: %s", swept.dead)
        return swept

    def resume_active(self) -> int:
        """For every non-terminal run: start its workflow if it never started (a crash between commit and start), or
        end the run if its workflow is dead (cancelled, replay diverged, out of recovery attempts), was started by a
        retired application version (DBOS only recovers its own version, so it would block its PR forever), or has
        recorded no step for STALL_S. Each run it ends gets a notice on its PR (notice_workflow.py). Then give PRs
        left without a run after a supersede their successor. Each row commits on its own and one bad row does not
        stop the pass. Returns how many runs it started or attached to (a notice is not a run: not counted).

        First, PENDING workflows of executors whose slot no live process holds are recovered into this process."""
        try:
            if dead := self._workflows.recover_dead_executors():
                log.warning("recovered the pending workflows of dead executors %s", dead)
        except Exception:
            log.exception("recovering dead executors failed; the next pass retries")
        with connect(self._url) as conn:
            self._resume_notices(conn)
            rows = conn.execute("SELECT run_id FROM repair_runs WHERE NOT terminal").fetchall()
            conn.commit()
            started = 0
            for (raw,) in rows:
                run_id = str(raw)
                try:
                    started += self._resume_one(conn, run_id)
                except Exception:  # one bad row (a DBOS or DB error for this run) must not stop the pass
                    log.exception("run %s: resume check failed; the next pass retries", run_id)
                    conn.rollback()
            started += self._settle_successors(conn)
        return started

    def _resume_one(self, conn: Conn, run_id: str) -> int:
        """1 if it started (or attached to) the run's workflow, 0 if it ended a dead one."""
        info = self._workflows.info(run_id, idle_after_s=STALL_S)
        if info is not None and (why := self._unhealthy(info)) is not None:
            self._end_dead(conn, run_id, why, info)
            return 0
        self._engine.start(run_id)
        return 1

    def _unhealthy(self, info: WorkflowInfo) -> str | None:
        if info.status in DEAD_WORKFLOW:
            return info.status
        if info.status not in ACTIVE:
            return None
        if info.app_version and info.app_version != APPLICATION_VERSION:
            # A live process of the old version may still be running it (a rolling restart): leave it to that one.
            return None if self._workflows.executor_alive(info.executor_id) else "VERSION_RETIRED"
        if info.idle_s is not None and info.idle_s > STALL_S:
            return "STALLED"
        return None

    def _end_dead(self, conn: Conn, run_id: str, status: str, info: WorkflowInfo | None = None) -> None:
        try:
            if status in DEAD_WORKFLOW:
                # Its repair round, a child workflow with its own recovery count, may still be alive and would keep
                # making paid model calls for a run that has ended: cancel it with the parent.
                self._workflows.cancel(run_id)
                ended = run_endings.end_after_error(conn, run_id, f"workflow_{status.lower()}", f"workflow {status}")
            else:
                self._workflows.cancel(run_id)  # if anything ever runs it again, it stops at its next step
                ended = self._end_unhealthy(conn, run_id, status, info)
            if ended is not None:  # in the ending's transaction: a crash before the start below leaves the row
                notice_steps.record_due(conn, run_id, self._repo(conn, run_id))
            conn.commit()
        except IllegalTransitionError:  # the run ended between the read and now: nothing to repair
            conn.rollback()
            return
        if ended is not None:
            self._cleanup(run_id)
            error = info.error if info else None
            log.error("run %s: workflow %s; marked %s (%s); error: %s", run_id, status, ended[0], ended[1], error)
            self._notice(run_id)

    @staticmethod
    def _repo(conn: Conn, run_id: str) -> str:
        run = runs.get(conn, run_id)
        assert run is not None  # just ended in this transaction
        return run.repo

    def _notice(self, run_id: str) -> None:
        try:
            self._workflows.notice(run_id)
        except Exception:
            log.exception("run %s: could not start its notice; the next pass retries", run_id)

    def _resume_notices(self, conn: Conn) -> None:
        """Start the notice of every run ended here whose notice row is still INTENT: a crash between the ending's
        commit and the start, or a start that failed. A notice already running or done is only attached to."""
        try:
            pending = ledger.open_comment_intents(conn, notice_ids.SUFFIX, max_age_s=NOTICE_WINDOW_S)
            conn.commit()
        except Exception:
            log.exception("reading the pending notices failed; the next pass retries")
            conn.rollback()
            return
        for run_id in pending:
            self._notice(run_id)

    @staticmethod
    def _end_unhealthy(conn: Conn, run_id: str, status: str, info: WorkflowInfo | None) -> tuple[State, str] | None:
        if status == "VERSION_RETIRED":
            version = info.app_version if info else None
            return run_endings.end_after_error(conn, run_id, "workflow_version_retired", f"started by {version}")
        run = runs.get(conn, run_id)
        if run is None or run.state in TERMINAL:
            return None
        idle = info.idle_s if info else None
        runs.transition(conn, run_id, State.NEEDS_HUMAN, reason="workflow_stalled", data={"idle_s": idle})
        return State.NEEDS_HUMAN, "workflow_stalled"

    def _settle_successors(self, conn: Conn) -> int:
        unsettled = runs.unsettled_superseded(conn, min_age_s=SUCCESSOR_GRACE_S, max_age_s=SUCCESSOR_WINDOW_S)
        conn.commit()
        started = 0
        for run in unsettled:
            try:
                successor = self._successor(run.repo, run.pr_number, run.run_id)
            except Exception:
                log.exception("run %s: successor creation failed; the next pass retries", run.run_id)
                continue
            if successor is not None:
                self._engine.start(successor)
                started += 1
                log.warning("run %s: started its missing successor %s", run.run_id, successor)
        return started

    def nudge(self) -> None:
        """Ask for a pass now. Safe from any thread."""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._event.set)

    def start(self) -> None:
        self._slot_watch = self._workflows.watch_slot()  # exits the process if its executor slot is ever lost
        self._loop = asyncio.get_running_loop()
        self.last_pass_at = time.monotonic()  # the start-up resume pass has just run
        self._task = asyncio.create_task(self._run(), name="ddra-drain")

    async def stop(self) -> None:
        if self._slot_watch is not None:
            self._slot_watch.set()
            self._slot_watch = None
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _run(self) -> None:
        passes = 0
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._event.wait(), timeout=self._interval_s)
            self._event.clear()
            passes += 1  # counted even when the drain fails, so the reaper and the sweep still run meanwhile
            try:
                done = await asyncio.to_thread(self.run_once)
            except Exception:
                log.exception("inbox drain pass failed; retrying in %.0fs", self._interval_s)
                done = []
            for item in done:
                log.info("delivery %s -> %s %s", item.delivery_id, item.action, item.run_id or "")
            if passes % RESUME_EVERY_PASSES == 0:
                try:
                    await asyncio.to_thread(self.resume_active)
                except Exception:
                    log.exception("resume pass failed")
                try:
                    await asyncio.to_thread(self.sweep_inbox)
                except Exception:
                    log.exception("inbox sweep failed")
            self.last_pass_at = time.monotonic()
