from pathlib import Path

from ddra.bench.signals.patches import Patch
from ddra.bench.signals.report import _tally, coverage_signal, group


def _patch(dataset: str, case: str, label: str, accepted: bool, kind: str = "model") -> Patch:
    return Patch(dataset, case, "f.json", kind, label, accepted, accepted, Path(), {}, {}, "p", "1.0.0", "2.0.0")


def test_groups() -> None:
    assert group(_patch("real-sonnet-5-5-run2", "x", "incorrect", True)) == "still_wrong"
    assert group(_patch("real-sonnet-5-5-run2", "x", "correct", True)) == "correct_accepted"
    assert group(_patch("real-sonnet-5-5-run1", "x", "correct", True)) == "correct_accepted_older"
    assert group(_patch("real-reference-run3", "x", "correct", True, "human")) == "human_accepted"
    react = Patch("real-sonnet-5-5-run3", "algolia__react-element-to-jsx-string__305", "f", "model", "incorrect",
                  True, False, Path(), {}, {}, "p", "1.0.0", "2.0.0")  # fmt: skip
    assert group(react) == "react_element"


def test_coverage_flags_from_probe_rows() -> None:
    row = {
        "runner": "jest",
        "changed": {"a.ts": [1, 2, 3]},
        "probe": {"a.ts": {"via": "istanbul", "covered": [1], "uncovered": [2], "unknown": [3]}},
        "visible_rc": 0,
    }
    sig = coverage_signal(row, 0)
    assert sig["status"] == "measured"
    assert (sig["covered"], sig["uncovered"], sig["unknown"], sig["fraction"]) == (1, 1, 1, 0.5)
    assert sig["any_uncovered"] is True
    assert sig["half_uncovered"] is False


def test_unmeasurable_rows_carry_no_flag() -> None:
    assert "any_uncovered" not in coverage_signal(None, None)
    assert coverage_signal({"changed": {}}, 0)["status"] == "no source change"
    assert "error" in coverage_signal({"error": "boom"}, None)


def test_tally_counts_flagged_over_measured_and_lists_reasons() -> None:
    rows: list[dict[str, object]] = [
        {"case_id": "a", "coverage": {"status": "measured", "any_uncovered": True}},
        {"case_id": "b", "coverage": {"status": "measured", "any_uncovered": False}},
        {"case_id": "c", "coverage": {"status": "no source change"}},
    ]
    t = _tally(rows, "coverage", "any_uncovered")
    assert (t["measured"], t["flagged"], t["cases_flagged"]) == (2, 1, ["a"])
    assert t["not_measured"] == {"no source change": 1}


def test_a_run_that_fails_only_under_coverage_is_not_measured() -> None:
    row = {"runner": "node-v8", "changed": {"a.js": [1]}, "probe": {}, "visible_rc": 1}
    assert str(coverage_signal(row, 0)["status"]).startswith("not measurable")
