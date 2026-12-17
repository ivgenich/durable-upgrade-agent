"""Item: the reaper ends runs whose workflow an older version started (never recovered) or that stalled, and asks
for dead executors' workflows to be recovered. Each run it ends gets one notice workflow on its PR (started again
after a crash, never a second one). A fake Workflows stands in for DBOS."""

from dataclasses import dataclass, field

import pytest

from ddra.app.drainer import MAX_NOTICES, NOTICE_WINDOW_S, STALL_S, Drainer
from ddra.core.states import State
from ddra.publish import ledger
from ddra.publish.ledger import Status
from ddra.storage import runs
from ddra.storage.db import Conn
from ddra.workflows.dbos_setup import APPLICATION_VERSION
from ddra.workflows.notice_ids import notice_id, op_key
from ddra.workflows.workflow_health import EngineWorkflows, WorkflowInfo
from tests.app.test_service import StubEngine, _db_url

pytestmark = pytest.mark.integration
REPO = "acme/widget"


@dataclass
class FakeWorkflows:
    infos: dict[str, WorkflowInfo] = field(default_factory=dict)
    alive: set[str] = field(default_factory=set)
    cancelled: list[str] = field(default_factory=list)
    recover_calls: int = 0
    notices: list[str] = field(default_factory=list)  # notice workflow ids started; a second start attaches (DBOS)
    notice_calls: int = 0
    cancel_failures: int = 0
    active_children: set[str] = field(default_factory=set)  # workflows with a child still PENDING (a repair round)

    def active_descendant(self, workflow_id: str) -> bool:
        return workflow_id in self.active_children

    notice_failures: int = 0  # the next n starts raise, as DBOS unreachable or a crash before the start would

    def notice(self, run_id: str, attempt: int) -> None:
        self.notice_calls += 1
        if self.notice_failures:
            self.notice_failures -= 1
            raise RuntimeError("DBOS unreachable")
        if notice_id(run_id, attempt) not in self.notices:
            self.notices.append(notice_id(run_id, attempt))

    def info(self, run_id: str, *, idle_after_s: float) -> WorkflowInfo | None:
        return self.infos.get(run_id)

    def cancel(self, run_id: str) -> None:
        if self.cancel_failures:
            self.cancel_failures -= 1
            raise RuntimeError("DBOS unreachable")
        self.cancelled.append(run_id)
        self.active_children.discard(run_id)
        if run_id in self.infos and self.infos[run_id].status in ("PENDING", "ENQUEUED"):
            self.infos[run_id] = WorkflowInfo("CANCELLED")  # as DBOS would show it after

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


# Every way the drainer ends a run from outside its workflow: (WorkflowInfo, the ending it records).
ENDINGS = {
    "error": (WorkflowInfo("ERROR"), (State.FAILED, "workflow_error")),
    "cancelled": (WorkflowInfo("CANCELLED"), (State.FAILED, "workflow_cancelled")),
    "max_recovery": (
        WorkflowInfo("MAX_RECOVERY_ATTEMPTS_EXCEEDED"),
        (State.FAILED, "workflow_max_recovery_attempts_exceeded"),
    ),
    "version_retired": (WorkflowInfo("PENDING", "ddra-2", "ddra-0", 60.0), (State.FAILED, "workflow_version_retired")),
    "stalled": (
        WorkflowInfo("PENDING", APPLICATION_VERSION, "ddra-0", STALL_S + 60),
        (State.NEEDS_HUMAN, "workflow_stalled"),
    ),
}


def _notice_row(conn: Conn, run_id: str) -> Status | None:
    entry = ledger.get(conn, op_key(run_id))
    conn.commit()
    return None if entry is None else entry.status


@pytest.mark.parametrize("kind", sorted(ENDINGS))
def test_each_ending_starts_exactly_one_notice(conn: Conn, kind: str) -> None:
    info, ending = ENDINGS[kind]
    run = _run(conn, 30, f"n-{kind}")
    wf = FakeWorkflows(infos={run.run_id: info})
    Drainer(_db_url(conn), StubEngine(), cleanup=lambda _r: None, workflows=wf).resume_active()
    assert _ending(conn, run.run_id) == ending
    assert wf.notices == [notice_id(run.run_id)]
    assert wf.notice_calls == 1
    assert _notice_row(conn, run.run_id) is Status.INTENT  # written with the ending, in its transaction
    assert ledger.for_run(conn, run.run_id) == []  # a COMMENT row: the run still reads as never having pushed


def test_a_repeated_pass_attaches_to_the_same_notice_and_a_settled_one_is_left_alone(conn: Conn) -> None:
    run = _run(conn, 31, "r1")
    wf = FakeWorkflows(infos={run.run_id: WorkflowInfo("ERROR")})
    drainer = Drainer(_db_url(conn), StubEngine(), cleanup=lambda _r: None, workflows=wf)
    drainer.resume_active()
    drainer.resume_active()  # the row is still INTENT (the notice is running): started again by its fixed id
    assert wf.notices == [notice_id(run.run_id)]
    assert wf.notice_calls == 2
    ledger.set_status(conn, op_key(run.run_id), Status.CONFIRMED)  # what the notice workflow does at its end
    conn.commit()
    drainer.resume_active()
    assert wf.notice_calls == 2
    ledger.set_status(conn, op_key(run.run_id), Status.REJECTED)  # a locked PR: settled too
    conn.commit()
    drainer.resume_active()
    assert wf.notice_calls == 2


def test_a_notice_whose_start_failed_is_started_on_the_next_pass(conn: Conn) -> None:
    """The same path as a crash between the ending's commit and the start: the INTENT row is what is left."""
    run = _run(conn, 32, "c1")
    wf = FakeWorkflows(infos={run.run_id: WorkflowInfo("CANCELLED")}, notice_failures=1)
    drainer = Drainer(_db_url(conn), StubEngine(), cleanup=lambda _r: None, workflows=wf)
    drainer.resume_active()
    assert wf.notices == []
    assert _ending(conn, run.run_id) == (State.FAILED, "workflow_cancelled")
    assert _notice_row(conn, run.run_id) is Status.INTENT
    drainer.resume_active()
    assert wf.notices == [notice_id(run.run_id)]


def test_an_old_pending_notice_is_not_started_again(conn: Conn) -> None:
    run = _run(conn, 33, "w1")
    wf = FakeWorkflows(infos={run.run_id: WorkflowInfo("ERROR")}, notice_failures=1)
    drainer = Drainer(_db_url(conn), StubEngine(), cleanup=lambda _r: None, workflows=wf)
    drainer.resume_active()
    conn.execute(
        "UPDATE action_ledger SET created_at = now() - make_interval(secs => %s) WHERE op_key = %s",
        (NOTICE_WINDOW_S + 60, op_key(run.run_id)),
    )
    conn.commit()
    drainer.resume_active()
    assert wf.notices == []
    assert _notice_row(conn, run.run_id) is Status.NEEDS_HUMAN  # said so in the log, never tried again


def test_a_healthy_or_unended_run_gets_no_notice(conn: Conn) -> None:
    busy, live_old = _run(conn, 34, "h1"), _run(conn, 35, "h2")
    wf = FakeWorkflows(
        infos={
            busy.run_id: WorkflowInfo("PENDING", APPLICATION_VERSION, "ddra-0", 60.0),
            live_old.run_id: WorkflowInfo("PENDING", "ddra-2", "ddra-1", 60.0),
        },
        alive={"ddra-1"},
    )
    Drainer(_db_url(conn), StubEngine(), workflows=wf).resume_active()
    assert wf.notice_calls == 0
    assert _notice_row(conn, busy.run_id) is None


def test_without_dbos_the_notice_is_recorded_not_posted(conn: Conn) -> None:
    """EngineWorkflows (stub engines): no DBOS to run the notice workflow, so it keeps the run id, once."""
    run = _run(conn, 36, "e1")
    engine = StubEngine(statuses={run.run_id: "ERROR"})
    wf = EngineWorkflows(engine)
    drainer = Drainer(_db_url(conn), engine, cleanup=lambda _r: None, workflows=wf)
    drainer.resume_active()
    drainer.resume_active()
    assert wf.notices == [run.run_id]
    assert _notice_row(conn, run.run_id) is Status.INTENT


def _ended_with_notice(conn: Conn, pr: int, head: str) -> tuple[str, FakeWorkflows, Drainer]:
    run = _run(conn, pr, head)
    wf = FakeWorkflows(infos={run.run_id: WorkflowInfo("ERROR")})
    drainer = Drainer(_db_url(conn), StubEngine(), cleanup=lambda _r: None, workflows=wf)
    drainer.resume_active()
    assert wf.notices == [notice_id(run.run_id, 0)]
    return run.run_id, wf, drainer


@pytest.mark.parametrize(
    "notice",
    [
        WorkflowInfo("PENDING", "ddra-2", "ddra-old-0", 60.0),  # left in an outage retry by a retired version
        WorkflowInfo("ERROR"),  # a step raised
        WorkflowInfo("CANCELLED"),
        WorkflowInfo("MAX_RECOVERY_ATTEMPTS_EXCEEDED"),
    ],
)
def test_a_notice_that_can_no_longer_finish_is_followed_by_the_next_number(conn: Conn, notice: WorkflowInfo) -> None:
    run_id, wf, drainer = _ended_with_notice(conn, 40, "o1")
    wf.infos[notice_id(run_id, 0)] = notice
    drainer.resume_active()
    assert wf.notices == [notice_id(run_id, 0), notice_id(run_id, 1)]
    assert wf.cancelled.count(notice_id(run_id, 0)) == (1 if notice.status == "PENDING" else 0)
    entry = ledger.get(conn, op_key(run_id))
    conn.commit()
    assert entry is not None
    assert entry.attempts == 1
    drainer.resume_active()  # number 1 is not known to be dead: attached, no third one
    assert wf.notices == [notice_id(run_id, 0), notice_id(run_id, 1)]


def test_a_notice_an_old_live_process_still_runs_is_left_to_it(conn: Conn) -> None:
    run_id, wf, drainer = _ended_with_notice(conn, 41, "a1")
    wf.infos[notice_id(run_id, 0)] = WorkflowInfo("PENDING", "ddra-2", "ddra-old-1", 60.0)
    wf.alive.add("ddra-old-1")
    drainer.resume_active()
    assert wf.notices == [notice_id(run_id, 0)]
    assert wf.cancelled == [run_id]


def test_an_unclear_notice_is_followed_by_the_next_number_and_a_clear_one_is_not(conn: Conn) -> None:
    run_id, wf, drainer = _ended_with_notice(conn, 42, "u1")
    wf.infos[notice_id(run_id, 0)] = WorkflowInfo("SUCCESS")
    ledger.set_status(conn, op_key(run_id), Status.UNKNOWN)  # GitHub stayed unclear past the outage schedule
    conn.commit()
    drainer.resume_active()
    assert wf.notices[-1] == notice_id(run_id, 1)


def test_the_notice_gives_up_after_its_cap(conn: Conn) -> None:
    run_id, wf, drainer = _ended_with_notice(conn, 43, "g1")
    conn.execute("UPDATE action_ledger SET attempts = %s WHERE op_key = %s", (MAX_NOTICES - 1, op_key(run_id)))
    conn.commit()
    wf.infos[notice_id(run_id, MAX_NOTICES - 1)] = WorkflowInfo("ERROR")
    drainer.resume_active()
    assert _notice_row(conn, run_id) is Status.NEEDS_HUMAN
    calls = wf.notice_calls
    drainer.resume_active()
    assert wf.notice_calls == calls  # settled: never started again


def test_a_second_advance_of_the_same_number_does_nothing(conn: Conn) -> None:
    """Two passes (or processes) that both read notice 0 as dead: only one moves the row on and starts number 1."""
    run_id, wf, drainer = _ended_with_notice(conn, 44, "d1")
    wf.infos[notice_id(run_id, 0)] = WorkflowInfo("ERROR")
    assert ledger.advance_unsettled(conn, op_key(run_id), 0) == 1
    assert ledger.advance_unsettled(conn, op_key(run_id), 0) is None
    conn.commit()
    drainer._resume_notice(conn, run_id, 0)  # a pass that read the row before the advance
    assert wf.notices == [notice_id(run_id, 0)]  # number 1 is left to the pass that advanced it
    entry = ledger.get(conn, op_key(run_id))
    conn.commit()
    assert entry is not None
    assert entry.attempts == 1


def test_a_notice_that_settled_after_the_row_was_read_is_left_alone(conn: Conn) -> None:
    """The row read INTENT, then notice 0 settled CONFIRMED and ended SUCCESS: no number 1 for a settled row."""
    run_id, wf, drainer = _ended_with_notice(conn, 45, "s1")
    ledger.set_status(conn, op_key(run_id), Status.CONFIRMED)
    conn.commit()
    wf.infos[notice_id(run_id, 0)] = WorkflowInfo("SUCCESS")
    drainer._resume_notice(conn, run_id, 0)
    assert wf.notices == [notice_id(run_id, 0)]
    assert _notice_row(conn, run_id) is Status.CONFIRMED


def test_the_cap_cancels_an_active_notice_before_giving_up(conn: Conn) -> None:
    run_id, wf, drainer = _ended_with_notice(conn, 46, "k1")
    last = MAX_NOTICES - 1
    conn.execute("UPDATE action_ledger SET attempts = %s WHERE op_key = %s", (last, op_key(run_id)))
    conn.commit()
    wf.infos[notice_id(run_id, last)] = WorkflowInfo("PENDING", "ddra-2", "ddra-old-0", 60.0)
    drainer.resume_active()
    assert notice_id(run_id, last) in wf.cancelled
    assert _notice_row(conn, run_id) is Status.NEEDS_HUMAN


@pytest.mark.parametrize("kind", ["version_retired", "stalled"])
def test_a_cancel_that_failed_after_the_ending_is_tried_again(conn: Conn, kind: str) -> None:
    """Retired and stalled runs are cancelled after the ending commits. A failed cancel (or a crash) would leave the
    workflow and its repair round PENDING, holding the run back from prune: the next pass cancels it."""
    info, ending = ENDINGS[kind]
    run = _run(conn, 47, f"x-{kind}")
    wf = FakeWorkflows(infos={run.run_id: info}, cancel_failures=1)
    drainer = Drainer(_db_url(conn), StubEngine(), cleanup=lambda _r: None, workflows=wf)
    drainer.resume_active()
    assert _ending(conn, run.run_id) == ending
    assert wf.cancelled == []
    drainer.resume_active()
    assert wf.cancelled == [run.run_id]
    drainer.resume_active()  # now CANCELLED: not again
    assert wf.cancelled == [run.run_id]


def test_a_child_left_active_by_a_cancel_cut_between_levels_is_cancelled(conn: Conn) -> None:
    """DBOS cancels level by level in separate transactions: the parent may show CANCELLED with its repair round
    still PENDING. The next pass cancels again (which reaches the children), once."""
    info, _ = ENDINGS["version_retired"]
    run = _run(conn, 48, "c-child")
    wf = FakeWorkflows(infos={run.run_id: info})
    drainer = Drainer(_db_url(conn), StubEngine(), cleanup=lambda _r: None, workflows=wf)
    drainer.resume_active()
    assert wf.cancelled == [run.run_id]
    assert wf.infos[run.run_id].status == "CANCELLED"
    wf.active_children.add(run.run_id)  # the cascade stopped before the child
    drainer.resume_active()
    assert wf.cancelled == [run.run_id, run.run_id]
    drainer.resume_active()
    assert wf.cancelled == [run.run_id, run.run_id]


def test_an_unclear_end_after_expiry_does_not_reopen_the_row(conn: Conn) -> None:
    """A notice that ends UNKNOWN after the drainer gave up leaves NEEDS_HUMAN (no second expiry log); a real end
    on GitHub (CONFIRMED) is still written."""
    run_id, _wf, _drainer = _ended_with_notice(conn, 49, "e2")
    ledger.set_status(conn, op_key(run_id), Status.NEEDS_HUMAN, error="notice not settled within 7 days")
    ledger.settle_comment(conn, op_key(run_id), Status.UNKNOWN, error="none: UNKNOWN")
    conn.commit()
    assert _notice_row(conn, run_id) is Status.NEEDS_HUMAN
    ledger.settle_comment(conn, op_key(run_id), Status.CONFIRMED, error="handover: CONFIRMED")
    conn.commit()
    assert _notice_row(conn, run_id) is Status.CONFIRMED
