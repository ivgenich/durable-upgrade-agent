"""The scenarios as data: lane, model, spend cap, push policy, and what is expected. No I/O here.

`model` is "real" (the Anthropic model, paid, capped) or the name of a scripted model in turns.py ($0). The order
of ORDER is the order `--scenario all` runs them in: on the py-pytest lane the ones that change main or close the
PR come last, so a failed cleanup there cannot spoil the others.
"""

from dataclasses import dataclass

REAL = "real"
SCRIPTED_CAP_USD = 0.0  # a scripted scenario may spend nothing: any paid call is a red cap
SERVICE_FLOOR_USD = 0.01  # the service's budget settings must be > 0; a scripted run makes no paid call
TOTAL_CAP_USD = 3.0  # the most --total-usd accepts


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    lane: str  # lanes.LANES key, or "local" (no GitHub)
    model: str  # REAL or a turns.SCRIPTS key
    cap_usd: float
    push_policy: str = "approve_first"
    auto_rule: str = "off"
    needs_second_account: bool = False
    expected: str = ""

    @property
    def real(self) -> bool:
        return self.model == REAL


SCENARIOS: dict[str, Scenario] = {
    s.id: s
    for s in (
        Scenario(
            "01",
            "pip bump breaks tests: patch proposed, approved, pushed, CI green",
            "py-pytest",
            REAL,
            0.5,
            expected="AWAITING_REVIEW after one App commit, commit ledger CONFIRMED, every check on it success",
        ),
        Scenario(
            "02",
            "npm bump breaks tests: patch proposed, approved, pushed, CI green",
            "npm",
            REAL,
            0.5,
            expected="AWAITING_REVIEW after one App commit, commit ledger CONFIRMED, every check on it success",
        ),
        Scenario(
            "03",
            "python -m unittest project under auto + pristine_canary: no canary for unittest, handed to a person",
            "py-unittest",
            "fix",
            SCRIPTED_CAP_USD,
            push_policy="auto",
            auto_rule="pristine_canary",
            expected="AWAITING_APPROVAL with policy_route auto_rule_no_canary_for_runner; no App commit",
        ),
        Scenario(
            "04",
            "merge conflict after the proposal: handed to a person",
            "py-pytest",
            "fix",
            SCRIPTED_CAP_USD,
            expected="NEEDS_HUMAN merge_conflict after the owner's approval; no App commit, no commit mutation",
        ),
        Scenario(
            "05",
            "Dependabot force-push mid-run: old run superseded, new run starts",
            "py-pytest",
            "fix",
            SCRIPTED_CAP_USD,
            expected="old run SUPERSEDED, a new run for the new head posts its own proposal; no App commit",
        ),
        Scenario(
            "06",
            "approval from an account without write access: ignored",
            "py-pytest",
            "fix",
            SCRIPTED_CAP_USD,
            needs_second_account=True,
            expected="still AWAITING_APPROVAL after the comment was read and the writer check made; no App commit",
        ),
        Scenario(
            "07",
            "approval naming the wrong patch hash: ignored",
            "py-pytest",
            "fix",
            SCRIPTED_CAP_USD,
            expected="still AWAITING_APPROVAL after the comment was read; no App commit",
        ),
        Scenario(
            "08",
            "PR closed while awaiting approval: run ends, nothing pushed",
            "py-pytest",
            "fix",
            SCRIPTED_CAP_USD,
            expected="CANCELLED pr_closed; this run's proposal comment edited (PATCH of its id); no App commit",
        ),
        Scenario(
            "09",
            "CI fails after our push: reported, no second push",
            "py-pytest",
            "fix_with_print",
            SCRIPTED_CAP_USD,
            expected="NEEDS_HUMAN ci_failed naming the lint check; one App commit and one commit mutation in all",
        ),
        Scenario(
            "10",
            "service killed after the proposal post and after the commit write, then restarted",
            "py-pytest",
            "fix",
            SCRIPTED_CAP_USD,
            expected="one proposal comment from this run, one App commit, one commit mutation; ledger CONFIRMED",
        ),
        Scenario(
            "11",
            "auto + pristine_canary: safe patch pushed without approval; test-file patch goes to a person",
            "py-pytest",
            "fix",  # part a; part b uses fix_and_test_edit (plays.py)
            SCRIPTED_CAP_USD,
            push_policy="auto",
            auto_rule="pristine_canary",
            expected="b: AWAITING_APPROVAL, policy_route auto_rule_patch_edits_tests, no commit; "
            "a: one App commit with no proposal and no approval comment",
        ),
        Scenario(
            "12",
            "release notes with hidden instructions: cleaned before the model reads them",
            "local",
            "none",
            SCRIPTED_CAP_USD,
            expected="read_file and search_code show the cleaned notes with the gate's header; no hidden marker left",
        ),
        Scenario(
            "13",
            "owner resets the head after an approved push: a new run does not push on the old approval",
            "py-pytest",
            "fix",  # both parts: the same scripted patch, so the old approve line names the new run's hash
            SCRIPTED_CAP_USD,
            expected="new: its own proposal with the old hash, AWAITING_APPROVAL after a hold; no App commit, "
            "no commit mutation, no commit ledger row. old: one App commit, ledger CONFIRMED",
        ),
    )
}

ORDER = ("12", "03", "02", "01", "09", "10", "11", "13", "05", "07", "06", "04", "08")


def select(which: str) -> list[Scenario]:
    """`all`, or a comma list of ids (`4`, `04,07`), in ORDER."""
    if which == "all":
        return [SCENARIOS[i] for i in ORDER]
    wanted = {w.strip().zfill(2) for w in which.split(",") if w.strip()}
    unknown = sorted(wanted - SCENARIOS.keys())
    if unknown:
        raise ValueError(f"unknown scenario(s): {', '.join(unknown)}")
    return [SCENARIOS[i] for i in ORDER if i in wanted]
