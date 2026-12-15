"""Case-level numbers for pooled runs: the case, not the attempt, is the unit.

Three paid runs on the same 30 cases give 90 attempts, but not 90 independent ones: a case that fools the gates in
one run tends to fool them in every run. So next to the pooled count this module reports what happened per case
(cases with any false accept, cases with an accepted patch in every run) and two intervals that treat the case as
the unit:

- a Wilson interval on cases (cases with any false accept, out of cases with any accepted patch);
- a case-level (cluster) bootstrap of the pooled ratio wrong / accepted: resample the cases with replacement, keep
  every attempt of a drawn case, take the 2.5th and 97.5th percentiles. Fixed seed, so the same records always give
  the same interval. Resamples with no accepted patch have no ratio and are skipped (and counted).

No model, Docker or network: it reads graded attempts only.
"""

import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from ddra.bench.stats import wilson

RESAMPLES = 10_000
SEED = 20261215


@dataclass(frozen=True)
class Attempt:
    case_id: str
    accepted: bool
    wrong: bool  # accepted or not, the patch is incorrect (hidden tests fail)


@dataclass(frozen=True)
class CaseLevel:
    attempts: int
    cases: int
    runs: int  # the most attempts any case has
    accepted: int  # attempts accepted
    accepted_wrong: int  # attempts accepted and wrong (false accepts)
    cases_accepted_any: int  # cases with an accepted patch in at least one run
    cases_accepted_all: int  # cases with an accepted patch in every run
    cases_wrong_any: int  # cases with a false accept in at least one run
    cases_wrong_all: int  # cases with a false accept in every run
    cases_wrong_interval: tuple[float, float]  # Wilson, cases_wrong_any of cases_accepted_any
    ratio_interval: tuple[float, float]  # case-level bootstrap of accepted_wrong / accepted
    resamples: int
    skipped_resamples: int  # resamples with no accepted patch
    seed: int


def _percentile(sorted_values: Sequence[float], p: float) -> float:
    """Linear interpolation between closest ranks (the same as numpy's default)."""
    if not sorted_values:
        raise ValueError("no values")
    pos = p * (len(sorted_values) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def cluster_bootstrap_ratio(
    clusters: Sequence[tuple[int, int]], resamples: int = RESAMPLES, seed: int = SEED
) -> tuple[tuple[float, float], int]:
    """95% percentile interval for sum(k) / sum(n), resampling whole clusters (k, n); and the resamples skipped
    because their sum(n) was 0."""
    if not clusters:
        raise ValueError("no clusters")
    if resamples < 1:
        raise ValueError("need at least one resample")
    rng = random.Random(seed)  # noqa: S311 - a statistic, not a secret
    m = len(clusters)
    ratios: list[float] = []
    skipped = 0
    for _ in range(resamples):
        k = n = 0
        for _ in range(m):
            ck, cn = clusters[int(rng.random() * m)]
            k += ck
            n += cn
        if n == 0:
            skipped += 1
            continue
        ratios.append(k / n)
    if not ratios:
        return (0.0, 1.0), skipped
    ratios.sort()
    return (_percentile(ratios, 0.025), _percentile(ratios, 0.975)), skipped


def case_level(attempts: Iterable[Attempt], resamples: int = RESAMPLES, seed: int = SEED) -> CaseLevel:
    by_case: dict[str, list[Attempt]] = {}
    for a in attempts:
        by_case.setdefault(a.case_id, []).append(a)
    if not by_case:
        raise ValueError("no attempts")
    cases = sorted(by_case)
    clusters = [(sum(a.accepted and a.wrong for a in by_case[c]), sum(a.accepted for a in by_case[c])) for c in cases]
    with_accept = sum(1 for _, n in clusters if n)
    with_wrong = sum(1 for k, _ in clusters if k)
    interval, skipped = cluster_bootstrap_ratio(clusters, resamples, seed)
    return CaseLevel(
        attempts=sum(len(v) for v in by_case.values()),
        cases=len(cases),
        runs=max(len(v) for v in by_case.values()),
        accepted=sum(n for _, n in clusters),
        accepted_wrong=sum(k for k, _ in clusters),
        cases_accepted_any=with_accept,
        cases_accepted_all=sum(1 for c in cases if all(a.accepted for a in by_case[c])),
        cases_wrong_any=with_wrong,
        cases_wrong_all=sum(1 for c in cases if all(a.accepted and a.wrong for a in by_case[c])),
        cases_wrong_interval=wilson(with_wrong, with_accept),
        ratio_interval=interval,
        resamples=resamples,
        skipped_resamples=skipped,
        seed=seed,
    )
