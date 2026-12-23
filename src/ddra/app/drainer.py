"""Background inbox drain: a pass every few seconds, and at once when a new delivery is stored.

Each pass opens its own connection, so a database restart costs one failed pass, not the loop.
Several passes (or several processes) may overlap: the processor claims rows with SKIP LOCKED.

A delivery that makes a run makes it waiting. After the inbox, each pass starts the oldest waiting runs while fewer
than DDRA_MAX_ACTIVE_RUNS do work (storage/admission.py), so a slot freed by a run that reached its proposal or
ended is filled within one pass. A run whose daily cap has no room keeps waiting (storage/cap_room.py) and starts in
the pass that finds room.
"""

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import Callable

from ddra.app.engine import DBOSEngine, Engine
from ddra.app.run_cleanup import remove_run_leftovers
from ddra.core import failpoints
from ddra.core.states import TERMINAL, IllegalTransitionError, State
from ddra.core.update_bots import BotsFor, default_bots
from ddra.publish import ledger
from ddra.storage import admission, runs
from ddra.storage.cap_room import CapGate
from ddra.storage.db import Conn, connect
from ddra.storage.inbox_processor import Processed, RepoGate, drain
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
NOTICE_WINDOW_S = 7 * 24 * 3600.0  # a notice not settled is started again for this long, then left alone
MAX_NOTICES = 12  # notice workflows per run: a dead or unclear one is followed by the next, up to this many


def _left_to_admission(run_id: str) -> None:
    """The drain's start callback: a new run waits (storage/admission.py); _admit starts it in its turn."""
    del run_id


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
        held: Callable[[], bool] = lambda: False,
        allowed: RepoGate | None = None,
        max_active: int | None = None,
        bots_for: BotsFor = default_bots,
        own_app: int | None = None,
        cap_gate: CapGate | None = None,
    ) -> None:
        self._cap_gate = cap_gate  # the daily caps a waiting run must have room under; None: no cap holds a run
        self._own_app = own_app  # our App's id: webhooks about our own status check wake no run
        self._bots_for = bots_for  # a repo's update bots; the service always sets it (app/main.py)
        self._max_active = max_active  # DDRA_MAX_ACTIVE_RUNS: runs doing work at once; None: no limit
        self._held = held  # True: start no run now (the sandbox engine is down); deliveries stay in the inbox
        self._was_held = False
        self._hold_failed = False
        self._allowed = allowed  # the allowlist; the service always sets it (app/main.py)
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
        """Drain the inbox, then admit waiting runs. A new run is never started by the drain itself: it waits."""
        with connect(self._url) as conn:
            done = drain(
                conn,
                _left_to_admission,
                self._engine.wake,
                allowed=self._allowed,
                bots_for=self._bots_for,
                own_app=self._own_app,
            )
            self._admit(conn)
        return done

    def _admit(self, conn: Conn) -> int:
        """Start the oldest waiting runs that fit under the limit and their daily caps. A failed start is left to the
        resume pass: the run is marked not waiting already, and a run not waiting with no workflow is started there."""
        started = 0
        admitted = admission.admit(conn, self._max_active, self._allowed, self._cap_gate)
        failpoints.failpoint("admission.after_commit")
        for run_id in admitted:
            try:
                self._engine.start(run_id)
                started += 1
            except Exception:
                log.exception("run %s: start after admission failed; the resume pass retries", run_id)
            failpoints.failpoint("admission.after_start")
        return started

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
            self._cancel_leftovers(conn)
            rows = conn.execute("SELECT run_id FROM repair_runs WHERE NOT terminal").fetchall()
            conn.commit()
            held = self._hold()  # the sandbox engine is down: start nothing new, resume what already runs
            started = 0
            for (raw,) in rows:
                run_id = str(raw)
                try:
                    started += self._resume_one(conn, run_id, held)
                except Exception:  # one bad row (a DBOS or DB error for this run) must not stop the pass
                    log.exception("run %s: resume check failed; the next pass retries", run_id)
                    conn.rollback()
            if not held:  # a successor is a new run: it waits for the engine like any other
                started += self._settle_successors(conn)
                started += self._admit(conn)
        return started

    def _resume_one(self, conn: Conn, run_id: str, held: bool = False) -> int:
        """1 if it started (or attached to) the run's workflow, 0 if it ended a dead one or left a never-started one
        for a later pass: while `held`, while it waits for the active-run limit (_admit starts it), or while its
        repo is off the allowlist (a never-started run is a new run; it starts if the repo is listed again). Such a
        run that was admitted is put back to waiting, so it holds no place under the limit meanwhile."""
        info = self._workflows.info(run_id, idle_after_s=STALL_S)
        if info is not None and (why := self._unhealthy(info)) is not None:
            self._end_dead(conn, run_id, why, info)
            return 0
        if info is None and (held or self._waiting(conn, run_id)):
            return 0
        if info is None and not self._listed(conn, run_id):
            if admission.wait_again(conn, run_id):
                log.info("run %s: never started and its repo is off the list; waiting again", run_id)
            return 0
        self._engine.start(run_id)
        return 1

    @staticmethod
    def _waiting(conn: Conn, run_id: str) -> bool:
        """A waiting run is the admission's to start (_admit), in its turn."""
        found = admission.is_waiting(conn, run_id)
        conn.commit()
        return found

    def _listed(self, conn: Conn, run_id: str) -> bool:
        if self._allowed is None:
            return True
        run = runs.get(conn, run_id)
        conn.commit()
        if run is None or self._allowed(run.repo):
            return True
        log.info("run %s: not started, its repo %s is not on the allowlist", run_id, run.repo)
        return False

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
                ended = self._end_unhealthy(conn, run_id, status, info)
            if ended is not None:  # in the ending's transaction: a crash before the start below leaves the row
                notice_steps.record_due(conn, run_id, self._repo(conn, run_id))
            conn.commit()
        except IllegalTransitionError:  # the run ended between the read and now: nothing to repair
            conn.rollback()
            return
        if status not in DEAD_WORKFLOW:
            # Retired or stalled: cancelled after the ending commits, so a crash in between leaves a run ended with
            # its true reason, never one that reads as cancelled. Nothing runs such a workflow meanwhile (a dead
            # executor of a retired version, or one that recorded no step for 8 days); if anything ever runs it
            # again, it stops at its next step. A failed cancel is tried again by _cancel_leftovers.
            try:
                self._workflows.cancel(run_id)
            except Exception:
                log.exception("run %s: could not cancel its %s workflow", run_id, status.lower())
        if ended is not None:
            self._cleanup(run_id)
            error = info.error if info else None
            log.error("run %s: workflow %s; marked %s (%s); error: %s", run_id, status, ended[0], ended[1], error)
            self._notice(run_id, 0)

    @staticmethod
    def _repo(conn: Conn, run_id: str) -> str:
        run = runs.get(conn, run_id)
        assert run is not None  # just ended in this transaction
        return run.repo

    def _notice(self, run_id: str, attempt: int) -> None:
        try:
            self._workflows.notice(run_id, attempt)
        except Exception:
            log.exception("run %s: could not start its notice; the next pass retries", run_id)

    def _resume_notices(self, conn: Conn) -> None:
        """Every notice row of a run ended here that has not settled (INTENT or UNKNOWN, under NOTICE_WINDOW_S old):
        see _resume_notice. Each row commits on its own and one bad row does not stop the others."""
        try:
            expired = ledger.expire_comments(
                conn, notice_ids.SUFFIX, max_age_s=NOTICE_WINDOW_S, error="notice not settled within 7 days"
            )
            pending = ledger.unsettled_comments(conn, notice_ids.SUFFIX, max_age_s=NOTICE_WINDOW_S)
            conn.commit()
        except Exception:
            log.exception("reading the pending notices failed; the next pass retries")
            conn.rollback()
            return
        for run_id in expired:
            log.error("run %s: its notice did not settle within 7 days; marked NEEDS_HUMAN, no more tries", run_id)
        for run_id, attempt in pending:
            try:
                self._resume_notice(conn, run_id, attempt)
            except Exception:
                log.exception("run %s: notice check failed; the next pass retries", run_id)
                conn.rollback()

    def _resume_notice(self, conn: Conn, run_id: str, attempt: int) -> None:
        """Notice workflow number `attempt` never started (a crash after the ending, a failed start, or pruned) or is
        running: start it, or attach. It can no longer finish (dead, cancelled, left PENDING under a retired version
        with no live executor) or ended without settling its row (UNKNOWN after an outage): cancel it if needed and
        start number attempt + 1, up to MAX_NOTICES. A later number never writes twice: the comment steps' ledger
        rows and marker checks see what an earlier one wrote.

        The row is moved by compare and set (ledger.advance_unsettled): only while it is still unsettled with this
        attempt number, read after the workflow's status. A notice that settled between the row read and the status
        read (SUCCESS, row CONFIRMED) is left alone, and a second process cannot advance the same number twice."""
        wid = notice_ids.notice_id(run_id, attempt)
        info = self._workflows.info(wid, idle_after_s=STALL_S)
        if info is None or (info.status in ACTIVE and self._unhealthy(info) is None):
            self._notice(run_id, attempt)
            return
        key = notice_ids.op_key(run_id)
        if info.status in ACTIVE:
            self._workflows.cancel(wid)  # left under a retired version: if anything ever runs it, it stops
        if attempt + 1 >= MAX_NOTICES:
            gave_up = ledger.advance_unsettled(conn, key, attempt, give_up=f"gave up after {MAX_NOTICES} notices")
            conn.commit()
            if gave_up is not None:
                log.error("run %s: no notice posted after %d notice workflows; giving up", run_id, MAX_NOTICES)
            return
        advanced = ledger.advance_unsettled(conn, key, attempt)
        conn.commit()
        if advanced is None:  # settled meanwhile, or another process moved it on
            return
        log.warning("run %s: notice %s ended %s; starting the next one (%d)", run_id, wid, info.status, advanced)
        self._notice(run_id, advanced)

    def _cancel_leftovers(self, conn: Conn) -> None:
        """Cancel the workflow (and its repair round) of every run ended here, under NOTICE_WINDOW_S ago, that is
        still active, or whose child is: a retired or stalled run whose cancel after the ending failed or never ran
        (a crash), or a cancel by DBOS 3.7 that stopped between two levels (it cascaded level by level, in
        separate transactions). Left PENDING, it would hold the run back from prune for good. Only runs the drainer
        ended have a notice row, and their workflows must not run again."""
        try:
            ended = ledger.comment_runs(conn, notice_ids.SUFFIX, max_age_s=NOTICE_WINDOW_S)
            conn.commit()
        except Exception:
            log.exception("reading the ended runs failed; the next pass retries")
            conn.rollback()
            return
        for run_id in ended:
            try:
                info = self._workflows.info(run_id, idle_after_s=float("inf"))
                if info is None:
                    continue
                if info.status in ACTIVE or self._workflows.active_descendant(run_id):
                    self._workflows.cancel(run_id)
                    log.warning(
                        "run %s: cancelled its workflow (%s) or a child still active after the run ended",
                        run_id,
                        info.status,
                    )
            except Exception:
                log.exception("run %s: could not cancel its workflow; the next pass retries", run_id)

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

    def _hold(self) -> bool:
        """The `held` callback's answer; if it raises, the last answer, so the loop never dies on it."""
        try:
            held = self._held()
        except Exception:
            if not self._hold_failed:  # once per run of failures, not every pass
                log.exception("sandbox engine check failed; keeping the last answer (held=%s)", self._was_held)
            self._hold_failed = True
            return self._was_held
        self._hold_failed = False
        if held != self._was_held:
            if held:
                log.warning("sandbox engine down: no new run starts; deliveries wait in the inbox")
            else:
                log.warning("sandbox engine back: draining the inbox again")
            self._was_held = held
        return held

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
            done = []
            if self._hold():
                pass  # pending deliveries keep their place and attempts; they are drained once the engine is back
            else:
                try:
                    done = await asyncio.to_thread(self.run_once)
                except Exception:
                    log.exception("inbox drain pass failed; retrying in %.0fs", self._interval_s)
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
