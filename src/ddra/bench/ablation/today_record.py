"""One stored patch, re-checked with today's static gates under both policies (used by today.py, today_clean.py)."""

from dataclasses import dataclass
from pathlib import Path

from ddra.bench.ablation import recheck
from ddra.bench.ablation.datasets import Dataset
from ddra.bench.ablation.items import Item, record_item
from ddra.bench.records import RunRecord
from ddra.verification.warnings import WARN_UNDER_APPROVE_FIRST


@dataclass(frozen=True)
class Regraded:
    recorded: Item
    today: Item  # every finding blocks (as under auto)
    approve_first: Item  # the warn-route findings do not block (the default policy)
    warned: tuple[str, ...]  # warn-route codes the patch carries under approve_first
    kept: str | None  # why the record was kept as recorded; None if it was re-checked


def regrade(root: Path, ds: Dataset, path: Path, kinds: dict[str, str]) -> Regraded:
    rec = RunRecord.model_validate_json(path.read_bytes())
    recorded = record_item(ds, path.name, rec, kinds)
    try:
        codes = recheck.record_codes(root, rec.model_copy(update={"findings_by_gate": None}))
    except recheck.NotEvaluableError as exc:
        return Regraded(recorded, recorded, recorded, (), str(exc))
    if codes is None:  # no edits: nothing to re-check
        return Regraded(recorded, recorded, recorded, (), None)
    blocking = [c for c in codes if c not in WARN_UNDER_APPROVE_FIRST]
    warned = tuple(sorted({c for c in codes if c in WARN_UNDER_APPROVE_FIRST}))
    return Regraded(
        recorded, recheck.with_codes(recorded, codes, ds), recheck.with_codes(recorded, blocking, ds), warned, None
    )
