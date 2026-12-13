from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from ddra.bench.records import DuplicateRunIdError, Outcome, RunRecord, load_dir


def make_record(**overrides: Any) -> RunRecord:
    fields: dict[str, Any] = {
        "schema_version": "1",
        "run_id": "r1",
        "case_id": "case",
        "suite": "real",
        "provider": "mock",
        "model": "m",
        "effort": "medium",
        "pricing_version": "p",
        "started_at": datetime(2026, 12, 13, tzinfo=UTC),
        "outcome": Outcome.PATCH_PROPOSED,
        "reason_codes": [],
        "gates_passed": True,
        "hidden_tests_pass": True,
        "visible_before_rc": 1,
        "visible_after_rc": 0,
        "llm_calls": 2,
        "tool_calls": 3,
        "input_tokens": 10,
        "output_tokens": 20,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "usd": 0.01,
        "edited_files": ["index.js"],
    }
    fields.update(overrides)
    return RunRecord.model_validate(fields)


def write(path: Path, record: RunRecord) -> None:
    path.write_text(record.model_dump_json(), encoding="utf-8")


def test_round_trip_through_json() -> None:
    record = make_record()
    assert RunRecord.model_validate_json(record.model_dump_json()) == record


def test_record_is_frozen() -> None:
    record = make_record()
    with pytest.raises(ValidationError):
        record.usd = 1.0


@pytest.mark.parametrize(
    "override",
    [{"schema_version": "2"}, {"suite": "other"}, {"provider": "openai"}, {"outcome": "MERGED"}, {"extra": 1}],
)
def test_rejects_bad_values(override: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        make_record(**override)


def test_load_dir_sorts_by_file_name(tmp_path: Path) -> None:
    write(tmp_path / "b.json", make_record(run_id="second"))
    write(tmp_path / "a.json", make_record(run_id="first"))
    (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")
    assert [r.run_id for r in load_dir(tmp_path)] == ["first", "second"]


def test_load_dir_rejects_duplicate_run_id(tmp_path: Path) -> None:
    write(tmp_path / "a.json", make_record(run_id="same", case_id="x"))
    write(tmp_path / "b.json", make_record(run_id="same", case_id="y"))
    with pytest.raises(DuplicateRunIdError, match="same"):
        load_dir(tmp_path)


def test_seeded_results_load() -> None:
    runs = Path(__file__).resolve().parents[2] / "results" / "runs"
    records = load_dir(runs)
    assert len(records) >= 2
    assert all(r.suite in {"synthetic", "real", "injection"} for r in records)
