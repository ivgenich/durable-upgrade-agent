"""What the drainer's reaper asks about a run's DBOS workflow, the two repairs it may make, and the notice it
starts on the PR after ending a run (notice_workflow.py).

DBOSWorkflows is the real one; EngineWorkflows only knows the engine's status (stub engines in tests), so a reaper
using it never retires, stalls or recovers anything, and its notice only records the run id (no DBOS to run it).
"""

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Protocol

from dbos import DBOS, SetWorkflowID

from ddra.workflows import dbos_setup
from ddra.workflows.notice_ids import notice_id
from ddra.workflows.notice_workflow import run_notice

log = logging.getLogger(__name__)

ACTIVE = frozenset({"PENDING", "ENQUEUED"})


@dataclass(frozen=True)
class WorkflowInfo:
    status: str
    app_version: str | None = None
    executor_id: str | None = None
    idle_s: float | None = None  # since the last recorded step (or status change); None = unknown
    error: str | None = None  # "<Type>: <message>" of the error a dead workflow raised, for the log


class Workflows(Protocol):
    def info(self, run_id: str, *, idle_after_s: float) -> WorkflowInfo | None: ...
    def cancel(self, run_id: str) -> None: ...
    def active_descendant(self, workflow_id: str) -> bool: ...
    def executor_alive(self, executor_id: str | None) -> bool: ...
    def recover_dead_executors(self) -> list[str]: ...
    def watch_slot(self) -> threading.Event | None: ...
    def notice(self, run_id: str, attempt: int) -> None: ...


class _Status(Protocol):
    def status(self, run_id: str) -> str | None: ...


@dataclass
class EngineWorkflows:
    engine: _Status
    notices: list[str] = field(default_factory=list)  # runs whose notice was asked for; nothing is posted

    def info(self, run_id: str, *, idle_after_s: float) -> WorkflowInfo | None:
        status = self.engine.status(run_id)
        return None if status is None else WorkflowInfo(status)

    def cancel(self, run_id: str) -> None:
        return None

    def active_descendant(self, workflow_id: str) -> bool:
        return False

    def executor_alive(self, executor_id: str | None) -> bool:
        return True

    def recover_dead_executors(self) -> list[str]:
        return []

    def watch_slot(self) -> threading.Event | None:
        return None

    def notice(self, run_id: str, attempt: int) -> None:
        """No DBOS here to run the notice workflow: the run id is recorded (once) and its ledger row stays INTENT."""
        if run_id not in self.notices:
            self.notices.append(run_id)
            log.info("run %s: notice not posted (no DBOS engine)", run_id)


@dataclass
class DBOSWorkflows:
    database_url: str
    name: str = "ddra"  # whose executor slots this process uses
    live_grace_s: float = field(default=dbos_setup.LIVE_GRACE_S, kw_only=True)
    # ddra-live executor -> when its slot was first seen free
    _live_free_since: dict[str, float] = field(default_factory=dict, init=False)

    def info(self, run_id: str, *, idle_after_s: float) -> WorkflowInfo | None:
        """idle_s is only worked out (a step listing) when the status itself is older than idle_after_s."""
        found = DBOS.get_workflow_status(run_id)
        if found is None:
            return None
        now_ms = time.time() * 1000
        last_ms = found.updated_at or found.created_at
        idle_s = None if last_ms is None else (now_ms - last_ms) / 1000
        if found.status in ACTIVE and idle_s is not None and idle_s > idle_after_s:
            steps = DBOS.list_workflow_steps(run_id, load_output=False)
            stamps = [s["completed_at_epoch_ms"] or s["started_at_epoch_ms"] or 0 for s in steps]
            if stamps and max(stamps) > (last_ms or 0):
                idle_s = (now_ms - max(stamps)) / 1000
        error = None if found.error is None else f"{type(found.error).__name__}: {found.error}"[:1000]
        return WorkflowInfo(str(found.status), found.app_version, found.executor_id, idle_s, error)

    def cancel(self, run_id: str) -> None:
        """Also cancels every descendant. Called again on a cancelled parent, it still reaches the children: DBOS
        3.7 cascaded level by level in separate transactions, so a lost connection could stop it between two levels.
        DBOS 3.9 cancels the whole tree in one transaction."""
        DBOS.cancel_workflow(run_id, cancel_children=True)

    def active_descendant(self, workflow_id: str) -> bool:
        """Whether any child workflow, at any depth, is still PENDING or ENQUEUED (a repair round)."""
        seen, level = {workflow_id}, [workflow_id]
        while level:
            listed = DBOS.list_workflows(parent_workflow_id=level, load_input=False, load_output=False)
            children = [w for w in listed if w.workflow_id not in seen]
            if any(str(w.status) in ACTIVE for w in children):
                return True
            seen.update(w.workflow_id for w in children)
            level = [w.workflow_id for w in children]
        return False

    def executor_alive(self, executor_id: str | None) -> bool:
        names = {self.name, dbos_setup.LIVE_SLOTS}
        return any(dbos_setup.executor_alive(self.database_url, name, executor_id) for name in names)

    def recover_dead_executors(self) -> list[str]:
        """PENDING workflows of this version whose executor's slot is free belong to a dead process that nobody
        restarted in that slot: recover them here (DBOS re-enqueues each once, so a race with a restart is safe)."""
        pending = DBOS.list_workflows(
            status="PENDING", app_version=dbos_setup.APPLICATION_VERSION, load_input=False, load_output=False
        )
        owners = {w.executor_id for w in pending if w.executor_id}
        dead = dbos_setup.dead_executors(self.database_url, self.name, owners)
        if self.name != dbos_setup.LIVE_SLOTS:
            dead += self._dead_live(owners)
        if dead:
            DBOS.recover_workflows(dead)
        return dead

    def _dead_live(self, owners: set[str]) -> list[str]:
        """The ddra-live executors whose slot has been free for live_grace_s: a live one has exited by then."""
        now = time.monotonic()
        free = dbos_setup.dead_executors(self.database_url, dbos_setup.LIVE_SLOTS, owners)
        self._live_free_since = {e: self._live_free_since.get(e, now) for e in free}
        return [e for e in free if now - self._live_free_since[e] >= self.live_grace_s]

    def watch_slot(self) -> threading.Event | None:
        return dbos_setup.start_slot_watch(self.database_url, self.name)

    def notice(self, run_id: str, attempt: int) -> None:
        """Start the run's notice workflow number `attempt` under this version. A later start of it attaches."""
        with SetWorkflowID(notice_id(run_id, attempt)):
            DBOS.start_workflow(run_notice, run_id)
