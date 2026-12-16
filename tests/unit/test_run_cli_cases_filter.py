"""RB-08: `ddra-bench run --cases` builds only the named cases, and a missing DepBench names the fetch command."""

from pathlib import Path
from typing import Any

import pytest

from ddra.bench import run_cli
from ddra.bench.real import suite
from ddra.bench.real.depbench import TaskError, load_task
from ddra.bench.real.manifest import load_manifest

SUITE = Path(__file__).resolve().parents[2] / "benchmarks" / "real"


def test_only_the_named_real_cases_are_built(monkeypatch: pytest.MonkeyPatch) -> None:
    mined = next(e.task_id for e in load_manifest(SUITE).cases if e.source == "mined")
    built: list[str] = []

    def load_entry(entry: Any, **_: Any) -> Any:
        built.append(entry.task_id)
        return type("C", (), {"case_id": entry.task_id})()

    monkeypatch.setattr(suite, "load_entry", load_entry)
    cases = run_cli.SUITES["real"](SUITE, {mined})
    assert built == [mined]  # no DepBench entry is built, so a mined-only run needs no DepBench
    assert [c.case_id for c in cases] == [mined]


def test_no_filter_still_builds_every_case(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[str] = []
    monkeypatch.setattr(suite, "load_entry", lambda entry, **_: built.append(entry.task_id))
    run_cli.SUITES["real"](SUITE, None)
    assert len(built) == len(load_manifest(SUITE).cases)


def test_a_missing_depbench_names_the_fetch_command(tmp_path: Path) -> None:
    with pytest.raises(TaskError, match="ddra-bench cases fetch"):
        load_task("some-task", tmp_path / "nowhere")
