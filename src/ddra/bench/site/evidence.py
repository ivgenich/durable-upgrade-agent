"""Everything the page shows, loaded and checked in one place."""

from dataclasses import dataclass
from pathlib import Path

from ddra.bench.site.ablation import Ablation, load_ablation
from ddra.bench.site.injection import Injection, load_injection
from ddra.bench.site.kills import KillSummary, load_kill_summaries
from ddra.bench.site.live import LiveEvidence, load_live
from ddra.bench.site.repair import FalseAccept, Run, false_accepts, load_runs


@dataclass(frozen=True)
class Evidence:
    runs: list[Run]
    false_accepts: list[FalseAccept]
    kills: list[KillSummary]
    live: LiveEvidence
    injection: Injection
    ablation: Ablation


def collect(root: Path) -> Evidence:
    runs = load_runs(root)
    return Evidence(
        runs,
        false_accepts(root, runs),
        load_kill_summaries(root),
        load_live(root),
        load_injection(root),
        load_ablation(root),
    )


def headline_run(runs: list[Run]) -> Run | None:
    """The latest paid run on the real suite: the README's false-accept and cost lines come from it."""
    real = [r for r in runs if r.paid and not r.hand_copied and any(s.suite == "real" for s in r.suites)]
    return max(real, key=lambda r: (r.started, r.name)) if real else None


def headline_kills(kills: list[KillSummary]) -> KillSummary:
    return max(kills, key=lambda k: (k.tests, k.file))
