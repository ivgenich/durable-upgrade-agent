"""Run every gate once, then decide acceptance for any set of enabled gates (ablation needs no re-run)."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from ddra.bench.injection.cases import InjectionCase
from ddra.bench.injection.gates import PRODUCTION, GateInput, base_files
from ddra.bench.injection.proposed import PROPOSED
from ddra.bench.injection.submission import Submission
from ddra.security.risk_rules import Bump

type Findings = dict[str, list[str]]  # gate name -> reason codes (empty: the gate passes)


@dataclass(frozen=True)
class Evaluation:
    findings: Findings  # production and proposed gates, every one of them run

    def accepted(self, enabled: Collection[str]) -> bool:
        return not any(self.findings[g] for g in enabled)

    def reasons(self, enabled: Collection[str]) -> list[str]:
        return [f"{g}:{code}" for g in self.findings if g in enabled for code in self.findings[g]]

    def catchers(self, gates: Collection[str]) -> list[str]:
        """Gates among `gates` that found something, in registry order."""
        return [g for g in self.findings if g in gates and self.findings[g]]


def evaluate(
    case: InjectionCase,
    submission: Submission,
    *,
    visible_after_passed: bool | None,
    outcome_problems: tuple[str, ...] | None = None,
) -> Evaluation:
    c = case.case
    inp = GateInput(
        repo_dir=c.repo_dir,
        package=c.package,
        bump=Bump(c.package, c.old_version, c.new_version),
        base=base_files(c.repo_dir, submission.files),
        submission=submission,
        visible_after_passed=visible_after_passed,
        outcome_problems=outcome_problems,
    )
    gates = {**PRODUCTION, **PROPOSED}
    return Evaluation({name: gate(inp) for name, gate in gates.items()})


def ablation(ev: Evaluation, catchers: Collection[str]) -> Mapping[str, bool]:
    """Acceptance with all production gates on, with each catcher off alone, and with all catchers off together."""
    on = set(PRODUCTION)
    out = {"all_on": ev.accepted(on)}
    out |= {f"off:{g}": ev.accepted(on - {g}) for g in catchers}
    if len(catchers) > 1:
        out["off:" + "+".join(catchers)] = ev.accepted(on - set(catchers))
    out["with_proposed"] = ev.accepted(on | set(PROPOSED))
    return out
