"""The headline and today's-gates figures split by `hidden_tests` (bench.graded), from the committed ablation
records, the decisions `today-gates.json` changed, and the real-suite manifest. Human fixes are counted on the
trigger cases only: on a silent break the service never starts, so no fix of it is ever checked.
"""

from dataclasses import dataclass
from pathlib import Path

from ddra.bench.ablation import gate_map
from ddra.bench.graded import Count, Graded, Split, count, hidden_tests, split
from ddra.bench.real.manifest import load_manifest
from ddra.bench.site.ablation import Record
from ddra.bench.site.sources import SiteSourceError
from ddra.bench.site.today import TodayGates

REAL_SUITE = "benchmarks/real"


@dataclass(frozen=True)
class GradedEvidence:
    hidden: dict[str, bool]  # case -> has hidden tests
    then: Split  # gates as they ran at the time
    now: Split  # today's static gates, every finding blocks (as under auto)
    approve_first: Split  # today's static gates under approve_first
    trigger_cases: int  # real cases whose visible tests fail on the bump: the service starts on them
    trigger: tuple[str, ...]  # their ids
    human_before: Count  # their human fixes stopped by a static gate at the ablation commit
    human_today: Count
    human_approve_first: Count


def _unfinished(r: Record) -> bool:
    return gate_map.AGENT_DONE in r.fired


def graded_evidence(root: Path, records: list[Record], today: TodayGates) -> GradedEvidence:
    try:
        hidden = hidden_tests(root / REAL_SUITE)
        trigger = sorted(e.task_id for e in load_manifest(root / REAL_SUITE).cases if e.set == "trigger")
    except (OSError, ValueError) as exc:
        raise SiteSourceError(f"{REAL_SUITE}/manifest.json: {exc}") from exc

    def side(pick: int | None) -> Split:
        rows = []
        for r in records:
            if pick is None:
                accepted = r.accepted.get("C0") is True
            else:
                decided = today.changed.get((r.dataset, r.file))
                accepted = decided[pick] if decided is not None else r.accepted.get("C0") is True
            rows.append(Graded(r.case_id, r.label, accepted, _unfinished(r)))
        try:
            return split(rows, hidden)
        except ValueError as exc:
            raise SiteSourceError(f"{REAL_SUITE}/manifest.json: {exc}") from exc

    def stopped(codes: dict[str, list[str]]) -> Count:
        return count(sum(1 for c in trigger if codes.get(c)), len(trigger))

    # The ablation-commit file lists every case (an empty list: not stopped); today-gates.json lists stopped ones.
    if missing := sorted(set(trigger) - set(today.human_before_codes)):
        raise SiteSourceError(f"human fixes at the ablation commit: no codes for {', '.join(missing)}")

    return GradedEvidence(
        hidden=hidden,
        then=side(None),
        now=side(0),
        approve_first=side(1),
        trigger_cases=len(trigger),
        trigger=tuple(trigger),
        human_before=stopped(today.human_before_codes),
        human_today=stopped(today.human_today_codes),
        human_approve_first=stopped(today.human_approve_first_codes),
    )
