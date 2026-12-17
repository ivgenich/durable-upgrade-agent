"""The reaper logs why it ended a dead workflow's run: the run id, the DBOS status and the workflow's error."""

import logging
import threading
from dataclasses import dataclass

import pytest

from ddra.app.drainer import Drainer
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows.workflow_health import WorkflowInfo
from tests.app.test_service import StubEngine, _db_url

pytestmark = pytest.mark.integration


@dataclass
class ErroredWorkflows:
    error: str

    def info(self, run_id: str, *, idle_after_s: float) -> WorkflowInfo | None:
        return WorkflowInfo("ERROR", error=self.error)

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
        return None


def test_dead_workflow_ending_is_logged_with_its_error(conn: Conn, caplog: pytest.LogCaptureFixture) -> None:
    run = runs.create(conn, repo="acme/widget", pr_number=9, head_sha="h9", base_sha="b")
    assert run is not None
    conn.commit()
    workflows = ErroredWorkflows("KeyError: 'head'")
    drainer = Drainer(_db_url(conn), StubEngine(), cleanup=lambda _r: None, workflows=workflows)
    with caplog.at_level(logging.ERROR, logger="ddra.app.drainer"):
        drainer.resume_active()
    message = "\n".join(r.getMessage() for r in caplog.records if r.name == "ddra.app.drainer")
    assert run.run_id in message
    assert "workflow ERROR" in message
    assert "KeyError: 'head'" in message
