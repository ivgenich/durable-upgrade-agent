"""Today's static gates on the same stored patches, read from `results/ablation/today-gates.json`
(`ddra-bench ablate --mode today`, bench.ablation.today). In-sample: the gates were changed after seeing these cases.
`today` counts every finding as a block (as under `auto`); `approve_first` follows the default policy, where the
warn-route findings go to the approver as a warning instead.
"""

from dataclasses import dataclass
from pathlib import Path

from ddra.bench.site.sources import SiteSourceError, read_object

TODAY = "results/ablation/today-gates.json"


@dataclass(frozen=True)
class Rate:
    k: int
    n: int
    low: float
    high: float


@dataclass(frozen=True)
class Side:
    correct_rejected: Rate
    incorrect_accepted: Rate
    fa_among_accepted: Rate
    fa_case_bootstrap: tuple[float, float]
    cases_with_a_false_accept: int
    correct_rejected_why: dict[str, int]  # static_gate, tests, agent_did_not_finish


@dataclass(frozen=True)
class TodayGates:
    file: str
    records: int
    kept_as_recorded: int  # records with no patch body, kept with their recorded gate results
    at_run_time: Side
    today: Side  # every finding blocks, as under auto
    approve_first: Side  # the default policy: the warn-route findings do not block
    warned_wrong: int  # wrong patches that reach the approver under approve_first with a warning
    warned_correct: int
    human_cases: int
    human_before_code: str
    human_before: Rate
    human_today: Rate
    human_approve_first: Rate


def _obj(data: dict[str, object], key: str) -> dict[str, object]:
    value = data.get(key)
    if not isinstance(value, dict):
        raise SiteSourceError(f"{TODAY}: field {key!r} must be an object")
    return value


def _rate(data: dict[str, object], key: str) -> Rate:
    r = _obj(data, key)
    k, n, lo, hi = r.get("k"), r.get("n"), r.get("lo"), r.get("hi")
    if not (isinstance(k, int) and isinstance(n, int) and isinstance(lo, int | float) and isinstance(hi, int | float)):
        raise SiteSourceError(f"{TODAY}: {key} must hold k, n, lo and hi")
    return Rate(k, n, float(lo), float(hi))


def _side(data: dict[str, object]) -> Side:
    boot = data.get("fa_among_accepted_case_bootstrap")
    if not (isinstance(boot, list) and len(boot) == 2 and all(isinstance(x, int | float) for x in boot)):
        raise SiteSourceError(f"{TODAY}: fa_among_accepted_case_bootstrap must be two numbers")
    cases = data.get("cases_with_a_false_accept")
    why = data.get("correct_rejected_why")
    if not isinstance(cases, int):
        raise SiteSourceError(f"{TODAY}: cases_with_a_false_accept must be an integer")
    if not (isinstance(why, dict) and all(isinstance(v, int) for v in why.values())):
        raise SiteSourceError(f"{TODAY}: correct_rejected_why must map reasons to counts")
    return Side(
        _rate(data, "correct_rejected"),
        _rate(data, "incorrect_accepted"),
        _rate(data, "fa_among_accepted"),
        (float(boot[0]), float(boot[1])),
        cases,
        {str(k): int(v) for k, v in why.items()},
    )


def load_today(root: Path) -> TodayGates:
    data = read_object(root, TODAY)
    model, human = _obj(data, "model_patches"), _obj(data, "human_fixes")
    records, cases = model.get("records"), human.get("cases")
    if not isinstance(records, int) or not isinstance(cases, int):
        raise SiteSourceError(f"{TODAY}: model_patches.records and human_fixes.cases must be integers")
    before = _obj(human, "before")
    code = before.get("code")
    if not isinstance(code, str) or not code:
        raise SiteSourceError(f"{TODAY}: human_fixes.before.code must name the gates' commit")
    af = _obj(model, "today_approve_first")
    warned = _obj(af, "reach_approver_with_a_warning")
    wrong, right = warned.get("incorrect"), warned.get("correct")
    if not isinstance(wrong, int) or not isinstance(right, int):
        raise SiteSourceError(f"{TODAY}: reach_approver_with_a_warning must count correct and incorrect patches")
    return TodayGates(
        file=TODAY,
        records=records,
        kept_as_recorded=len(_obj(model, "kept_as_recorded")),
        at_run_time=_side(_obj(model, "at_run_time")),
        today=_side(_obj(model, "today")),
        approve_first=_side(af),
        warned_wrong=wrong,
        warned_correct=right,
        human_cases=cases,
        human_before_code=code,
        human_before=_rate(before, "stopped"),
        human_today=_rate(_obj(human, "today"), "stopped"),
        human_approve_first=_rate(_obj(human, "today_approve_first"), "stopped"),
    )
