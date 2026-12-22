"""Validate mined Python cases: the ones in benchmarks/real/python/manifest.json, or picks from the miner's
candidates file (`ddra-bench cases validate --suite real/python --cases minedpy__...`, or `--cases picks` for all).

Writes one JSON report per run to <work dir>/real-python/validation/. No model calls.
"""

import json
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from ddra.bench.python import mined_entry, real_validate
from ddra.bench.python.mined_entry import MinedEntry
from ddra.bench.real.build import OutOfScopeError
from ddra.bench.real.git_fetch import GitError
from ddra.bench.real.mined import record
from ddra.bench.real.mined.python.build import build
from ddra.bench.real.validate import Validation
from ddra.core.paths import work_dir
from ddra.sandbox import python_images

PICKS = "picks"
MAX_VALIDATED = 40  # docs/PLAN-python-cases.md


def is_mined(task_id: str) -> bool:
    return task_id == PICKS or task_id.startswith("minedpy__")


def picks() -> list[MinedEntry]:
    found = record.load(work_dir("mined-python", "candidates.jsonl"))
    return [mined_entry.entry_from(c) for c in found if c.status == "picked"][:MAX_VALIDATED]


def drift(entry: MinedEntry, result: Validation, hidden: bool) -> list[str]:
    """What the manifest records that this run does not confirm."""
    out = []
    if entry.set is not None and result.visible is not None and entry.set != result.case_set:
        out.append(f"set: manifest {entry.set}, this run {result.case_set}")
    if entry.hidden_tests is not None and entry.hidden_tests != hidden:
        out.append(f"hidden_tests: manifest {entry.hidden_tests}, built case {hidden}")
    return out


def check(entry: MinedEntry, work: Path, repeats: int, platform: str = "") -> dict[str, object]:
    """Build and validate one entry, on `platform` if given, else the entry's own ("": the Docker host's)."""
    platform = platform or entry.platform
    try:
        case = build(entry, work_dir("real-python"))
    except (OutOfScopeError, GitError, OSError) as exc:
        failed = Validation(entry.task_id, "", problems=[f"build: {type(exc).__name__}: {exc}"[:800]])
        return failed.as_dict() | {"hidden_tests": None, "platform": platform}
    with python_images.emulated(platform):
        result = real_validate.validate(case, work=work, repeats=repeats)
    hidden = bool(case.hidden_files)
    result.problems += drift(entry, result, hidden)
    return result.as_dict() | {"hidden_tests": hidden, "platform": platform}


def main(known: Iterable[MinedEntry], ids: list[str], *, repeats: int = 1, platform: str = "") -> int:
    """Validate the named entries (manifest entries win over picks). Exit 1 if any fails."""
    entries = {e.task_id: e for e in known}
    if any(i not in entries for i in ids):
        entries = {e.task_id: e for e in picks()} | entries
    wanted = list(entries) if PICKS in ids else ids
    if missing := [i for i in wanted if i not in entries]:
        raise SystemExit(f"neither in the manifest nor a pick: {missing}")
    work = work_dir("real-python", "validation")
    work.mkdir(parents=True, exist_ok=True)
    path = work / f"mined-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
    rows: list[dict[str, object]] = []
    for task_id in wanted:
        row = check(entries[task_id], work, repeats, platform)
        rows.append(row)
        path.write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")
        verdict = f"{row['set']} hidden={row['hidden_tests']}" if row["ok"] else f"\n     {row['problems']}"
        print(f"{'OK  ' if row['ok'] else 'FAIL'} {task_id} {verdict}", flush=True)
    good = sum(bool(r["ok"]) for r in rows)
    print(f"{good}/{len(rows)} valid; report -> {path}")
    return 0 if good == len(rows) else 1
