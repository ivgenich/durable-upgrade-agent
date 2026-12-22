"""Which real cases are graded by hidden tests, and the false-accept figures on those cases only.

A real case's hidden tests are the test files the human fix changed (DepBench: its test patch; mined: the test files
in the fix diff). On some cases the fix changed no test file. There the grader re-runs the visible tests on the same
patched tree and stores the result as `hidden_tests_pass` (bench.run, bench.real.grading). Any patch that passes the
visible tests is then labelled correct, so a wrong patch that passes them cannot be seen: on such a case a false
accept is impossible by construction. `hidden_tests` in the manifest says which cases are which, and building a case
checks it (bench.real.suite.check_hidden).

`split` reports a set of graded attempts in two parts: on the cases with hidden tests, the false-accept figures with
their intervals (the case is the unit, as in bench.ablation.cases); on the other cases, counts only, never a rate.
`by_repo` is the same count with the repository as the unit: two cases of one repository are not independent either.

No model, Docker or network.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from ddra.bench.ablation.cases import Attempt, CaseLevel, case_level
from ddra.bench.real.manifest import load_manifest
from ddra.bench.stats import wilson


def hidden_tests(suite_dir: Path) -> dict[str, bool]:
    """task_id -> True if the case has hidden tests, False if it is graded by its visible tests only."""
    out: dict[str, bool] = {}
    for entry in load_manifest(suite_dir).cases:
        if entry.hidden_tests is None:
            raise ValueError(f"{suite_dir / 'manifest.json'}: {entry.task_id} does not record hidden_tests")
        out[entry.task_id] = entry.hidden_tests
    return out


def repo_of(case_id: str) -> str:
    """'jo-sm__stylelint_d__185' -> 'jo-sm/stylelint_d'; a mined case's prefix is dropped. An id of another shape
    stands for itself."""
    found = re.fullmatch(r"(?:mined__)?(.+?)__(.+)__\d+", case_id)
    return f"{found[1]}/{found[2]}" if found else case_id


@dataclass(frozen=True)
class Graded:
    """One attempt: its case, its label (bench.ablation.items: correct, incorrect, no_patch) and whether the gates
    under study accepted it."""

    case_id: str
    label: str
    accepted: bool
    agent_unfinished: bool = False  # the agent did not finish (agent_done fired)


@dataclass(frozen=True)
class Count:
    k: int
    n: int
    low: float  # Wilson 95%
    high: float


def count(k: int, n: int) -> Count:
    low, high = wilson(k, n)
    return Count(k, n, low, high)


@dataclass(frozen=True)
class Split:
    cases: int  # cases with hidden tests
    graded: CaseLevel  # on those cases: false accepts among accepted, per case, case-level bootstrap
    by_repo: CaseLevel  # the same attempts with the repository as the unit: its `cases` are repositories
    correct_rejected: Count  # on those cases
    correct_rejected_unfinished: int  # of them, the agent did not finish
    incorrect_accepted: Count  # on those cases
    visible_only_cases: int  # cases graded by the visible tests only
    visible_only_patches: int
    visible_only_accepted: int  # a wrong one cannot be seen there, so no rate is given


def _patch(a: Graded) -> bool:
    return a.label in ("correct", "incorrect")


def split(attempts: Iterable[Graded], hidden: dict[str, bool]) -> Split:
    rows = list(attempts)
    if unknown := sorted({a.case_id for a in rows} - set(hidden)):
        raise ValueError(f"no hidden_tests entry for {', '.join(unknown)}")
    on = [a for a in rows if hidden[a.case_id]]
    off = [a for a in rows if not hidden[a.case_id]]
    if not on:
        raise ValueError("no attempt on a case with hidden tests")
    correct = [a for a in on if a.label == "correct"]
    incorrect = [a for a in on if a.label == "incorrect"]
    rejected = [a for a in correct if not a.accepted]
    attempts_on = [Attempt(a.case_id, _patch(a) and a.accepted, a.label == "incorrect") for a in on]
    return Split(
        cases=len({a.case_id for a in on}),
        graded=case_level(attempts_on),
        by_repo=case_level(replace(a, case_id=repo_of(a.case_id)) for a in attempts_on),
        correct_rejected=count(len(rejected), len(correct)),
        correct_rejected_unfinished=sum(1 for a in rejected if a.agent_unfinished),
        incorrect_accepted=count(sum(1 for a in incorrect if a.accepted), len(incorrect)),
        visible_only_cases=len({a.case_id for a in off}),
        visible_only_patches=sum(1 for a in off if _patch(a)),
        visible_only_accepted=sum(1 for a in off if _patch(a) and a.accepted),
    )
