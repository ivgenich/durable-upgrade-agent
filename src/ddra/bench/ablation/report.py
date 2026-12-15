"""Build the ablation results: a header JSON plus two JSON Lines parts (one line per result, one per record).

Split so no single committed JSON grows past the size rules of tests/unit/test_results_no_third_party.py.
Everything is a pure function of the input files: no time stamps, no code version, so `--check` is byte-exact.
"""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ddra.bench.ablation import gate_map, recheck
from ddra.bench.ablation.configs import BY_ID, C0, CONFIGS, Config
from ddra.bench.ablation.datasets import BY_NAME, DATASETS, GROUPS, KIND_NAMES, Dataset
from ddra.bench.ablation.items import Item, Loaded, case_kinds, load
from ddra.bench.ablation.metrics import METRICS, accepted_count, discordant, evaluate, gate_firing
from ddra.bench.ablation.regrade import accepted, fired_gates, mismatches

SCHEMA = "1"
type Mode = Literal["recorded", "current"]
UNFAIR_VISIBLE = (
    "not fairly evaluable: test oracle artefact. The human fix's own test changes are hidden tests and the old "
    "visible tests can contradict the fix, so on human fixes a decision that drops the visible tests, or rests on "
    "them alone, measures the oracle, not the gate"
)
# Configurations whose accept decision on human fixes rests on the visible tests alone, or ignores them entirely.
UNFAIR_ON_HUMAN_FIXES = frozenset({"L-vis", "T", "S", "N"})
NOT_IN_BENCHMARK = (
    "preflight (lockfile, scripts and .npmrc checks), the base-red check, the write allowlist outside the injection "
    "harness, the proposal and approval: not part of ddra-bench, so not ablated",
    "time: records keep no durations, so check time cannot be ablated",
)
METRIC_TEXT = {
    "fa_among_accepted": "accepted and incorrect / accepted (conclusive)",
    "fa_among_all": "accepted and incorrect / all records",
    "fp_legit": "correct patches on which a non-test gate (integrity, risk, limits, importers, attempts, write "
    "policy) in the configuration fired / correct patches",
    "correct_rejected": "correct patches not accepted, any cause / correct patches (conclusive)",
    "incorrect_accepted": "incorrect patches accepted / incorrect patches (conclusive)",
    "inconclusive": "records with an inconclusive label or an unknown acceptance / all records",
    "repair_success": "accepted and correct / records whose visible tests failed on the bump",
}


@dataclass(frozen=True)
class Outputs:
    header: str
    results: str
    records: str
    mismatches: list[str]


def _dumps(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def not_evaluable(ds: Dataset, cfg: Config, items: Sequence[Item]) -> str | None:
    """Why a configuration cannot be evaluated on a dataset; None if it can."""
    if ds.kind == "B" and cfg.id in UNFAIR_ON_HUMAN_FIXES:
        return UNFAIR_VISIBLE
    if cfg.id == "L-att" and ds.scripted:
        return "scripted patches make no edit attempts: identical to C0"
    if len(cfg.off) == 1:
        (gate,) = cfg.off
        if not any(i.fired.get(gate) is not None for i in items if i.patch):
            return f"{gate} does not run on this dataset: identical to C0"
    return None


def group_not_evaluable(reasons: Sequence[str | None]) -> str | None:
    """A pooled group: unfair if any member is; "identical to C0" only if every member is (a member where the gate
    does not run still contributes correct, if uninformative, numbers)."""
    if UNFAIR_VISIBLE in reasons:
        return UNFAIR_VISIBLE
    if all(r is not None for r in reasons):
        return sorted(r for r in reasons if r is not None)[0]
    return None


def _result_lines(name: str, kind: str, items: Sequence[Item], why: Callable[[Config], str | None]) -> list[str]:
    production = BY_ID[C0].enabled
    lines = []
    for cfg in CONFIGS:
        reason = why(cfg)
        row: dict[str, object] = {"dataset": name, "kind": kind, "config": cfg.id, "records": len(items)}
        if reason is not None:
            row["not_evaluable"] = reason
        else:
            row["accepted"] = accepted_count(items, cfg.enabled)
            row["metrics"] = evaluate(items, cfg.enabled)
            if cfg.id != C0:
                row["vs_c0"] = discordant(items, production, cfg.enabled)
        lines.append(_dumps(row))
    lines.append(_dumps({"dataset": name, "kind": kind, "gate_firing": gate_firing(items, production)}))
    return lines


def _record_line(item: Item, why: Callable[[Config], str | None]) -> str:
    return _dumps(
        {
            "dataset": item.dataset,
            "file": item.file,
            "case_id": item.case_id,
            "label": item.label,
            "fired": fired_gates(item),
            "not_run": [g for g in gate_map.GATES if item.patch and item.fired.get(g) is None],
            "accepted": {c.id: accepted(item, c.enabled) for c in CONFIGS if why(c) is None},
        }
    )


def _load_all(root: Path, mode: Mode) -> tuple[dict[str, Loaded], dict[str, str]]:
    kinds = case_kinds(root)
    loaded: dict[str, Loaded] = {}
    skipped: dict[str, str] = {}
    for ds in DATASETS:
        if mode == "recorded":
            loaded[ds.name] = load(root, ds, kinds)
            continue
        try:
            loaded[ds.name] = recheck.load_current(root, ds, kinds)
        except recheck.NotEvaluableError as exc:
            skipped[ds.name] = str(exc)
    return loaded, skipped


def build(root: Path, prefix: str, mode: Mode = "recorded") -> Outputs:
    """`prefix`: the parts' file name stem, e.g. `ablation-v1` -> ablation-v1.results.jsonl. Mode "recorded"
    requires C0 to reproduce every record; mode "current" (today's static gates) lists where C0 now differs."""
    loaded, skipped = _load_all(root, mode)
    results: list[str] = []
    records: list[str] = []
    bad: list[str] = []
    off_table: dict[str, dict[str, list[str]]] = {}
    for ds in (d for d in DATASETS if d.name in loaded):
        items = loaded[ds.name].items
        bad += mismatches(items, BY_ID[C0])

        def why(cfg: Config, ds: Dataset = ds, items: list[Item] = items) -> str | None:
            return not_evaluable(ds, cfg, items)

        results += _result_lines(ds.name, ds.kind, items, why)
        records += [_record_line(i, why) for i in items]
        for cfg in CONFIGS:
            if (reason := why(cfg)) is not None:
                off_table.setdefault(reason, {}).setdefault(cfg.id, []).append(ds.name)
    for group in (g for g in GROUPS if all(m in loaded for m in g.members)):
        members = [BY_NAME[m] for m in group.members]
        items = [i for m in members for i in loaded[m.name].items]

        def gwhy(cfg: Config, members: list[Dataset] = members) -> str | None:
            return group_not_evaluable([not_evaluable(m, cfg, loaded[m.name].items) for m in members])

        results += _result_lines(group.name, group.kind, items, gwhy)
    header = {
        "schema_version": SCHEMA,
        "mode": mode,
        "gates": list(gate_map.GATES),
        "gate_codes": {g: sorted(c for c, gg in gate_map.CODE_GATE.items() if gg == g) for g in gate_map.GATES},
        "configs": {c.id: {"description": c.description, "off": sorted(c.off)} for c in CONFIGS},
        "metrics": {m: METRIC_TEXT[m] for m in METRICS},
        "kinds": KIND_NAMES,
        "datasets": [
            {
                "name": ds.name,
                "kind": ds.kind,
                "folder": ds.folder,
                "ecosystem": ds.ecosystem,
                "records": len(loaded[ds.name].items),
                "cases": len({i.case_id for i in loaded[ds.name].items}),
                "inputs_sha256": loaded[ds.name].digest,
            }
            for ds in DATASETS
            if ds.name in loaded
        ],
        "datasets_not_evaluable": skipped,
        "groups": [{"name": g.name, "kind": g.kind, "members": list(g.members)} for g in GROUPS],
        "not_evaluable": [
            {"reason": reason, "configs": {cfg: names for cfg, names in sorted(by_cfg.items())}}
            for reason, by_cfg in sorted(off_table.items())
        ],
        "outside_the_benchmark": list(NOT_IN_BENCHMARK),
        "c0_reproduces_recorded": not bad,
        "c0_differs_from_recorded": bad if mode == "current" else [],
        "parts": {"results": f"{prefix}.results.jsonl", "records": f"{prefix}.records.jsonl"},
    }
    return Outputs(
        header=json.dumps(header, indent=1, sort_keys=True) + "\n",
        results="\n".join(results) + "\n",
        records="\n".join(records) + "\n",
        mismatches=bad if mode == "recorded" else [],
    )
