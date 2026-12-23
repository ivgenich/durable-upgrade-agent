"""The drain loop keeps reaping while inbox drains fail (F8)."""

import asyncio
from types import SimpleNamespace
from typing import Any, cast

import pytest

from ddra.app import drainer as drainer_module
from ddra.app.drainer import Drainer
from ddra.app.engine import Engine
from ddra.storage import runs as runs_module
from ddra.workflows.workflow_health import Workflows


class _Admission:
    """storage/admission.py with no database: `waiting` run ids, admitted oldest at the front, up to `limit`."""

    def __init__(self) -> None:
        self.waiting: list[str] = []

    def is_waiting(self, _conn: object, run_id: str) -> bool:
        return run_id in self.waiting

    def admit(self, _conn: object, limit: int | None, _allowed: object = None, _gate: object = None) -> list[str]:
        chosen = self.waiting[: len(self.waiting) if limit is None else limit]
        self.waiting = self.waiting[len(chosen) :]
        return chosen


@pytest.fixture(autouse=True)
def fake_admission(monkeypatch: pytest.MonkeyPatch) -> _Admission:
    found = _Admission()
    monkeypatch.setattr(drainer_module, "admission", found)
    return found


def test_failing_drains_still_count_as_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(drainer_module, "RESUME_EVERY_PASSES", 2)
    d = Drainer("postgresql://unused", cast(Engine, object()), interval_s=0.001, workflows=cast(Workflows, object()))
    resumed: list[int] = []

    def broken() -> list[Any]:
        raise RuntimeError("database down")

    def resume() -> int:
        resumed.append(1)
        return 0

    monkeypatch.setattr(d, "run_once", broken)
    monkeypatch.setattr(d, "resume_active", resume)
    monkeypatch.setattr(d, "sweep_inbox", lambda: None)

    async def run() -> None:
        task = asyncio.create_task(d._run())
        for _ in range(200):
            await asyncio.sleep(0.005)
            if resumed:
                break
        task.cancel()

    asyncio.run(run())
    assert resumed


def test_a_held_loop_starts_no_run_but_keeps_reaping(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(drainer_module, "RESUME_EVERY_PASSES", 2)
    held = [True]
    d = Drainer(
        "postgresql://unused",
        cast(Engine, object()),
        interval_s=0.001,
        workflows=cast(Workflows, object()),
        held=lambda: held[0],
    )
    drained: list[int] = []
    resumed: list[int] = []

    def drain() -> list[Any]:
        drained.append(1)
        return []

    def resume() -> int:
        resumed.append(1)
        return 0

    monkeypatch.setattr(d, "run_once", drain)
    monkeypatch.setattr(d, "resume_active", resume)
    monkeypatch.setattr(d, "sweep_inbox", lambda: None)

    async def run() -> None:
        task = asyncio.create_task(d._run())
        for _ in range(200):
            await asyncio.sleep(0.005)
            if resumed:
                break
        assert drained == []  # deliveries wait in the inbox
        held[0] = False
        for _ in range(200):
            await asyncio.sleep(0.005)
            if drained:
                break
        task.cancel()

    asyncio.run(run())
    assert resumed
    assert drained


def test_a_held_check_that_raises_does_not_stop_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> bool:
        raise RuntimeError("can't start new thread")

    d = Drainer(
        "postgresql://unused",
        cast(Engine, object()),
        interval_s=0.001,
        workflows=cast(Workflows, object()),
        held=broken,
    )
    drained: list[int] = []

    def drain() -> list[Any]:
        drained.append(1)
        return []

    monkeypatch.setattr(d, "run_once", drain)

    async def run() -> None:
        task = asyncio.create_task(d._run())
        for _ in range(200):
            await asyncio.sleep(0.005)
            if len(drained) >= 2:
                break
        assert not task.done()  # the loop is still alive
        task.cancel()

    asyncio.run(run())
    assert len(drained) >= 2  # the last answer (not held) was kept


class _Conn:
    def execute(self, _sql: str) -> _Conn:
        return self

    def fetchall(self) -> list[tuple[str]]:
        return [("never-started",), ("running",)]

    def commit(self) -> None: ...

    def rollback(self) -> None: ...

    def __enter__(self) -> _Conn:
        return self

    def __exit__(self, *_exc: object) -> None: ...


class _Workflows:
    def recover_dead_executors(self) -> list[str]:
        return []

    def info(self, run_id: str, idle_after_s: float) -> object:
        return None if run_id == "never-started" else object()


class _Engine:
    def __init__(self) -> None:
        self.started: list[str] = []

    def start(self, run_id: str) -> None:
        self.started.append(run_id)

    def wake(self, run_id: str) -> None: ...


@pytest.mark.parametrize("held", [True, False])
def test_while_held_no_new_run_or_successor_starts(monkeypatch: pytest.MonkeyPatch, held: bool) -> None:
    engine = _Engine()
    d = Drainer(
        "postgresql://unused",
        cast(Engine, engine),
        workflows=cast(Workflows, _Workflows()),
        held=lambda: held,
    )
    monkeypatch.setattr(drainer_module, "connect", lambda _url: _Conn())
    monkeypatch.setattr(d, "_unhealthy", lambda _info: None)
    settled: list[int] = []

    def settle(_conn: object) -> int:
        settled.append(1)
        return 0

    monkeypatch.setattr(d, "_settle_successors", settle)
    d.resume_active()
    if held:
        assert engine.started == ["running"]  # an already started run is attached to; the other waits
        assert settled == []
    else:
        assert engine.started == ["never-started", "running"]
        assert settled == [1]


def test_the_allowlist_reaches_every_drain_and_a_hold_comes_before_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """Step 5's allowlist is checked inside the inbox drain, and step 4's hold skips the drain: while the sandbox
    engine is down no delivery is read, so none is refused or started; once it is back, each drain gets the gate."""
    held = [True]

    def gate(repo: str) -> bool:
        return repo == "acme/widget"

    d = Drainer(
        "postgresql://unused",
        cast(Engine, _Engine()),
        interval_s=0.001,
        workflows=cast(Workflows, object()),
        held=lambda: held[0],
        allowed=gate,
    )
    gates: list[object] = []

    def drain(_conn: object, _start: object, _wake: object, *, allowed: object = None, **_kw: object) -> list[Any]:
        gates.append(allowed)
        return []

    monkeypatch.setattr(drainer_module, "connect", lambda _url: _Conn())
    monkeypatch.setattr(drainer_module, "drain", drain)
    monkeypatch.setattr(d, "resume_active", lambda: 0)
    monkeypatch.setattr(d, "sweep_inbox", lambda: None)

    async def run() -> None:
        task = asyncio.create_task(d._run())
        await asyncio.sleep(0.05)
        assert gates == []  # held: the inbox is not read at all
        held[0] = False
        for _ in range(200):
            await asyncio.sleep(0.005)
            if gates:
                break
        task.cancel()

    asyncio.run(run())
    assert gates
    assert all(g is gate for g in gates)


def test_a_never_started_run_of_a_repo_off_the_list_is_not_started(monkeypatch: pytest.MonkeyPatch) -> None:
    """A run row committed before its repo left the list: no workflow starts for it. A running one is still
    attached to, so it can read a reject or end."""
    engine = _Engine()
    d = Drainer(
        "postgresql://unused",
        cast(Engine, engine),
        workflows=cast(Workflows, _Workflows()),
        allowed=lambda repo: repo == "acme/widget",
    )
    monkeypatch.setattr(drainer_module, "connect", lambda _url: _Conn())
    monkeypatch.setattr(d, "_unhealthy", lambda _info: None)
    monkeypatch.setattr(d, "_settle_successors", lambda _conn: 0)
    monkeypatch.setattr(runs_module, "get", lambda _conn, run_id: SimpleNamespace(run_id=run_id, repo="old/repo"))
    d.resume_active()
    assert engine.started == ["running"]
    monkeypatch.setattr(runs_module, "get", lambda _conn, run_id: SimpleNamespace(run_id=run_id, repo="acme/widget"))
    d.resume_active()
    assert engine.started == ["running", "never-started", "running"]


def test_a_waiting_run_is_left_to_the_admission_and_started_in_its_turn(
    monkeypatch: pytest.MonkeyPatch, fake_admission: _Admission
) -> None:
    """The resume pass does not start a never-started run that waits for the active-run limit; the admission at
    the end of the pass starts it when it is admitted."""
    engine = _Engine()
    d = Drainer("postgresql://unused", cast(Engine, engine), workflows=cast(Workflows, _Workflows()), max_active=0)
    monkeypatch.setattr(drainer_module, "connect", lambda _url: _Conn())
    monkeypatch.setattr(d, "_unhealthy", lambda _info: None)
    monkeypatch.setattr(d, "_settle_successors", lambda _conn: 0)
    fake_admission.waiting = ["never-started"]
    d.resume_active()
    assert engine.started == ["running"]
    d._max_active = 1
    d.resume_active()
    assert engine.started == ["running", "running", "never-started"]


def test_the_drain_starts_no_run_itself_only_the_admission_does(
    monkeypatch: pytest.MonkeyPatch, fake_admission: _Admission
) -> None:
    engine = _Engine()
    d = Drainer("postgresql://unused", cast(Engine, engine), workflows=cast(Workflows, object()), max_active=2)

    def drain(_conn: object, start: Any, _wake: object, *, allowed: object = None, **_kw: object) -> list[Any]:
        for run_id in ("r1", "r2", "r3"):
            start(run_id)
            fake_admission.waiting.append(run_id)
        return []

    monkeypatch.setattr(drainer_module, "connect", lambda _url: _Conn())
    monkeypatch.setattr(drainer_module, "drain", drain)
    d.run_once()
    assert engine.started == ["r1", "r2"]
    assert fake_admission.waiting == ["r3"]
