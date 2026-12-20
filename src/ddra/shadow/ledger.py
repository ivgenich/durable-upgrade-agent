"""The shadow ledger: results/shadow/ledger.jsonl, append-only, one JSON record per line.

kind "case"   a PR as it was when discovery found it, written before any repair (pre-registration)
kind "repair" at most one per case, after its "case" line, never after its "grade" line
kind "grade"  written by the grader (ddra.shadow.grade); read here only as a dict

Pre-registration is checked in two places. Here, `check_order` runs on every read and append (a repair names a case
registered on an earlier line, and no case is repaired twice or after it was graded); the nightly jobs read the
ledger before they upload it. On publish, the check that holds is the byte-prefix `cmp` in
.github/workflows/shadow-publish.yml: the new ledger must start with the published one, byte for byte, so no
published line can change (that job runs shell tools only, not this code; `check_append_only` is the same rule in
Python). The workflow publishes "case" lines in their own commit before the repair job starts.
"""

import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

LEDGER = Path("results/shadow/ledger.jsonl")
PATCHES = Path("results/shadow/patches")
_SHA = r"^[0-9a-f]{40}$"
CASE_ID = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[0-9]+@[0-9a-f]{12}$")
NOT_INSTALLED = "NOT_REPAIRABLE: install failed"  # a repair end state: the sandbox install failed, no model call
HOST_BLOCKED = "NOT_REPAIRABLE: lockfile host blocked"  # a repair end state: found at build, before install, no call
_OLD_NOT_INSTALLED = re.compile(r"^ERROR: RuntimeError: \S+: install failed:")  # the same, in rows written before


class LedgerError(ValueError):
    """The ledger breaks a rule: bad line, a changed or removed line, or records in an order that is not allowed."""


def case_id(repo: str, pr: int, head_sha: str) -> str:
    """owner/repo#pr@<first 12 of the head sha>. Discovery registers a PR once: a later pass skips any owner/repo#pr
    already in the ledger, so a rebased PR (new head) is not registered again."""
    return f"{repo}#{pr}@{head_sha[:12]}"


class CaseRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["case"] = "case"
    case_id: str = Field(pattern=CASE_ID.pattern)
    ecosystem: Literal["npm", "yarn", "python"]
    repo: str
    pr: int
    base_sha: str = Field(pattern=_SHA)  # the commit the bot's bump applies to (parent of its first commit)
    head_sha: str = Field(pattern=_SHA)  # the bot's last commit: the frozen head
    package: str
    from_version: str
    to_version: str
    failing_checks: list[str]  # names of the failed check runs on head ([] when only a commit status failed)
    licence: str | None  # SPDX id as GitHub reports it
    pr_url: str
    discovered_at: str  # UTC ISO 8601


class RepairRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["repair"] = "repair"
    case_id: str = Field(pattern=CASE_ID.pattern)
    ran_at: str  # UTC ISO 8601
    model: str
    patch_path: str | None  # relative, under results/shadow/patches/; None: no patch, or not kept (end_state says)
    patch_sha256: str | None  # of the patch file's bytes
    gates: dict[str, str]  # gate name -> "passed" | "failed: <codes>" | "not_run"
    end_state: str  # PATCH_PROPOSED | NEEDS_HUMAN | BUDGET_EXCEEDED | REFUSED | NOT_REPAIRABLE: install failed: <why>
    #                 | NOT_REPAIRABLE: lockfile host blocked: <hosts>
    #                 | ERROR: <why>  (older rows: ERROR: RuntimeError: <case>: install failed: ..., see install_failed)
    cost_usd: float  # booked against the night cap: model calls priced, or the case cap when a call's usage is unknown
    # Added later; optional so older rows still load. bench.provenance: git describe (or a content hash), and the hash
    # of `git diff HEAD` when the code had uncommitted changes (only with --allow-dirty).
    code_version: str | None = None
    dirty_diff: str | None = None


Record = CaseRecord | RepairRecord | dict[str, Any]  # a "grade" record stays a dict here: the grader owns its shape


def install_failed(end_state: str) -> bool:
    """The repair stopped at the sandbox install: the current end state, or the ERROR form older rows carry."""
    return end_state.startswith(NOT_INSTALLED) or _OLD_NOT_INSTALLED.match(end_state) is not None


def host_blocked(end_state: str) -> bool:
    """The repair stopped at build: the lockfile needs a host the sandbox proxy blocks (no install, no model call)."""
    return end_state.startswith(HOST_BLOCKED)


def never_ran(end_state: str) -> bool:
    """The model never saw the case: the install failed, or the lockfile needs a blocked host."""
    return install_failed(end_state) or host_blocked(end_state)


def parse_line(line: str, number: int = 0) -> Record:
    try:
        raw = json.loads(line)
    except json.JSONDecodeError as exc:
        raise LedgerError(f"line {number}: not JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise LedgerError(f"line {number}: not an object")
    kind = raw.get("kind")
    if kind == "case":
        return CaseRecord.model_validate(raw)
    if kind == "repair":
        return RepairRecord.model_validate(raw)
    if kind == "grade":
        return raw
    raise LedgerError(f"line {number}: unknown kind {kind!r}")


def kind_of(record: Record) -> str:
    return record.kind if isinstance(record, CaseRecord | RepairRecord) else str(record.get("kind"))


def id_of(record: Record) -> str:
    return record.case_id if isinstance(record, CaseRecord | RepairRecord) else str(record.get("case_id"))


def check_order(records: Iterable[Record]) -> None:
    """Raise LedgerError unless: every case_id is registered once; a repair or grade comes after its case; a case
    is repaired at most once and never after its grade; a case is graded at most once."""
    registered: set[str] = set()
    repaired: set[str] = set()
    graded: set[str] = set()
    for n, rec in enumerate(records, start=1):
        kind, cid = kind_of(rec), id_of(rec)
        if kind == "case":
            if cid in registered:
                raise LedgerError(f"line {n}: {cid} registered twice")
            registered.add(cid)
            continue
        if cid not in registered:
            raise LedgerError(f"line {n}: {kind} for {cid}, which no earlier line registered")
        if kind == "repair":
            if cid in repaired:
                raise LedgerError(f"line {n}: {cid} repaired twice")
            if cid in graded:
                raise LedgerError(f"line {n}: {cid} repaired after it was graded")
            repaired.add(cid)
        elif kind == "grade":
            if cid in graded:
                raise LedgerError(f"line {n}: {cid} graded twice")
            graded.add(cid)


def read(path: Path = LEDGER) -> list[Record]:
    """Every record, checked line by line and for order. A missing file is an empty ledger."""
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    if text and not text.endswith("\n"):
        raise LedgerError(f"{path}: last line is not complete")
    records = [parse_line(line, n) for n, line in enumerate(lines_of(text), start=1)]
    check_order(records)
    return records


def dumps(record: CaseRecord | RepairRecord | dict[str, Any]) -> str:
    data = record.model_dump() if isinstance(record, BaseModel) else record
    # ASCII only: JSON escapes every other character, so no line-break character other than "\n" can reach the
    # file (U+2028, U+2029 and U+0085 in a PR title or check name once could), and the line is the same bytes on any
    # platform.
    return json.dumps(data, sort_keys=True, ensure_ascii=True) + "\n"


def lines_of(text: str) -> list[str]:
    """The ledger's lines, split on "\n" only. str.splitlines() also splits on U+2028, U+2029, U+0085 and others,
    which an older line written with raw non-ASCII text could hold inside a JSON string."""
    if not text:
        return []
    body = text[:-1] if text.endswith("\n") else text
    return body.split("\n")


def append(path: Path, new: Iterable[CaseRecord | RepairRecord | dict[str, Any]]) -> int:
    """Append `new` after checking the whole ledger (old + new) for order. Returns how many lines were added."""
    old = read(path)
    lines = [dumps(r) for r in new]
    check_order([*old, *(parse_line(line) for line in lines)])
    if lines:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.writelines(lines)
    return len(lines)


def check_append_only(published: str, candidate: str) -> None:
    """`candidate` must be `published` with lines added at the end, and both must be well formed."""
    if not candidate.startswith(published):
        raise LedgerError("the ledger changed or lost lines that were already published")
    if candidate and not candidate.endswith("\n"):
        raise LedgerError("last line is not complete")
    check_order([parse_line(line, n) for n, line in enumerate(lines_of(candidate), start=1)])


def cases(records: Iterable[Record]) -> list[CaseRecord]:
    return [r for r in records if isinstance(r, CaseRecord)]


def repairs(records: Iterable[Record]) -> dict[str, RepairRecord]:
    return {r.case_id: r for r in records if isinstance(r, RepairRecord)}


def graded_ids(records: Iterable[Record]) -> set[str]:
    return {id_of(r) for r in records if kind_of(r) == "grade"}


def read_dicts(path: Path = LEDGER) -> list[dict[str, Any]]:
    """`read`, with every record as a plain dict (the grader and the report work on dicts)."""
    return [r.model_dump() if isinstance(r, BaseModel) else r for r in read(path)]


def by_kind(records: Iterable[dict[str, Any]], kind: str) -> dict[str, dict[str, Any]]:
    """case_id -> the first record of `kind` for it."""
    out: dict[str, dict[str, Any]] = {}
    for rec in records:
        if rec.get("kind") == kind:
            out.setdefault(str(rec.get("case_id")), rec)
    return out


def append_grade(path: Path, grade: dict[str, Any]) -> None:
    """Append one "grade" line. Refuses a case that is not registered, not repaired, or already graded."""
    if grade.get("kind") != "grade":
        raise LedgerError("only grade records are appended here")
    records = read_dicts(path)
    cid = str(grade.get("case_id"))
    if cid not in by_kind(records, "case"):
        raise LedgerError(f"{cid}: no case record")
    if cid not in by_kind(records, "repair"):
        raise LedgerError(f"{cid}: no repair record")
    if cid in by_kind(records, "grade"):
        raise LedgerError(f"{cid}: already graded")
    append(path, [grade])
