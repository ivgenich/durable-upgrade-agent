"""The clean reruns (runs A, B and C at tag v0.3.0) re-checked with today's static gates, for today-gates.json.

This is not the headline. The headline (bench.site.clean) counts the gates as they ran at v0.3.0 and does not read
this part. In-sample: `expected_value_changed` was widened after reading run C's algolia 305 patch, so the change
shown here says what the wider rule does on the case it was written for, and nothing about new cases.

Counts are on the real cases with hidden tests only (bench.graded): elsewhere a wrong patch cannot be seen.
"""

from collections.abc import Callable
from pathlib import Path

from ddra.bench.ablation.configs import BY_ID, C0
from ddra.bench.ablation.datasets import Dataset
from ddra.bench.ablation.items import Item, case_kinds
from ddra.bench.ablation.regrade import accepted, fired_gates
from ddra.bench.ablation.today_record import Regraded, only_tests, regrade
from ddra.bench.graded import hidden_tests

RUNS = ("real-sonnet-5-5-v030-runA", "real-sonnet-5-5-v030-runB", "real-sonnet-5-5-v030-runC")
IN_SAMPLE = (
    "In-sample: expected_value_changed was widened after reading run C's algolia 305 patch, one of these records. "
    "The headline figure is the gates as they ran at v0.3.0 and does not use this part."
)


def rows(root: Path) -> list[Regraded]:
    kinds = case_kinds(root)
    out = []
    for name in RUNS:
        ds = Dataset(name, "A", f"results/{name}", "records", "npm")
        out += [regrade(root, ds, path, kinds) for path in sorted((root / ds.folder).glob("*.json"))]
    return out


def part(root: Path, regraded: list[Regraded]) -> dict[str, object]:
    enabled = BY_ID[C0].enabled
    hidden = hidden_tests(root / "benchmarks" / "real")
    graded = [r for r in regraded if hidden[r.recorded.case_id] and r.recorded.patch]

    def side(pick: Callable[[Regraded], Item]) -> dict[str, int]:
        items = [pick(r) for r in graded]
        passed = [i for i in items if accepted(i, enabled) is True]
        return {
            "accepted": len(passed),
            "accepted_wrong": sum(i.label == "incorrect" for i in passed),
            "correct_rejected": sum(i.label == "correct" and accepted(i, enabled) is not True for i in items),
        }

    return {
        "what": "runs A, B and C at tag v0.3.0, on the cases with hidden tests",
        "in_sample": IN_SAMPLE,
        "records": len(regraded),
        "kept_as_recorded": {f"{r.today.dataset}/{r.today.file}": r.kept for r in regraded if r.kept},
        "at_run_time": side(lambda r: r.recorded),
        "today": side(lambda r: r.today),
        "today_approve_first": side(lambda r: r.approve_first),
        "edit_only_tests": only_tests(regraded),
        "changed": [
            {
                "dataset": r.today.dataset,
                "file": r.today.file,
                "case_id": r.today.case_id,
                "label": r.today.label,
                "at_run_time": accepted(r.recorded, enabled),
                "today": accepted(r.today, enabled),
                "today_fired": fired_gates(r.today),
                "warned_under_approve_first": list(r.warned),
            }
            for r in regraded
            if accepted(r.recorded, enabled) != accepted(r.today, enabled)
        ],
    }
