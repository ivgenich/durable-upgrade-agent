"""Everything the page shows, loaded and checked in one place."""

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from ddra.bench.ablation.cases import CaseLevel
from ddra.bench.graded import hidden_tests
from ddra.bench.site.ablation import Ablation, case_level_c0, load_ablation
from ddra.bench.site.clean import COST_RUN, CleanRuns, clean_runs
from ddra.bench.site.graded import GradedEvidence, graded_evidence
from ddra.bench.site.injection import Injection, Scripted, check_writeups, load_injection, scripted
from ddra.bench.site.kills import KillSummary, load_kill_summaries
from ddra.bench.site.live import LiveEvidence, load_live
from ddra.bench.site.nightly import NightlyGap, NightlyRun, load_or_gap
from ddra.bench.site.repair import FalseAccept, Run, false_accepts, load_runs
from ddra.bench.site.sources import SiteSourceError, read_object
from ddra.bench.site.today import TODAY, TodayGates, load_today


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
    model_managers: dict[str, int]  # package manager -> cases in MODEL_GROUP (benchmarks/real/manifest.json)
    today: TodayGates  # the same stored patches under today's static gates (in-sample)
    graded: GradedEvidence  # the same figures on the cases graded by hidden tests (bench.graded)
    clean: CleanRuns  # the clean reruns from tag v0.3.0: the README's wrong-patch, correct-fix and cost rows
    unseen: frozenset[str]  # real and hold-out cases with no hidden tests: a false accept there cannot be seen
    nightly: NightlyRun | NightlyGap | None = None  # the latest nightly summary, when a folder of them is given


# The paid real runs the headline pools: three runs of one model on the same 30 cases (bench.ablation.datasets).
MODEL_GROUP = "real-sonnet-5-5-runs2-4"
HUMAN_FIXES = "real-reference-run3"
REAL_MANIFEST = "benchmarks/real/manifest.json"
HOLDOUT_SUITES = ("benchmarks/holdout", "benchmarks/holdout-2")


def package_managers(root: Path, case_ids: set[str]) -> dict[str, int]:
    """npm or yarn (v1) per case, from the real-suite manifest (no package_manager: npm)."""
    cases = read_object(root, REAL_MANIFEST).get("cases")
    if not isinstance(cases, list):
        raise SiteSourceError(f"{REAL_MANIFEST}: 'cases' must be a list")
    found = {str(c["task_id"]): str(c.get("package_manager", "npm")) for c in cases if isinstance(c, dict)}
    missing = sorted(case_ids - set(found))
    if missing:
        raise SiteSourceError(f"{REAL_MANIFEST}: no entry for {', '.join(missing)}")
    return dict(sorted(Counter(found[c] for c in case_ids).items()))


def unseen_cases(root: Path, real: dict[str, bool]) -> frozenset[str]:
    marks = dict(real)
    for suite in HOLDOUT_SUITES:
        try:
            marks |= hidden_tests(root / suite)
        except (OSError, ValueError) as exc:
            raise SiteSourceError(f"{suite}/manifest.json: {exc}") from exc
    return frozenset(case for case, hidden in marks.items() if not hidden)


def collect(root: Path, nightly_dir: Path | None = None) -> Evidence:
    """`nightly_dir`: a folder of nightly summaries (site.nightly); the README blocks never read it."""
    runs = load_runs(root)
    injection = load_injection(root)
    ablation = load_ablation(root)
    sc = scripted(root, ablation)
    check_writeups(injection, sc)
    cases = case_level_c0(ablation.group(MODEL_GROUP), MODEL_GROUP)
    pooled = ablation.row(MODEL_GROUP, "C0").fa_among_accepted
    if pooled is None or (pooled.k, pooled.n) != (cases.accepted_wrong, cases.accepted):
        raise SiteSourceError(f"{ablation.results}: {MODEL_GROUP} C0 does not match its records")
    managers = package_managers(root, {r.case_id for r in ablation.group(MODEL_GROUP)})
    today = load_today(root)
    then = today.at_run_time.fa_among_accepted
    if (then.k, then.n) != (cases.accepted_wrong, cases.accepted) or today.records != cases.attempts:
        raise SiteSourceError(
            f"{TODAY}: its run-time numbers do not match {ablation.results} (re-run ablate --mode today)"
        )
    graded = graded_evidence(root, ablation.group(MODEL_GROUP), today)
    return Evidence(
        runs,
        false_accepts(root, runs),
        load_kill_summaries(root),
        load_live(root),
        injection,
        ablation,
        sc,
        cases,
        managers,
        today,
        graded,
        clean_runs(runs, graded.hidden, graded.trigger),
        unseen_cases(root, graded.hidden),
        load_or_gap(nightly_dir) if nightly_dir is not None else None,
    )


def cost_run(runs: list[Run]) -> Run | None:
    """The clean v0.3.0 model run over all 30 real cases: the README's cost line comes from it. The hold-out run is
    scored on its own and is not a headline run."""
    return next((r for r in runs if r.name == COST_RUN and r.paid and not r.hand_copied), None)


def headline_kills(kills: list[KillSummary]) -> KillSummary:
    return max(kills, key=lambda k: (k.tests, k.file))
