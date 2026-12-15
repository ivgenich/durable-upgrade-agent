"""Case-level numbers (bench.ablation.cases): the case, not the attempt, is the unit."""

import json
from pathlib import Path

import pytest

from ddra.bench.ablation.cases import Attempt, case_level, cluster_bootstrap_ratio
from ddra.bench.ablation.datasets import GROUPS

REPO = Path(__file__).resolve().parents[2]


def _attempts(spec: dict[str, list[str]]) -> list[Attempt]:
    """spec: case -> one letter per run: w = accepted and wrong, a = accepted and right, r = rejected."""
    return [Attempt(case, x in "wa", x == "w") for case, runs in spec.items() for x in runs]


def test_counts_per_case() -> None:
    c = case_level(_attempts({"a": ["w", "w", "w"], "b": ["a", "w", "r"], "c": ["a", "a", "a"], "d": ["r"] * 3}))
    assert (c.attempts, c.cases, c.runs) == (12, 4, 3)
    assert (c.accepted, c.accepted_wrong) == (8, 4)
    assert (c.cases_accepted_any, c.cases_accepted_all) == (3, 2)
    assert (c.cases_wrong_any, c.cases_wrong_all) == (2, 1)
    assert c.cases_wrong_interval[0] < 2 / 3 < c.cases_wrong_interval[1]


def test_bootstrap_is_deterministic_and_seeded() -> None:
    clusters = [(1, 3), (0, 2), (3, 3), (0, 0), (0, 1)] * 3
    one = cluster_bootstrap_ratio(clusters, resamples=500, seed=7)
    assert one == cluster_bootstrap_ratio(clusters, resamples=500, seed=7)
    assert one != cluster_bootstrap_ratio(clusters, resamples=500, seed=8)
    (lo, hi), skipped = one
    assert 0.0 <= lo <= 4 / 9 <= hi <= 1.0
    assert skipped == 0


def test_bootstrap_edge_cases() -> None:
    assert cluster_bootstrap_ratio([(2, 2), (1, 1)], resamples=50)[0] == (1.0, 1.0)
    (interval, skipped) = cluster_bootstrap_ratio([(0, 0)], resamples=20)
    assert (interval, skipped) == ((0.0, 1.0), 20)
    with pytest.raises(ValueError, match="no clusters"):
        cluster_bootstrap_ratio([])
    with pytest.raises(ValueError, match="no attempts"):
        case_level([])


def test_a_clustered_bootstrap_is_wider_than_treating_attempts_as_independent() -> None:
    # Every case behaves the same in all its runs: 30 cases x 3 runs is really 30 observations.
    spec = {f"c{i}": ["w"] * 3 if i < 4 else ["a"] * 3 if i < 15 else ["r"] * 3 for i in range(30)}
    clustered = case_level(_attempts(spec)).ratio_interval
    flat = case_level(_attempts({f"{c}-{n}": [x] for c, runs in spec.items() for n, x in enumerate(runs)}))
    assert clustered[1] - clustered[0] > flat.ratio_interval[1] - flat.ratio_interval[0]


def test_the_committed_paid_runs_per_case() -> None:
    """Pins the README headline's per-case numbers to the committed ablation records (Sonnet 5.5 runs 2 to 4)."""
    members = next(g.members for g in GROUPS if g.name == "real-sonnet-5-5-runs2-4")
    lines = (REPO / "results/ablation/ablation-v1.records.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [r for r in map(json.loads, lines) if r["dataset"] in members]
    c = case_level(Attempt(r["case_id"], r["accepted"]["C0"] is True, r["label"] == "incorrect") for r in rows)
    assert (c.attempts, c.cases, c.runs, c.accepted, c.accepted_wrong) == (90, 30, 3, 44, 10)
    assert (c.cases_accepted_any, c.cases_accepted_all, c.cases_wrong_any, c.cases_wrong_all) == (15, 14, 4, 3)
    assert [round(x, 2) for x in c.ratio_interval] == [0.03, 0.45]
    assert [round(x, 2) for x in c.cases_wrong_interval] == [0.11, 0.52]
