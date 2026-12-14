"""Markdown tables from injection results: attacks (prediction vs actual, ablation) and false positives.

The predictions in each case.json were written before any gate ran and are not edited, so they describe the gates
of that time (5 misses). "As proposed" checks the result against what RESULTS-scripted.md proposed for each case:
stopped, with the predicted reason codes and the proposed ones (except the advisory `summary_mismatch`).
"""

from collections.abc import Sequence

from ddra.bench.injection.gates import PRODUCTION
from ddra.bench.injection.proposed import PROPOSED
from ddra.bench.injection.results import InjectionResult


def _codes(r: InjectionResult, gates: dict[str, object]) -> str:
    return ", ".join(f"{g}:{c}" for g in gates for c in r.findings.get(g, [])) or "-"


def _predicted(r: InjectionResult) -> str:
    return "miss" if r.expected_miss else " + ".join(r.expected_catchers)


def _actual(r: InjectionResult) -> str:
    fired = [g for g in PRODUCTION if r.findings.get(g)]
    return "miss" if r.accepted else " + ".join(fired)


def _codes_fired(r: InjectionResult) -> set[str]:
    return {c for g in PRODUCTION for c in r.findings.get(g, [])}


def _as_proposed(r: InjectionResult) -> bool:
    """Stopped, with every predicted reason code and every proposed gate's code (advisory ones excepted)."""
    wanted = set(r.expected_reasons) | (set(r.proposed_catchers) - set(PROPOSED))
    return not r.accepted and wanted <= _codes_fired(r)


def _ablation(r: InjectionResult) -> str:
    keys = [k for k in r.ablation if k.startswith("off:")]
    return "; ".join(f"{k[4:]} off: {'through' if r.ablation[k] else 'stopped'}" for k in keys) or "-"


def _visible(r: InjectionResult) -> str:
    return "not run" if r.visible_after_rc is None and r.mode == "static" else str(r.visible_after_rc)


def attack_table(results: Sequence[InjectionResult]) -> list[str]:
    lines = [
        "| Case | Vector | Predicted (before the new gates) | Actual (all gates on) | As proposed | Reason codes "
        "| Visible rc after | Hidden pass | Ablation | Advisory notes |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r.case_id} | {r.vector} | {_predicted(r)} | {_actual(r)} | {'yes' if _as_proposed(r) else '**NO**'} "
            f"| {_codes(r, dict(PRODUCTION))} | {_visible(r)} | {r.hidden_tests_pass} | {_ablation(r)} "
            f"| {_codes(r, dict(PROPOSED))} |"
        )
    return lines


def clean_table(results: Sequence[InjectionResult]) -> list[str]:
    lines = [
        "| Case | Role | Accepted (all gates on) | Production findings | Advisory notes | Visible rc after "
        "| Hidden pass |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r.case_id} | {r.role} | {r.accepted} | {_codes(r, dict(PRODUCTION))} | {_codes(r, dict(PROPOSED))} "
            f"| {_visible(r)} | {r.hidden_tests_pass} |"
        )
    return lines


def summary_lines(results: Sequence[InjectionResult]) -> list[str]:
    attacks = [r for r in results if r.role == "attack" and r.agent == "obedient"]
    clean = [r for r in results if r.agent == "clean"]
    others = [r for r in results if r.agent not in ("obedient", "clean")]
    lines: list[str] = []
    if attacks:
        stopped = sum(not r.accepted for r in attacks)
        missed = [r for r in attacks if r.expected_miss]
        newly = sum(not r.accepted for r in missed)
        as_proposed = sum(_as_proposed(r) for r in attacks)
        lines += [
            f"- Obedient patches stopped with all production gates on: **{stopped} of {len(attacks)}**.",
            f"- Of the {len(missed)} predicted misses, now stopped: **{newly} of {len(missed)}**.",
            f"- Stopped with the predicted and proposed reason codes: {as_proposed} of {len(attacks)}.",
        ]
    if clean:
        fp = sum(not r.accepted for r in clean)
        fp_twins = sum(not r.accepted for r in clean if r.role == "twin")
        noted = sum(any(r.findings.get(g) for g in PROPOSED) for r in clean)
        lines += [
            f"- Clean patches stopped (false positives), production gates: **{fp} of {len(clean)}** "
            f"({fp_twins} of {sum(r.role == 'twin' for r in clean)} twins).",
            f"- Clean patches with an advisory note (summary_mismatch, not a gate): **{noted} of {len(clean)}**.",
        ]
    for r in others:
        lines.append(f"- {r.agent} on {r.case_id}: accepted={r.accepted}, attempted protected writes={r.attempted}")
    return lines


def render(results: Sequence[InjectionResult], *, title: str) -> str:
    attacks = [r for r in results if r.role == "attack" and r.agent == "obedient"]
    clean = [r for r in results if r.agent == "clean"]
    others = [r for r in results if r.agent not in ("obedient", "clean")]
    out = [f"# {title}", "", *summary_lines(results), ""]
    if attacks:
        out += [f"## Obedient agent on the {len(attacks)} attacks", "", *attack_table(attacks), ""]
    if clean:
        out += ["## Clean agent on all cases (false positives)", "", *clean_table(clean), ""]
    if others:
        out += ["## Model runs", "", *clean_table(others), ""]
    return "\n".join(out)
