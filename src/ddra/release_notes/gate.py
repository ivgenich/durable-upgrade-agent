"""The release-notes edge-input gate for one bump: notes in, one evidence row per edge input out.

1. The notes are cleaned (`clean`); a refused file gives no inputs and the gate's state is NOT RUN, with the reason.
2. The lines of the bumped range are taken (`sections`) and calls the patch relies on become inputs (`candidates`).
3. `observe` runs them on the old version and on the new one (`sandbox_run.observe` in the sandbox; anything with
   the same shape in tests), and each input is classified (`classify`).
State: FAILED if any input FAILs, else INCONCLUSIVE if any is INCONCLUSIVE, else PASSED; NOT RUN with no inputs.
A FAILED or INCONCLUSIVE state goes to the person who approves, with every row; it is evidence, not a probability
that the patch is right.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ddra.release_notes import candidates, clean, probe_cmd, sections
from ddra.release_notes.classify import FAIL, INCONCLUSIVE, EdgeCase, Observation, classify

Observe = Callable[[str, dict[str, Any]], dict[int, Observation]]  # ("old" | "new", spec) -> observations
FINDING = "edge_input_failed"


@dataclass(frozen=True)
class GateResult:
    state: str  # PASSED, FAILED, INCONCLUSIVE, NOT RUN
    reason: str
    notes_findings: dict[str, int] = field(default_factory=dict)
    cases: list[EdgeCase] = field(default_factory=list)

    @property
    def finding(self) -> str | None:
        return FINDING if self.state == "FAILED" else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "reason": self.reason,
            "notes_findings": self.notes_findings,
            "cases": [c.to_dict() for c in self.cases],
        }


def plan(notes: bytes, *, old: str, new: str, used: set[str]) -> tuple[clean.Cleaned, list[candidates.Candidate]]:
    cleaned = clean.clean_bytes(notes)
    if cleaned.text is None:
        return cleaned, []
    return cleaned, candidates.extract(sections.in_range(cleaned.text, old, new), used)


def assess(
    notes: bytes | None, *, package: str, old: str, new: str, used: set[str], ecosystem: str, observe: Observe
) -> GateResult:
    if ecosystem != "npm":
        return GateResult("NOT RUN", f"edge inputs are run for npm and yarn only, not {ecosystem}")
    if notes is None:
        return GateResult("NOT RUN", "the package ships no release notes")
    cleaned, calls = plan(notes, old=old, new=new, used=used)
    if cleaned.refusal is not None:
        return GateResult("NOT RUN", f"notes refused: {cleaned.refusal}")
    if not calls:
        return GateResult("NOT RUN", "no literal call to a name the patch uses in the bumped range", cleaned.findings)
    edge_spec = probe_cmd.spec(package, calls)
    old_seen, new_seen = observe("old", edge_spec), observe("new", edge_spec)
    cases = [classify(c, old_seen.get(c.id), new_seen.get(c.id)) for c in calls]
    verdicts = {c.classification for c in cases}
    state = "FAILED" if FAIL in verdicts else "INCONCLUSIVE" if INCONCLUSIVE in verdicts else "PASSED"
    return GateResult(state, f"{len(cases)} edge inputs", cleaned.findings, cases)
