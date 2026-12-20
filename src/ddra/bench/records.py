"""The per-run record every benchmark run writes, and loading a directory of them."""

from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict


class Outcome(StrEnum):
    PATCH_PROPOSED = "PATCH_PROPOSED"
    NEEDS_HUMAN = "NEEDS_HUMAN"
    FAILED = "FAILED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    REFUSED = "REFUSED"


class FileFingerprint(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    path: str
    sha256: str
    size: int


class ThirdParty(BaseModel):
    """Where a real case's patched files come from; the files themselves are named by hash only (bench.fingerprint)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    repo: str
    commit: str
    license: str
    files: list[FileFingerprint]
    fix_patch_sha256: str | None = None  # the human fix: sha256 of DepBench's solution/code.patch


class RunRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["1"]
    run_id: str
    case_id: str
    suite: Literal["synthetic", "real", "injection"]
    provider: Literal["anthropic", "mock"]
    model: str
    effort: str
    pricing_version: str
    started_at: datetime
    outcome: Outcome
    reason_codes: list[str]
    gates_passed: bool
    hidden_tests_pass: bool | None
    visible_before_rc: int
    visible_after_rc: int | None
    llm_calls: int
    tool_calls: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    usd: float
    edited_files: list[str]
    # Added after the first records; optional so older files still load.
    code_version: str | None = None  # bench.provenance.code_version(): git describe or a source content hash
    dirty_diff: str | None = None  # bench.provenance.dirty_diff(): hash of `git diff HEAD` when code_version is -dirty
    gates: list[str] | None = None  # names of the gates active in this run (bench.run.GATES)
    source: Literal["spike-transcription"] | None = None  # set on records copied by hand from spike output
    # The patch itself (path -> base64 bytes), so later gates can be re-checked on real model output offline.
    # Our own cases only: a real-suite record has `third_party` (hashes) and, for a model's patch, `patch_diff`.
    patch_b64: dict[str, str] | None = None
    third_party: ThirdParty | None = None
    patch_diff: str | None = None
    refused_edits: list[str] | None = None  # protected paths the model tried to edit (a gate since Release 2)
    # Per gate (bench.ablation.gate_map.GATES): its reason codes, [] = it ran and found nothing, None = it did not run.
    # Lets `ddra-bench ablate` re-grade a run with gates switched off without mapping `reason_codes` back to gates.
    findings_by_gate: dict[str, list[str] | None] | None = None


class DuplicateRunIdError(ValueError):
    """Two record files in one directory claim the same run_id."""


def load_dir(path: Path) -> list[RunRecord]:
    """Load every *.json record in `path`, sorted by file name; a repeated run_id is an error."""
    records: list[RunRecord] = []
    seen: dict[str, Path] = {}
    for file in sorted(path.glob("*.json")):
        record = RunRecord.model_validate_json(file.read_text(encoding="utf-8"))
        if record.run_id in seen:
            raise DuplicateRunIdError(f"run_id {record.run_id!r} in both {seen[record.run_id].name} and {file.name}")
        seen[record.run_id] = file
        records.append(record)
    return records
