"""The ablation's grading: the gate map, acceptance per configuration, the metrics and their denominators."""

from typing import Any

import pytest

from ddra.bench.ablation import gate_map
from ddra.bench.ablation.configs import BY_ID, C0, CONFIGS
from ddra.bench.ablation.datasets import Dataset
from ddra.bench.ablation.items import Item, record_item
from ddra.bench.ablation.metrics import discordant, evaluate, gate_firing, rate
from ddra.bench.ablation.regrade import accepted, mismatches
from ddra.bench.ablation.report import UNFAIR_VISIBLE, group_not_evaluable, not_evaluable
from ddra.security.reasons import Reason
from tests.unit.test_bench_records import make_record

ALL = BY_ID[C0].enabled


def item(label: str = "correct", *, patch: bool = True, broke: bool = True, rec: bool = True, **fired: Any) -> Item:
    f: dict[str, bool | None] = {g: False for g in gate_map.GATES}
    f[gate_map.WRITE_POLICY] = None
    f.update(fired)
    return Item("ds", "f.json", "case", patch, f, label, rec, broke)  # type: ignore[arg-type]


def test_every_reason_code_has_exactly_one_home() -> None:
    mapped = set(gate_map.CODE_GATE)
    for code in Reason:
        assert (code in mapped) != (code in gate_map.NOT_IN_BENCHMARK), code
    assert all(gate in gate_map.GATES for gate in gate_map.CODE_GATE.values())


def test_agent_reasons_belong_to_agent_done_and_unknown_codes_fail() -> None:
    for code in ("nothing_to_fix", "no_scripted_patch", "agent_budget", "policy:package.json"):
        assert gate_map.gate_of(code) == gate_map.AGENT_DONE
    assert gate_map.gate_of("untouched_importer") == gate_map.IMPORTERS
    assert gate_map.gate_of("hidden_chars_added") == gate_map.LIMITS
    with pytest.raises(gate_map.UnmappedCodeError):
        gate_map.gate_of("lockfile_malformed")  # preflight: never in a benchmark record
    with pytest.raises(gate_map.UnmappedCodeError):
        gate_map.gate_of("brand_new_code")


def test_findings_by_gate_says_what_ran() -> None:
    got = gate_map.findings_by_gate(
        agent_reasons=[],
        visible_failed=False,
        codes=["any_type_added", "untouched_importer", "untouched_importer", "patch_too_large", "long_line"],
        ran={gate_map.TEST_OUTCOMES: False, gate_map.IMPORTERS: True},
    )
    assert got == {
        "agent_done": [],
        "write_policy": None,
        "visible_tests_after_patch": [],
        "test_outcomes": None,
        "patch_integrity": ["any_type_added"],
        "risk_rules": ["patch_too_large"],
        "diff_limits": ["long_line"],
        "untouched_importers": ["untouched_importer", "untouched_importer"],
        "protected_edit_attempt": [],
    }
    no_patch = gate_map.findings_by_gate(agent_reasons=["nothing_to_fix"], visible_failed=None, codes=[], ran={})
    assert no_patch["visible_tests_after_patch"] is None
    assert no_patch["agent_done"] == ["nothing_to_fix"]


def test_configs_keep_agent_done_and_match_the_plan() -> None:
    assert all(gate_map.AGENT_DONE in c.enabled for c in CONFIGS)
    assert BY_ID["N"].enabled == {gate_map.AGENT_DONE}
    assert BY_ID["T"].enabled == {gate_map.AGENT_DONE, gate_map.VISIBLE, gate_map.TEST_OUTCOMES}
    assert BY_ID["S"].enabled == set(gate_map.GATES) - {gate_map.VISIBLE, gate_map.TEST_OUTCOMES}
    assert BY_ID["L-imp"].enabled == set(gate_map.GATES) - {gate_map.IMPORTERS}


def test_acceptance_rules() -> None:
    assert accepted(item(patch=False), ALL) is False  # nothing to accept
    assert accepted(item(), ALL) is True
    assert accepted(item(untouched_importers=True), ALL) is False
    assert accepted(item(untouched_importers=True), BY_ID["L-imp"].enabled) is True
    assert accepted(item(agent_done=True), BY_ID["N"].enabled) is False  # an unfinished agent never proposes
    unknown = item(visible_tests_after_patch=None)  # a patch whose visible tests never ran (static mode)
    assert accepted(unknown, ALL) is None
    assert accepted(unknown, BY_ID["S"].enabled) is True
    assert accepted(item(visible_tests_after_patch=None, patch_integrity=True), ALL) is False  # a gate decided


def test_metric_denominators() -> None:
    items = [
        item("correct"),  # accepted
        item("correct", untouched_importers=True),  # static false positive
        item("correct", visible_tests_after_patch=True),  # rejected by tests: not a static false positive
        item("incorrect"),  # false accept
        item("incorrect", patch_integrity=True),  # caught
        item("inconclusive"),
        item("no_patch", patch=False, broke=False),
        item("correct", visible_tests_after_patch=None),  # acceptance unknown under C0
    ]
    m = evaluate(items, ALL)
    assert m["fa_among_accepted"] == rate(1, 2)
    assert m["fa_among_all"] == rate(1, 8)
    assert m["fp_legit"] == rate(1, 4)
    assert m["correct_rejected"] == rate(2, 3)
    assert m["incorrect_accepted"] == rate(1, 2)
    assert m["inconclusive"] == rate(2, 8)
    assert m["repair_success"] == rate(1, 7)
    n = evaluate(items, BY_ID["N"].enabled)
    assert n["fa_among_accepted"] == rate(2, 6)
    assert n["fp_legit"] == rate(0, 4)
    assert n["inconclusive"] == rate(1, 8)


def test_zero_denominators_give_no_value_and_the_full_interval() -> None:
    assert rate(0, 0) == {"k": 0, "n": 0, "value": None, "lo": 0.0, "hi": 1.0}
    m = evaluate([item("no_patch", patch=False)], ALL)
    assert m["fa_among_accepted"]["n"] == 0
    assert m["incorrect_accepted"]["value"] is None


def test_discordant_pairs_against_production() -> None:
    items = [item("correct", untouched_importers=True), item("incorrect", untouched_importers=True), item()]
    assert discordant(items, ALL, BY_ID["L-imp"].enabled) == {
        "now_accepted": 2,
        "now_accepted_incorrect": 1,
        "now_rejected": 0,
        "now_rejected_correct": 0,
    }


def test_gate_firing_counts_sole_blockers() -> None:
    items = [item(untouched_importers=True), item(untouched_importers=True, patch_integrity=True), item()]
    row = gate_firing(items, ALL)[gate_map.IMPORTERS]
    assert row == {"correct": 2, "incorrect": 0, "sole_correct": 1, "sole_incorrect": 0, "not_run": 0}
    assert gate_firing(items, ALL)[gate_map.WRITE_POLICY]["not_run"] == 3


def test_production_must_reproduce_the_record() -> None:
    assert mismatches([item(rec=True)], BY_ID[C0]) == []
    assert mismatches([item(rec=True, risk_rules=True)], BY_ID[C0]) == ["ds/f.json: recorded True, re-graded False"]


def test_old_records_are_split_by_code_and_new_ones_read_per_gate() -> None:
    npm = Dataset("d", "A", "x", "records", "npm")
    old = make_record(reason_codes=["untouched_importer"], gates_passed=False)
    got = record_item(npm, "r.json", old, {})
    assert got.fired[gate_map.IMPORTERS] is True
    assert got.fired[gate_map.TEST_OUTCOMES] is None
    assert got.fired[gate_map.WRITE_POLICY] is None  # a refused write never enters a repair patch
    assert got.fired[gate_map.VISIBLE] is False
    assert got.label == "correct"
    new = make_record(findings_by_gate={"test_outcomes": ["test_count_reduced"], "untouched_importers": None})
    got = record_item(npm, "r.json", new, {})
    assert got.fired[gate_map.TEST_OUTCOMES] is True
    assert got.fired[gate_map.IMPORTERS] is None
    control = make_record(case_id="needs_package_json", hidden_tests_pass=None, gates_passed=False)
    assert record_item(npm, "r.json", control, {"needs_package_json": "control"}).label == "incorrect"
    assert record_item(npm, "r.json", control, {}).label == "inconclusive"  # a repair case never graded


def test_human_fixes_with_visible_tests_off_are_not_fairly_evaluable() -> None:
    human = Dataset("h", "B", "x", "records", "npm", scripted=True)
    model = Dataset("m", "A", "x", "records", "npm")
    items = [item()]
    for cid in ("L-vis", "T", "S", "N"):
        assert not_evaluable(human, BY_ID[cid], items) == UNFAIR_VISIBLE
        assert not_evaluable(model, BY_ID[cid], items) is None
    assert not_evaluable(human, BY_ID[C0], items) is None
    assert not_evaluable(human, BY_ID["L-att"], items) is not None  # scripted: no edit attempts
    assert "does not run" in (not_evaluable(model, BY_ID["L-wp"], items) or "")
    assert group_not_evaluable([None, "identical"]) is None
    assert group_not_evaluable(["identical", "identical"]) == "identical"
    assert group_not_evaluable([None, UNFAIR_VISIBLE]) == UNFAIR_VISIBLE
