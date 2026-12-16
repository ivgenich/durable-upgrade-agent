"""The patches the signals are measured on: every stored model patch that keeps its body, and each real case's human
fix (rebuilt from the built case, checked against the run record's sha256s). Labels and acceptance come from the
committed ablation records (`results/ablation/ablation-v1.records.jsonl`, Mode R: the gates of the day).

`today` is acceptance under today's gates: the recorded C0 decision, except that the new expected_value_changed
gate (fix-plan section 10) now stops the three react-element-to-jsx-string 305 patches, the only accepted patches
that change an existing test's expected value without a source change.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from ddra.bench.ablation.recheck import NotEvaluableError, _record_patch
from ddra.bench.real.case import RealCase
from ddra.bench.real.manifest import load_manifest
from ddra.bench.real.suite import load_entry
from ddra.bench.records import RunRecord
from ddra.core.paths import work_dir

MODEL_DATASETS = (
    "real-sonnet-5-5-run1",
    "real-sonnet-5-5-run2",
    "real-sonnet-5-5-run3",
    "real-sonnet-5-5-run4",
    "synthetic-sonnet-5-5-langgraph-run1",
)
PAID_MAIN = ("real-sonnet-5-5-run2", "real-sonnet-5-5-run3", "real-sonnet-5-5-run4")
HUMAN_DATASET = "real-reference-run3"
NOW_BLOCKED = {"algolia__react-element-to-jsx-string__305": "expected_value_changed"}


@dataclass(frozen=True)
class Patch:
    dataset: str
    case_id: str
    file: str  # the run record's file name
    kind: str  # "model" or "human"
    label: str  # correct / incorrect (hidden tests)
    accepted_recorded: bool  # C0 as recorded
    accepted_today: bool
    repo_dir: Path | None  # None: no body kept (hashes only)
    base: dict[str, bytes]
    patched: dict[str, bytes]
    package: str
    old_version: str
    new_version: str
    missing: str = ""  # why there is no body
    hashes: tuple[tuple[str, str], ...] = ()  # (path, sha256) of the patched files, from the run record
    visible_after_rc: int | None = None  # as recorded


def load_labels(root: Path) -> dict[tuple[str, str], dict[str, object]]:
    path = root / "results" / "ablation" / "ablation-v1.records.jsonl"
    out: dict[tuple[str, str], dict[str, object]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        out[(row["dataset"], row["file"])] = row
    return out


def _real_cases(root: Path) -> dict[str, RealCase]:
    out: dict[str, RealCase] = {}
    for entry in load_manifest(root / "benchmarks" / "real").cases:
        case = load_entry(entry, root=work_dir("real"))
        assert isinstance(case, RealCase)
        out[case.case_id] = case
    return out


def _accepted(row: dict[str, object]) -> bool:
    acc = row.get("accepted")
    return bool(isinstance(acc, dict) and acc.get("C0"))


def _make(dataset: str, file: str, rec: RunRecord, row: dict[str, object], kind: str, **body: object) -> Patch:
    accepted = _accepted(row)
    today = accepted and not (kind == "model" and rec.case_id in NOW_BLOCKED)
    return Patch(
        dataset=dataset,
        case_id=rec.case_id,
        file=file,
        kind=kind,
        label=str(row.get("label")),
        accepted_recorded=accepted,
        accepted_today=today,
        hashes=tuple(sorted((f.path, f.sha256) for f in rec.third_party.files)) if rec.third_party else (),
        visible_after_rc=rec.visible_after_rc,
        **body,  # type: ignore[arg-type]
    )


def _model_patches(root: Path, dataset: str, labels: dict[tuple[str, str], dict[str, object]]) -> list[Patch]:
    out: list[Patch] = []
    for path in sorted((root / "results" / dataset).glob("*.json")):
        rec = RunRecord.model_validate_json(path.read_bytes())
        if not rec.edited_files:
            continue
        row = labels[(dataset, path.name)]
        try:
            repo_dir, base, patched, bump = _record_patch(root, rec)
        except NotEvaluableError as exc:
            out.append(
                _make(dataset, path.name, rec, row, "model", repo_dir=None, base={}, patched={},
                      package="", old_version="", new_version="", missing=str(exc))
            )  # fmt: skip
            continue
        patched = {p: b for p, b in patched.items() if base.get(p) != b}
        out.append(
            _make(dataset, path.name, rec, row, "model", repo_dir=repo_dir, base=base, patched=patched,
                  package=bump.package, old_version=bump.from_version, new_version=bump.to_version)
        )  # fmt: skip
    return out


def _human_patches(root: Path, labels: dict[tuple[str, str], dict[str, object]]) -> list[Patch]:
    cases = _real_cases(root)
    out: list[Patch] = []
    for path in sorted((root / "results" / HUMAN_DATASET).glob("*.json")):
        rec = RunRecord.model_validate_json(path.read_bytes())
        if not rec.edited_files:
            continue
        case = cases[rec.case_id]
        patched = {p: c.encode() for p, c in case.reference.items()}
        want = {f.path: f.sha256 for f in rec.third_party.files} if rec.third_party else {}
        got = {p: hashlib.sha256(b).hexdigest() for p, b in patched.items()}
        if got != want:
            raise NotEvaluableError(f"{path.name}: human fix does not match the recorded sha256s")
        base = {p: (case.repo_dir / p).read_bytes() for p in patched if (case.repo_dir / p).is_file()}
        out.append(
            _make(HUMAN_DATASET, path.name, rec, labels[(HUMAN_DATASET, path.name)], "human",
                  repo_dir=case.repo_dir, base=base, patched=patched, package=case.package,
                  old_version=case.old_version, new_version=case.new_version)
        )  # fmt: skip
    return out


def load_all(root: Path) -> list[Patch]:
    labels = load_labels(root)
    out: list[Patch] = []
    for ds in MODEL_DATASETS:
        out += _model_patches(root, ds, labels)
    return out + _human_patches(root, labels)
