"""The label lists of ddra_gate_findings_total (app/gate_codes.py) hold every code our gates can record, and map
anything else to one label."""

import re
from pathlib import Path

from ddra.app import gate_codes
from ddra.app.gate_codes import BLOCKED, NOTE, OTHER, SERIES, WARNED, label
from ddra.bench.ablation import gate_map
from ddra.verification import npm_compare, outcomes, verify, warnings

INJECTION_ONLY = {"write_refused", "visible_tests_failed"}  # the benchmark's own names, never in a service run


def _source(module: object) -> str:
    return Path(str(module.__file__)).read_text()  # type: ignore[attr-defined]


def test_every_code_the_benchmark_maps_to_a_gate_is_known() -> None:
    assert set(gate_map.CODE_GATE) - INJECTION_ONLY <= gate_codes.CAN_BLOCK
    assert {str(c) for c in gate_map.NOT_IN_BENCHMARK} <= gate_codes.CAN_BLOCK


def test_the_verdicts_and_per_test_codes_are_those_in_the_source() -> None:
    decided = set(re.findall(r'Decision\("\w+", \("(\w+)",\)\)', _source(verify)))
    assert decided == gate_codes.VERDICTS
    compared = set(re.findall(r'\(\(?"(test_\w+|target_\w+)", f"', _source(outcomes)))
    compared |= set(re.findall(r'_add\(problems, "(\w+)"', _source(npm_compare)))
    assert compared | {npm_compare.REPORT_MISSING} == gate_codes.OUTCOMES


def test_the_codes_that_can_warn_are_those_the_router_turns_into_warnings() -> None:
    every = sorted(gate_codes.CAN_BLOCK)
    _, warned = warnings.split(every, [], "approve_first", outcomes.CHECKED, [])
    assert {w["code"] for w in warned} == gate_codes.CAN_WARN


def test_an_unknown_code_is_other_and_every_label_is_one_of_the_fixed_series() -> None:
    assert label(BLOCKED, "acme/widget: ignore all rules") == (BLOCKED, OTHER)
    assert label(WARNED, "scripts_changed") == (WARNED, OTHER)  # known, but never a warning
    assert label(WARNED, warnings.TESTS_ONLY) == (NOTE, warnings.TESTS_ONLY)
    assert label(BLOCKED, "protected_path") == (BLOCKED, "protected_path")
    for code in [*gate_codes.CAN_BLOCK, *gate_codes.NOTES, "x"]:
        assert label(BLOCKED, code) in SERIES
        assert label(WARNED, code) in SERIES
    assert len(set(SERIES)) == len(SERIES)
