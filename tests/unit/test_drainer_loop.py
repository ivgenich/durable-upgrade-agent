"""The drain loop keeps reaping while inbox drains fail (F8)."""

import asyncio
from typing import Any, cast

import pytest

from ddra.app import drainer as drainer_module
from ddra.app.drainer import Drainer
from ddra.app.engine import Engine
from ddra.workflows.workflow_health import Workflows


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
