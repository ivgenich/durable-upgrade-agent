"""`ddra-bench cases validate --suite real`: build and sandbox-validate the manifest's cases (or named DepBench tasks,
or mined picks from <work dir>/mined/candidates.jsonl).

Network: GitHub (fetch the pinned commit) and the npm registry (install, inside the sandbox). No model calls.
Writes a JSON report to <work dir>/real/validation/<timestamp>.json and prints one line per case.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

from ddra.bench.real.build import build
from ddra.bench.real.case import RealCase
from ddra.bench.real.depbench import TaskError, load_task
from ddra.bench.real.manifest import Entry, load_manifest
from ddra.bench.real.mined import record
from ddra.bench.real.mined.entry import picked_entries
from ddra.bench.real.suite import load_entry
from ddra.bench.real.validate import Step, Validation, validate
from ddra.core.paths import work_dir


def _row(v: Validation) -> str:
    def s(step: Step | None) -> str:
        return "-" if step is None else f"rc={step.exit_code}/{step.seconds}s"

    verdict = "OK  " if v.ok else "FAIL"
    return (
        f"{verdict} {v.task_id:48} pull={v.pull_s}s install={s(v.install)} visible={s(v.visible)} "
        f"head={s(v.head)} fixed={s(v.fixed)} {v.case_set}"
        + (f" proxy_refused={v.proxy_refusals}" if v.proxy_refusals else "")
        + (f"\n     {'; '.join(v.problems)}" if v.problems else "")
    )


def resolve(task_id: str, entries: dict[str, Entry], candidates: Path | None = None) -> RealCase:
    """A manifest case; else a mined pick from the candidates file (`mined__...`); else any DepBench task id."""
    if task_id in entries:
        return load_entry(entries[task_id])
    if task_id.startswith("mined__"):
        picks = picked_entries(record.load(candidates or record.default_path()))
        if task_id not in picks:
            raise ValueError(f"{task_id}: not in the manifest, and not a picked candidate")
        return load_entry(picks[task_id])
    return build(load_task(task_id))


def main(
    suite_dir: Path,
    tasks: list[str] | None,
    *,
    stop_after: int | None = None,
    maxsockets: int | None = None,
    repeats: int = 1,
) -> int:
    """Validate manifest entries (or `tasks`, any DepBench ids). Exit 1 if any manifest case fails."""
    manifest = load_manifest(suite_dir)
    entries = {e.task_id: e for e in manifest.cases}
    ids = tasks or list(entries)
    work = work_dir("real", "validation")
    work.mkdir(parents=True, exist_ok=True)
    report: list[dict[str, object]] = []
    passed = 0
    for task_id in ids:
        if stop_after is not None and passed >= stop_after:
            break
        try:
            case = resolve(task_id, entries)
        except (TaskError, ValueError, RuntimeError) as exc:
            result = Validation(task_id, "", problems=[f"build: {type(exc).__name__}: {exc}"[:800]])
        else:
            result = validate(case, work=work, maxsockets=maxsockets, repeats=repeats)
        passed += result.ok
        print(_row(result), flush=True)
        report.append(result.as_dict())
    out = work / f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
    out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(f"{passed}/{len(report)} valid; report -> {out}")
    return 0 if all(r["ok"] for r in report if r["task_id"] in entries) else 1
