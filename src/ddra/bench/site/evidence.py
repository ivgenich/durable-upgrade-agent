"""Everything the page shows, loaded and checked in one place."""

from dataclasses import dataclass
from pathlib import Path

from ddra.bench.ablation.cases import CaseLevel
from ddra.bench.site.ablation import Ablation, case_level_c0, load_ablation
from ddra.bench.site.injection import Injection, Scripted, check_writeups, load_injection, scripted
from ddra.bench.site.kills import KillSummary, load_kill_summaries
from ddra.bench.site.live import LiveEvidence, load_live
from ddra.bench.site.repair import FalseAccept, Run, false_accepts, load_runs
from ddra.bench.site.sources import SiteSourceError


@dataclass(frozen=True)
class Evidence:
    runs: list[Run]
    false_accepts: list[FalseAccept]
    kills: list[KillSummary]
    live: LiveEvidence
    injection: Injection
    ablation: Ablation
    scripted: Scripted
    model_cases: CaseLevel  # the paid real runs pooled in MODEL_GROUP, per case


# The paid real runs the headline pools: three runs of one model on the same 30 cases (bench.ablation.datasets).
MODEL_GROUP = "real-sonnet-5-5-runs2-4"
HUMAN_FIXES = "real-reference-run3"


def collect(root: Path) -> Evidence:
    runs = load_runs(root)
    injection = load_injection(root)
    ablation = load_ablation(root)
    sc = scripted(root, ablation)
    check_writeups(injection, sc)
    cases = case_level_c0(ablation.group(MODEL_GROUP), MODEL_GROUP)
    pooled = ablation.row(MODEL_GROUP, "C0").fa_among_accepted
    if pooled is None or (pooled.k, pooled.n) != (cases.accepted_wrong, cases.accepted):
        raise SiteSourceError(f"{ablation.results}: {MODEL_GROUP} C0 does not match its records")
    return Evidence(
        runs,
        false_accepts(root, runs),
        load_kill_summaries(root),
        load_live(root),
        injection,
        ablation,
        sc,
        cases,
    )


def headline_run(runs: list[Run]) -> Run | None:
    """The latest paid run on the real suite: the README's false-accept and cost lines come from it."""
    real = [r for r in runs if r.paid and not r.hand_copied and any(s.suite == "real" for s in r.suites)]
    return max(real, key=lambda r: (r.started, r.name)) if real else None


def headline_kills(kills: list[KillSummary]) -> KillSummary:
    return max(kills, key=lambda k: (k.tests, k.file))
