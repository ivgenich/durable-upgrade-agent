"""The same stored patches, re-checked with today's static gates ($0: no model, no Docker, no network).

The headline numbers come from the gates as they ran at the time of each paid run (`ablation-v1.json`). The gates
changed after a review that looked at these very cases (the importer rule was narrowed and a gate for a changed
expected value was added). This module re-runs today's static gates on the same stored patches, so the README can
show both. It is in-sample: the rules were changed after seeing these cases, so the "today" numbers are not an
independent measurement.

Two parts:

  model patches   the paid Sonnet 5.5 runs 2-4 (90 records). Every record that keeps its patch body is re-checked
                  with `security.gates.evaluate`, ignoring its recorded `findings_by_gate`. The visible and hidden
                  test results stay as recorded (the tests are not re-run). A record with no patch body is kept as
                  recorded, and the file says which.
  human fixes     each real case's own fix (the DepBench or mined solution patch, all 30 cases) through the same
                  static gates. The numbers at the ablation commit come from per-case codes committed in
                  HUMAN_BEFORE (made with the same call on that commit's code).

Two policies. `today` counts every finding as a block, as the service does under `auto`. `today_approve_first`
follows the default policy's route (verification.warnings): `expected_value_changed` and `untouched_importer` go to
the approver as a warning at the top of the proposal instead of stopping the run; every other finding still blocks.
A patch that "reaches the approver" there is not accepted: a person still reads it and approves its hash.

It needs the real cases built locally (`ddra-bench cases fetch`, then a real run or `ddra-bench cases`), so CI
cannot rebuild it. `ddra-bench ablate --mode today --check FILE` rebuilds it where the cases are built.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from ddra.bench.ablation import gate_map, recheck
from ddra.bench.ablation.cases import Attempt, case_level
from ddra.bench.ablation.configs import BY_ID, C0
from ddra.bench.ablation.datasets import BY_NAME, GROUPS
from ddra.bench.ablation.items import Item, case_kinds, record_item
from ddra.bench.ablation.metrics import evaluate, rate
from ddra.bench.ablation.regrade import accepted, fired_gates
from ddra.bench.real.manifest import load_manifest
from ddra.bench.real.suite import load_entry
from ddra.bench.records import RunRecord
from ddra.core.paths import work_dir
from ddra.security import gates as security_gates
from ddra.security.risk_rules import Bump
from ddra.verification.warnings import WARN_UNDER_APPROVE_FIRST

SCHEMA = "1"
DEFAULT = Path("results/ablation/today-gates.json")
MODEL_GROUP = "real-sonnet-5-5-runs2-4"
HUMAN_BEFORE = "results/ablation/inputs/human-fixes-static-75498e7.json"
IN_SAMPLE = (
    "In-sample: the gates were changed after a review that looked at these same cases, so these numbers are a "
    "re-check of the tuning data, not an independent measurement."
)
_METRICS = ("correct_rejected", "incorrect_accepted", "fa_among_accepted")


class CasesNotBuiltError(Exception):
    """The real cases are not built locally; the message names what is missing."""


POLICIES = (
    "today: every finding blocks, as under `auto`. today_approve_first: the default policy; "
    + ", ".join(sorted(WARN_UNDER_APPROVE_FIRST))
    + " are shown to the approver as a warning instead of stopping the run, every other finding blocks, and an "
    "'accepted' patch there means it reaches the approver, who still has to approve its hash."
)


@dataclass(frozen=True)
class Regraded:
    recorded: Item
    today: Item  # every finding blocks (as under auto)
    approve_first: Item  # the warn-route findings do not block (the default policy)
    warned: tuple[str, ...]  # warn-route codes the patch carries under approve_first
    kept: str | None  # why the record was kept as recorded; None if it was re-checked


def regrade(root: Path, ds_name: str, path: Path, kinds: dict[str, str]) -> Regraded:
    ds = BY_NAME[ds_name]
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


def _warned(rows: list[Regraded]) -> dict[str, int]:
    """Patches that reach the approver under approve_first with a warning, by label."""
    enabled = BY_ID[C0].enabled
    out = {"correct": 0, "incorrect": 0}
    for r in rows:
        if r.warned and accepted(r.approve_first, enabled) is True and r.today.label in out:
            out[r.today.label] += 1
    return out


def _metrics(items: list[Item]) -> dict[str, object]:
    enabled = BY_ID[C0].enabled
    m = evaluate(items, enabled)
    out: dict[str, object] = {k: m[k] for k in _METRICS}
    cl = case_level(Attempt(i.case_id, accepted(i, enabled) is True, i.label == "incorrect") for i in items if i.patch)
    out["accepted"] = sum(1 for i in items if accepted(i, enabled) is True)
    out["fa_among_accepted_case_bootstrap"] = [round(cl.ratio_interval[0], 4), round(cl.ratio_interval[1], 4)]
    out["cases_with_a_false_accept"] = cl.cases_wrong_any
    out["correct_rejected_why"] = _why_rejected([i for i in items if i.label == "correct"], enabled)
    return out


def _why_rejected(correct: list[Item], enabled: frozenset[str]) -> dict[str, int]:
    """Why each correct patch is rejected: a static gate fired, else the tests, else the agent did not finish."""
    out = {"static_gate": 0, "tests": 0, "agent_did_not_finish": 0}
    for i in correct:
        if accepted(i, enabled) is True:
            continue
        fired = set(fired_gates(i)) & enabled
        if fired & gate_map.STATIC_GATES:
            out["static_gate"] += 1
        elif fired & gate_map.TEST_GATES:
            out["tests"] += 1
        else:
            out["agent_did_not_finish"] += 1
    return out


def model_part(root: Path) -> dict[str, object]:
    kinds = case_kinds(root)
    group = next(g for g in GROUPS if g.name == MODEL_GROUP)
    rows = [
        regrade(root, name, path, kinds)
        for name in group.members
        for path in sorted((root / BY_NAME[name].folder).glob("*.json"))
    ]
    built = [r for r in rows if r.kept and "not built locally" in r.kept]
    if built:
        raise CasesNotBuiltError(f"{len(built)} records need cases that are not built locally (ddra-bench cases fetch)")
    enabled = BY_ID[C0].enabled
    changed = [
        {
            "dataset": r.today.dataset,
            "file": r.today.file,
            "case_id": r.today.case_id,
            "label": r.today.label,
            "at_run_time": accepted(r.recorded, enabled),
            "today": accepted(r.today, enabled),
            "today_approve_first": accepted(r.approve_first, enabled),
            "today_fired": fired_gates(r.today),
            "warned_under_approve_first": list(r.warned),
        }
        for r in rows
        if len({accepted(r.recorded, enabled), accepted(r.today, enabled), accepted(r.approve_first, enabled)}) > 1
    ]
    return {
        "group": MODEL_GROUP,
        "records": len(rows),
        "kept_as_recorded": {f"{r.today.dataset}/{r.today.file}": r.kept for r in rows if r.kept},
        "at_run_time": _metrics([r.recorded for r in rows]),
        "today": _metrics([r.today for r in rows]),
        "today_approve_first": {
            **_metrics([r.approve_first for r in rows]),
            "reach_approver_with_a_warning": _warned(rows),
        },
        "changed": changed,
    }


def human_codes(root: Path) -> dict[str, list[str]]:
    """task id -> the static gate codes on that case's own fix (empty: it passes the static gates)."""
    out: dict[str, list[str]] = {}
    for entry in load_manifest(root / "benchmarks" / "real").cases:
        try:
            case = load_entry(entry, root=work_dir("real"))
        except Exception as exc:  # a case not built locally
            raise CasesNotBuiltError(f"{entry.task_id}: case not built locally ({type(exc).__name__})") from exc
        patch = {p: v if isinstance(v, bytes) else v.encode() for p, v in case.reference.items()}
        base = {p: (case.repo_dir / p).read_bytes() for p in patch if (case.repo_dir / p).is_file()}
        found = security_gates.evaluate(
            repo_dir=case.repo_dir,
            base_tree=base,
            patch=patch,
            bumps=[Bump(case.package, case.old_version, case.new_version)],
            refused_edits=[],
        )
        out[entry.task_id] = sorted({str(f.code) for f in found})
    return out


def _stopped(codes: dict[str, list[str]]) -> dict[str, float | int | None]:
    return rate(sum(1 for c in codes.values() if c), len(codes))


def human_part(root: Path) -> dict[str, object]:
    before = json.loads((root / HUMAN_BEFORE).read_text(encoding="utf-8"))
    now = human_codes(root)
    blocking = {k: [c for c in v if c not in WARN_UNDER_APPROVE_FIRST] for k, v in now.items()}
    warned = {k: [c for c in v if c in WARN_UNDER_APPROVE_FIRST] for k, v in now.items()}
    if set(before["cases"]) != set(now):
        raise ValueError(f"{HUMAN_BEFORE}: cases differ from benchmarks/real/manifest.json")
    return {
        "cases": len(now),
        "what": "each real case's own fix through the static gates (tests not run)",
        "before": {"code": before["code"], "file": HUMAN_BEFORE, "stopped": _stopped(before["cases"])},
        "today": {"stopped": _stopped(now), "codes": {k: v for k, v in sorted(now.items()) if v}},
        "today_approve_first": {
            "stopped": _stopped(blocking),
            "blocking_codes": {k: v for k, v in sorted(blocking.items()) if v},
            "warned": {k: v for k, v in sorted(warned.items()) if v},
        },
    }


def build(root: Path) -> str:
    data = {
        "schema_version": SCHEMA,
        "what": "today's static gates on the stored patches of the paid runs and on the human fixes ($0)",
        "in_sample": IN_SAMPLE,
        "policies": POLICIES,
        "tests": "visible and hidden test results are the recorded ones; only the static gates are re-run",
        "model_patches": model_part(root),
        "human_fixes": human_part(root),
    }
    return json.dumps(data, indent=1, sort_keys=True) + "\n"
