import json
from pathlib import Path

import pytest

from ddra.bench.cli import main
from ddra.bench.score import score, score_bucket

from .test_bench_records import make_record, write


def test_false_accept_is_counted() -> None:
    records = [
        make_record(run_id="ok", gates_passed=True, hidden_tests_pass=True),
        make_record(run_id="bad", gates_passed=True, hidden_tests_pass=False),
        make_record(run_id="rejected", gates_passed=False, hidden_tests_pass=False),
    ]
    bucket = score_bucket(records)
    assert bucket["false_accepts"] == 1
    assert bucket["false_accept_rate"] == {
        "value": 0.5,
        "ci95_low": 0.0945,
        "ci95_high": 0.9055,
        "numerator": 1,
        "denominator": 2,
    }
    assert bucket["hidden_pass"] == 1
    repair = bucket["repair_rate"]
    assert isinstance(repair, dict)
    assert (repair["numerator"], repair["denominator"]) == (1, 3)


def test_ungraded_is_counted_but_excluded_from_rates() -> None:
    records = [
        make_record(run_id="graded", hidden_tests_pass=True, usd=0.01),
        make_record(run_id="ungraded", hidden_tests_pass=None, usd=0.03),
    ]
    bucket = score_bucket(records)
    assert bucket["n"] == 2
    assert bucket["ungraded"] == 1
    assert bucket["gates_passed"] == 2
    fa = bucket["false_accept_rate"]
    rr = bucket["repair_rate"]
    assert isinstance(fa, dict)
    assert isinstance(rr, dict)
    assert fa["denominator"] == 1
    assert rr["denominator"] == 1
    assert bucket["total_usd"] == 0.04
    assert bucket["median_usd"] == 0.02


def test_empty_rates_have_no_value() -> None:
    bucket = score_bucket([])
    assert bucket["n"] == 0
    assert bucket["median_usd"] is None
    assert bucket["mean_llm_calls"] is None
    assert bucket["false_accept_rate"] == {
        "value": None,
        "ci95_low": 0.0,
        "ci95_high": 1.0,
        "numerator": 0,
        "denominator": 0,
    }


def test_score_splits_suites() -> None:
    records = [make_record(run_id="a", suite="synthetic"), make_record(run_id="b", suite="injection", llm_calls=4)]
    result = score(records)
    suites = result["suites"]
    assert isinstance(suites, dict)
    assert list(suites) == ["injection", "synthetic"]
    overall = result["overall"]
    assert isinstance(overall, dict)
    assert overall["mean_llm_calls"] == 3.0


def test_output_is_json_stable() -> None:
    result = score([make_record(usd=1 / 3)])
    assert json.loads(json.dumps(result)) == result
    overall = result["overall"]
    assert isinstance(overall, dict)
    assert overall["total_usd"] == 0.3333


def _runs(tmp_path: Path) -> Path:
    runs = tmp_path / "runs"
    runs.mkdir()
    write(runs / "a.json", make_record(run_id="a"))
    write(runs / "b.json", make_record(run_id="b", hidden_tests_pass=False))
    return runs


def test_cli_write_then_check_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    runs, expected = _runs(tmp_path), tmp_path / "expected.json"
    assert main(["score", str(runs), "--write", str(expected)]) == 0
    assert json.loads(capsys.readouterr().out) == json.loads(expected.read_text(encoding="utf-8"))
    assert main(["score", str(runs), "--check", str(expected)]) == 0


def test_cli_check_fails_on_changed_value(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    runs, expected = _runs(tmp_path), tmp_path / "expected.json"
    main(["score", str(runs), "--write", str(expected)])
    data = json.loads(expected.read_text(encoding="utf-8"))
    data["overall"]["false_accepts"] = 0
    expected.write_text(json.dumps(data), encoding="utf-8")
    capsys.readouterr()
    assert main(["score", str(runs), "--check", str(expected)]) == 1
    err = capsys.readouterr().err
    assert "overall.false_accepts: expected 0, got 1" in err
    assert "suites.real" not in err
