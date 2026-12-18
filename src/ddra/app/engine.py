"""What the service drives when a delivery is routed: DBOS in production, a stub in tests.

Both calls are idempotent. The run id is the workflow id, so starting a run twice attaches to the first workflow.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from dbos import DBOS, SetWorkflowID
from dbos._error import DBOSNonExistentWorkflowError

from ddra.core.config import Settings
from ddra.workflows import runtime
from ddra.workflows.dbos_setup import dbos_config
from ddra.workflows.notice_workflow import run_notice as run_notice  # registered before launch: DBOS recovers it
from ddra.workflows.pr_workflow import pr_run
from ddra.workflows.waits import WAKE_TOPIC

log = logging.getLogger(__name__)


class Engine(Protocol):
    def launch(self) -> None: ...
    def start(self, run_id: str) -> None: ...
    def wake(self, run_id: str) -> None: ...
    def status(self, run_id: str) -> str | None: ...
    def shutdown(self) -> None: ...


@dataclass
class DBOSEngine:
    settings: Settings
    runtime_factory: Callable[[Settings], runtime.Runtime]

    def launch(self) -> None:
        runtime.configure(self.runtime_factory(self.settings))
        DBOS(config=dbos_config(self.settings.database_url))
        DBOS.launch()

    def start(self, run_id: str) -> None:
        with SetWorkflowID(run_id):
            DBOS.start_workflow(pr_run, run_id)

    def wake(self, run_id: str) -> None:
        try:
            DBOS.send(run_id, "wake", WAKE_TOPIC)
        except DBOSNonExistentWorkflowError:
            # The run row exists but its workflow never started (a crash after commit). A wake does not start it:
            # the drainer's resume pass does, about once a minute, and only while the sandbox engine is up and the
            # repo is on the allowlist (app/drainer.py, _resume_one).
            log.warning("wake for %s found no workflow; left to the drainer's resume pass", run_id)

    def status(self, run_id: str) -> str | None:
        """DBOS status of the run's workflow (PENDING, SUCCESS, ERROR, CANCELLED, ...), or None if it never started."""
        found = DBOS.get_workflow_status(run_id)
        return None if found is None else str(found.status)

    def shutdown(self) -> None:
        DBOS.destroy()
