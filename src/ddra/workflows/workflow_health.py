"""What the drainer's reaper asks about a run's DBOS workflow, and the two repairs it may make.

DBOSWorkflows is the real one; EngineWorkflows only knows the engine's status (stub engines in tests), so a reaper
using it never retires, stalls or recovers anything.
"""

import threading
import time
from dataclasses import dataclass
from typing import Protocol

from dbos import DBOS

from ddra.workflows import dbos_setup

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
    def executor_alive(self, executor_id: str | None) -> bool: ...
    def recover_dead_executors(self) -> list[str]: ...
    def watch_slot(self) -> threading.Event | None: ...


class _Status(Protocol):
    def status(self, run_id: str) -> str | None: ...


@dataclass
class EngineWorkflows:
    engine: _Status

    def info(self, run_id: str, *, idle_after_s: float) -> WorkflowInfo | None:
        status = self.engine.status(run_id)
        return None if status is None else WorkflowInfo(status)

    def cancel(self, run_id: str) -> None:
        return None

    def executor_alive(self, executor_id: str | None) -> bool:
        return True

    def recover_dead_executors(self) -> list[str]:
        return []

    def watch_slot(self) -> threading.Event | None:
        return None


@dataclass
class DBOSWorkflows:
    database_url: str
    name: str = "ddra"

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
        DBOS.cancel_workflow(run_id, cancel_children=True)

    def executor_alive(self, executor_id: str | None) -> bool:
        return dbos_setup.executor_alive(self.database_url, self.name, executor_id)

    def recover_dead_executors(self) -> list[str]:
        """PENDING workflows of this version whose executor's slot is free belong to a dead process that nobody
        restarted in that slot: recover them here (DBOS re-enqueues each once, so a race with a restart is safe)."""
        pending = DBOS.list_workflows(
            status="PENDING", app_version=dbos_setup.APPLICATION_VERSION, load_input=False, load_output=False
        )
        owners = {w.executor_id for w in pending if w.executor_id}
        dead = dbos_setup.dead_executors(self.database_url, self.name, owners)
        if dead:
            DBOS.recover_workflows(dead)
        return dead

    def watch_slot(self) -> threading.Event | None:
        return dbos_setup.start_slot_watch(self.database_url, self.name)
