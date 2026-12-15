"""Hard exits (lost executor slot, a database gone inside a step) are counted by the crash guard."""

import json
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from ddra.app import crash_guard, serve
from ddra.core import hard_exit
from ddra.workflows import dbos_setup


def _at(t: float) -> Callable[[], float]:
    return lambda: t


def test_hard_exits_are_stamped_and_stop_launchd_after_the_limit(tmp_path: Path) -> None:
    record = tmp_path / "crash.json"
    codes = [crash_guard.after_hard_exit(record, now=_at(5000.0 + i)) for i in range(crash_guard.MAX_FAST)]
    assert codes == [crash_guard.HARD_EXIT] * (crash_guard.MAX_FAST - 1) + [crash_guard.GAVE_UP]
    assert crash_guard.HARD_EXIT == hard_exit.HARD_EXIT_CODE


def test_a_hard_exit_long_after_the_last_is_not_counted_with_it(tmp_path: Path) -> None:
    record = tmp_path / "crash.json"
    record.write_text(json.dumps([float(i) for i in range(crash_guard.MAX_FAST - 1)]))
    later = crash_guard.WINDOW_S + 100.0
    assert crash_guard.after_hard_exit(record, now=lambda: later) == crash_guard.HARD_EXIT


def test_die_exits_with_the_hooks_code(monkeypatch: pytest.MonkeyPatch) -> None:
    exits: list[int] = []
    monkeypatch.setattr(os, "_exit", exits.append)
    try:
        hard_exit.configure(lambda: 0)
        dbos_setup._die("slot lost")
        hard_exit.configure(lambda: 1 // 0)  # a broken hook still exits
        hard_exit.die("x")
        hard_exit.configure(None)
        hard_exit.die("y")
    finally:
        hard_exit.configure(None)
    assert exits == [0, hard_exit.HARD_EXIT_CODE, hard_exit.HARD_EXIT_CODE]


def test_ddra_serve_with_a_crash_record_sets_the_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    record = tmp_path / "crash.json"
    codes: list[int] = []

    def run(*_a: object, **_k: object) -> None:  # while the service runs, the step exits five times
        codes.extend(hard_exit.code() for _ in range(crash_guard.MAX_FAST))

    try:
        serve.main(["--crash-record", str(record)], run=run)
    finally:
        hard_exit.configure(None)
    assert codes[-1] == crash_guard.GAVE_UP
    assert codes[0] == crash_guard.HARD_EXIT
