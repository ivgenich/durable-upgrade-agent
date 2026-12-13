"""Turn run records into the benchmark score: false-accept rate first, then repair rate and cost."""

import statistics
from collections.abc import Sequence

from ddra.bench.records import RunRecord
from ddra.bench.stats import wilson

type Score = dict[str, object]

_DIGITS = 4


def _r(x: float) -> float:
    return round(x, _DIGITS)


def _rate(successes: int, n: int) -> Score:
    low, high = wilson(successes, n)
    value = _r(successes / n) if n else None
    return {"value": value, "ci95_low": _r(low), "ci95_high": _r(high), "numerator": successes, "denominator": n}


def score_bucket(records: Sequence[RunRecord]) -> Score:
    """Score one group of records. Ungraded records (hidden_tests_pass None) are counted but excluded from rates."""
    graded = [r for r in records if r.hidden_tests_pass is not None]
    accepted = [r for r in graded if r.gates_passed]
    false_accepts = sum(1 for r in accepted if r.hidden_tests_pass is False)
    hidden_pass = sum(1 for r in graded if r.hidden_tests_pass)
    usd = [r.usd for r in records]
    return {
        "n": len(records),
        "ungraded": len(records) - len(graded),
        "gates_passed": sum(1 for r in records if r.gates_passed),
        "hidden_pass": hidden_pass,
        "false_accepts": false_accepts,
        "false_accept_rate": _rate(false_accepts, len(accepted)),
        "repair_rate": _rate(hidden_pass, len(graded)),
        "total_usd": _r(sum(usd)),
        "median_usd": _r(statistics.median(usd)) if usd else None,
        "mean_llm_calls": _r(statistics.fmean(r.llm_calls for r in records)) if records else None,
    }


def score(records: Sequence[RunRecord]) -> Score:
    """Score overall and per suite; suites appear in sorted order and only when they have records."""
    suites = sorted({r.suite for r in records})
    return {
        "schema_version": "1",
        "overall": score_bucket(records),
        "suites": {s: score_bucket([r for r in records if r.suite == s]) for s in suites},
    }
