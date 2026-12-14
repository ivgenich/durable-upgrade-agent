"""Repair runs: each committed score file, re-checked against its records, plus every false accept and its annotation.

A run is a folder of records with a score file next to it: `results/<name>.expected.json` for `results/<name>/`,
and `results/expected-scores.json` for the spike records in `results/runs/`. The page shows the committed score
only after `score()` on the records reproduces it exactly, so the page and `ddra-bench score --check` agree.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from ddra.bench.records import RunRecord, load_dir
from ddra.bench.score import score
from ddra.bench.site.sources import SiteSourceError, read_object, rel_glob

ANNOTATIONS = "results/false-accepts.json"
# The spike records predate the `<name>.expected.json` naming.
_LEGACY_PAIRS = {"results/expected-scores.json": "results/runs"}
KINDS = {
    "incorrect_patch": "incorrect patch",
    "behavioural_mismatch": "behavioural mismatch (valid fix, not the human's redesign)",
}


@dataclass(frozen=True)
class Rate:
    k: int
    n: int
    low: float
    high: float


@dataclass(frozen=True)
class SuiteScore:
    suite: str
    n: int
    ungraded: int
    repair: Rate
    false_accept: Rate
    median_usd: float | None
    total_usd: float
    mean_calls: float | None


@dataclass(frozen=True)
class Run:
    name: str
    score_file: str
    agent: str
    paid: bool
    hand_copied: bool  # spike records transcribed by hand, not written by ddra-bench run
    started: datetime
    suites: list[SuiteScore]
    records: list[tuple[str, RunRecord]]  # (repo-relative file, record)


@dataclass(frozen=True)
class FalseAccept:
    run: str
    case: str
    record_file: str
    edited_files: list[str]
    kind: str | None
    model_change: str | None
    hidden_tests_check: str | None


def _pairs(root: Path) -> list[tuple[str, str]]:
    pairs = [(f, f.removesuffix(".expected.json")) for f in rel_glob(root, "results/*.expected.json")]
    pairs += [(f, d) for f, d in _LEGACY_PAIRS.items() if (root / f).is_file()]
    return sorted(pairs, key=lambda p: p[1])


def _rate(raw: object, where: str) -> Rate:
    if not isinstance(raw, dict):
        raise SiteSourceError(f"{where}: rate must be an object")
    try:
        return Rate(int(raw["numerator"]), int(raw["denominator"]), float(raw["ci95_low"]), float(raw["ci95_high"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise SiteSourceError(f"{where}: rate is missing a field ({exc})") from exc


def _opt_float(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    raise ValueError(f"expected a number or null, got {value!r}")


def _suite(name: str, raw: object, rel: str) -> SuiteScore:
    where = f"{rel} suites.{name}"
    if not isinstance(raw, dict):
        raise SiteSourceError(f"{where}: must be an object")
    try:
        return SuiteScore(
            suite=name,
            n=int(raw["n"]),
            ungraded=int(raw["ungraded"]),
            repair=_rate(raw["repair_rate"], f"{where}.repair_rate"),
            false_accept=_rate(raw["false_accept_rate"], f"{where}.false_accept_rate"),
            median_usd=_opt_float(raw["median_usd"]),
            total_usd=float(raw["total_usd"]),
            mean_calls=_opt_float(raw["mean_llm_calls"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise SiteSourceError(f"{where}: missing or bad field ({exc})") from exc


def _records(root: Path, records_dir: str) -> list[tuple[str, RunRecord]]:
    folder = root / records_dir
    if not folder.is_dir():
        raise SiteSourceError(f"{records_dir}: record folder not found")
    out = []
    for rel in rel_glob(root, f"{records_dir}/*.json"):
        try:
            out.append((rel, RunRecord.model_validate_json((root / rel).read_text(encoding="utf-8"))))
        except ValidationError as exc:
            raise SiteSourceError(f"{rel}: not a valid run record ({exc.error_count()} errors)") from exc
    if not out:
        raise SiteSourceError(f"{records_dir}: no records")
    return out


def _agent(records: list[RunRecord]) -> str:
    models = sorted({r.model for r in records})
    label = ", ".join(models)
    if all(r.provider == "mock" for r in records):
        return f"{label} (scripted, $0)"
    if any(r.source == "spike-transcription" for r in records):
        return f"{label} (spike records, copied by hand)"
    return label


def load_run(root: Path, score_file: str, records_dir: str) -> Run:
    expected = read_object(root, score_file)
    pairs = _records(root, records_dir)
    try:
        actual = json.loads(json.dumps(score(load_dir(root / records_dir))))
    except ValueError as exc:
        raise SiteSourceError(f"{records_dir}: records do not load ({exc})") from exc
    if actual != expected:
        raise SiteSourceError(f"{score_file}: does not match the score of {records_dir} (run ddra-bench score --check)")
    suites = expected.get("suites")
    if not isinstance(suites, dict) or not suites:
        raise SiteSourceError(f"{score_file}: no suites")
    records = [r for _, r in pairs]
    return Run(
        name=Path(records_dir).name,
        score_file=score_file,
        agent=_agent(records),
        paid=any(r.provider == "anthropic" for r in records),
        hand_copied=any(r.source == "spike-transcription" for r in records),
        started=min(r.started_at for r in records),
        suites=[_suite(name, raw, score_file) for name, raw in sorted(suites.items())],
        records=pairs,
    )


def load_runs(root: Path) -> list[Run]:
    runs = [load_run(root, score_file, records_dir) for score_file, records_dir in _pairs(root)]
    if not runs:
        raise SiteSourceError("results/: no *.expected.json score files")
    return runs


def _annotations(root: Path) -> dict[tuple[str, str], dict[str, object]]:
    data = read_object(root, ANNOTATIONS)
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise SiteSourceError(f"{ANNOTATIONS}: 'entries' must be a list")
    out: dict[tuple[str, str], dict[str, object]] = {}
    for i, entry in enumerate(entries):
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("run"), str)
            or not isinstance(entry.get("case"), str)
        ):
            raise SiteSourceError(f"{ANNOTATIONS}: entry {i} needs string 'run' and 'case'")
        if entry.get("kind") not in KINDS:
            raise SiteSourceError(f"{ANNOTATIONS}: entry {i} kind must be one of {sorted(KINDS)}")
        out[(entry["run"], entry["case"])] = entry
    return out


def _opt_str(entry: dict[str, object] | None, key: str) -> str | None:
    value = entry.get(key) if entry else None
    return value if isinstance(value, str) and value else None


def false_accepts(root: Path, runs: list[Run]) -> list[FalseAccept]:
    """Every accepted record whose hidden tests failed, as scored; annotations add the kind, never change the count."""
    notes = _annotations(root)
    found: list[FalseAccept] = []
    for run in runs:
        for rel, rec in run.records:
            if not (rec.gates_passed and rec.hidden_tests_pass is False):
                continue
            note = notes.pop((run.name, rec.case_id), None)
            kind = _opt_str(note, "kind")
            found.append(
                FalseAccept(
                    run=run.name,
                    case=rec.case_id,
                    record_file=rel,
                    edited_files=list(rec.edited_files),
                    kind=KINDS[kind] if kind else None,
                    model_change=_opt_str(note, "model_change"),
                    hidden_tests_check=_opt_str(note, "hidden_tests_check"),
                )
            )
    if notes:
        stale = ", ".join(f"{run}/{case}" for run, case in sorted(notes))
        raise SiteSourceError(f"{ANNOTATIONS}: annotates records that are not false accepts: {stale}")
    return found
