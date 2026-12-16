"""The grader's view of results/shadow/ledger.jsonl: read every record as a dict, append "grade" lines only.

The ledger's own module (ddra.shadow.ledger, typed records and order checks) is built on the shadow-mode branch; this
file reads the same field names so the grader does not depend on it, and keeps the two rules the grader must hold
itself: the file is only ever appended to, and a case is graded at most once.
"""

import json
from pathlib import Path
from typing import Any

LEDGER = Path("results/shadow/ledger.jsonl")
KINDS = frozenset({"case", "repair", "grade"})
Record = dict[str, Any]


class LedgerError(ValueError):
    """A line is not a record, or a grade would break a ledger rule."""


def read(path: Path = LEDGER) -> list[Record]:
    """Every record, in file order. A missing file is an empty ledger."""
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    if text and not text.endswith("\n"):
        raise LedgerError(f"{path}: last line is not complete")
    out: list[Record] = []
    for n, line in enumerate(text.splitlines(), start=1):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as exc:
            raise LedgerError(f"{path} line {n}: not JSON: {exc}") from exc
        if not isinstance(rec, dict) or rec.get("kind") not in KINDS or not isinstance(rec.get("case_id"), str):
            raise LedgerError(f"{path} line {n}: not a case, repair or grade record")
        out.append(rec)
    return out


def by_kind(records: list[Record], kind: str) -> dict[str, Record]:
    """case_id -> the first record of `kind` for it."""
    out: dict[str, Record] = {}
    for rec in records:
        if rec["kind"] == kind:
            out.setdefault(rec["case_id"], rec)
    return out


def append_grade(path: Path, grade: Record) -> None:
    """Append one grade line. Refuses a case that is not registered, not repaired or already graded."""
    if grade.get("kind") != "grade":
        raise LedgerError("only grade records are appended here")
    records = read(path)
    cid = grade["case_id"]
    if cid not in by_kind(records, "case"):
        raise LedgerError(f"{cid}: no case record")
    if cid not in by_kind(records, "repair"):
        raise LedgerError(f"{cid}: no repair record")
    if cid in by_kind(records, "grade"):
        raise LedgerError(f"{cid}: already graded")
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(grade, sort_keys=True, ensure_ascii=False) + "\n")
