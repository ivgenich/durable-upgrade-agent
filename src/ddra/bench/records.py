"""The per-run record every benchmark run writes, and loading a directory of them."""

import base64
import hashlib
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
    gates: list[str] | None = None  # names of the gates active in this run (bench.run.GATES)
    source: Literal["spike-transcription"] | None = None  # set on records copied by hand from spike output
    # The patch itself (path -> base64 bytes), so later gates can be re-checked on real model output offline.
    patch_b64: dict[str, str] | None = None
    refused_edits: list[str] | None = None  # protected paths the model tried to edit (a gate since Release 2)
    # In place of patch_b64 when the patch is third-party code that should not be republished (path -> sha256 hex).
    patch_sha256: dict[str, str] | None = None
    patch_origin: dict[str, str] | None = None  # with patch_sha256: repo, commit and licence of the patched files


def with_patch_digests(record: RunRecord, origin: dict[str, str] | None = None) -> RunRecord:
    """The record with each patched file's content replaced by its sha256 (path kept, bytes dropped)."""
    if record.patch_b64 is None:
        return record
    digests = {p: hashlib.sha256(base64.b64decode(b)).hexdigest() for p, b in record.patch_b64.items()}
    return record.model_copy(update={"patch_b64": None, "patch_sha256": digests, "patch_origin": origin})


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
