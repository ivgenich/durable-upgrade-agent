"""Item: the reaper ends runs whose workflow an older version started (never recovered) or that stalled, and asks
for dead executors' workflows to be recovered. A fake Workflows stands in for DBOS."""

from dataclasses import dataclass, field

import pytest

from ddra.app.drainer import STALL_S, Drainer
from ddra.core.states import State
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows.dbos_setup import APPLICATION_VERSION
from ddra.workflows.workflow_health import WorkflowInfo
from tests.app.test_service import StubEngine, _db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"


@dataclass
class FakeWorkflows:
    infos: dict[str, WorkflowInfo] = field(default_factory=dict)
    alive: set[str] = field(default_factory=set)
    cancelled: list[str] = field(default_factory=list)
    recover_calls: int = 0

    def info(self, run_id: str, *, idle_after_s: float) -> WorkflowInfo | None:
        return self.infos.get(run_id)

    def cancel(self, run_id: str) -> None:
        self.cancelled.append(run_id)

    def executor_alive(self, executor_id: str | None) -> bool:
        return executor_id in self.alive

    def recover_dead_executors(self) -> list[str]:
        self.recover_calls += 1
        return []

    def watch_slot(self) -> None:
        return None


def _run(conn: Conn, pr: int, head: str) -> runs.Run:
    run = runs.create(conn, repo=REPO, pr_number=pr, head_sha=head, base_sha="b")
    assert run is not None
    conn.commit()
    return run


def _ending(conn: Conn, run_id: str) -> tuple[State, str | None]:
    run = runs.get(conn, run_id)
    conn.commit()
    assert run is not None
    return run.state, run.reason_code


def test_a_run_pending_under_a_retired_version_is_ended_and_its_pr_freed(conn: Conn) -> None:
    old = _run(conn, 11, "o1")
    wf = FakeWorkflows(infos={old.run_id: WorkflowInfo("PENDING", "ddra-2", "ddra-0", 60.0)})
    engine, cleaned = StubEngine(), list[str]()
    Drainer(_db_url(conn), engine, cleanup=cleaned.append, workflows=wf).resume_active()
    assert _ending(conn, old.run_id) == (State.FAILED, "workflow_version_retired")
    assert wf.cancelled == [old.run_id]
    assert cleaned == [old.run_id]
    assert engine.started == []
    assert runs.create(conn, repo=REPO, pr_number=11, head_sha="o2", base_sha="b") is not None


def test_a_workflow_past_its_recovery_limit_ends_the_run_and_cancels_its_round(conn: Conn) -> None:
    dead = _run(conn, 12, "d1")
    wf = FakeWorkflows(infos={dead.run_id: WorkflowInfo("MAX_RECOVERY_ATTEMPTS_EXCEEDED", APPLICATION_VERSION)})
    engine, cleaned = StubEngine(), list[str]()
    Drainer(_db_url(conn), engine, cleanup=cleaned.append, workflows=wf).resume_active()
    assert _ending(conn, dead.run_id) == (State.FAILED, "workflow_max_recovery_attempts_exceeded")
    assert wf.cancelled == [dead.run_id]
    assert cleaned == [dead.run_id]
    assert engine.started == []


def test_an_old_version_workflow_a_live_process_still_runs_is_left_alone(conn: Conn) -> None:
    old = _run(conn, 12, "l1")
    wf = FakeWorkflows(infos={old.run_id: WorkflowInfo("PENDING", "ddra-2", "ddra-1", 60.0)}, alive={"ddra-1"})
    Drainer(_db_url(conn), StubEngine(), workflows=wf).resume_active()
    assert _ending(conn, old.run_id) == (State.RECEIVED, None)
    assert wf.cancelled == []


def test_a_stalled_pending_workflow_ends_needs_human(conn: Conn) -> None:
    stalled, busy = _run(conn, 13, "s1"), _run(conn, 14, "b1")
    wf = FakeWorkflows(
        infos={
            stalled.run_id: WorkflowInfo("PENDING", APPLICATION_VERSION, "ddra-0", STALL_S + 3600),
            busy.run_id: WorkflowInfo("PENDING", APPLICATION_VERSION, "ddra-0", STALL_S - 3600),
        }
    )
    engine, cleaned = StubEngine(), list[str]()
    Drainer(_db_url(conn), engine, cleanup=cleaned.append, workflows=wf).resume_active()
    assert _ending(conn, stalled.run_id) == (State.NEEDS_HUMAN, "workflow_stalled")
    assert _ending(conn, busy.run_id) == (State.RECEIVED, None)
    assert wf.cancelled == [stalled.run_id]
    assert cleaned == [stalled.run_id]
    assert engine.started == [busy.run_id]


def test_every_pass_asks_for_dead_executors_to_be_recovered(conn: Conn) -> None:
    wf = FakeWorkflows()
    drainer = Drainer(_db_url(conn), StubEngine(), workflows=wf)
    drainer.resume_active()
    drainer.resume_active()
    assert wf.recover_calls == 2
