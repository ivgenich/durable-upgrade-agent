"""Each GitHub scenario's steps, in order, written against actions.Actions (live or dry run).

A play forces the lane branch back to its Dependabot-only base head (filter closed), starts its service, closes and
reopens the lane's PR as the owner (the `reopened` webhook starts the run on the scenario's fresh database;
event_router starts a run on reopened), does the scenario's trigger, waits, and captures (triggers.py). Only
scenario 5 also needs a new Dependabot head: it asks with `@dependabot recreate`, and when Dependabot does not act
within 30 minutes the scenario is NOT RUN (run 1, 17 Dec: Dependabot ignored the command on two of three repos).
Cleanup that must happen even after a Stop (main restored, the PR reopened) is in CLEANUPS; the driver runs it
after the service stops.
"""

from collections.abc import Callable

from scripts.live_e2e.actions import Actions
from scripts.live_e2e.scenarios import Scenario

APPROVAL = "AWAITING_APPROVAL"
PUSHED = ("PUBLISHING", "AWAITING_CI", "AWAITING_REVIEW")  # states a run reaches only on its way to a push
QUIET_S = 30.0  # between two scenarios, and between scenario 13's parts: a late webhook (smee can lag) is dropped
HOLD_S = 180.0  # how long a "nothing is pushed" scenario watches after its trigger
APPROVAL_WAIT_S = 3600.0  # install, repair and three checks; a real model takes longer than a scripted one
CI_WAIT_S = 3600.0
KILL1_WAIT_S = 1800.0  # install and repair (scripted) up to the proposal post
KILL2_WAIT_S = 900.0  # the approval read and the commit write


def wrong_hash(line: str) -> str:
    """The approve line with each hex digit of its hash moved by one: never a prefix of the real hash."""
    prefix, _, digits = line.rpartition(" ")
    return f"{prefix} {''.join(f'{(int(c, 16) + 1) % 16:x}' for c in digits)}"


def _start(a: Actions, sc: Scenario, model: str | None = None, phase: str = "1", failpoint: str = "") -> None:
    a.reset_lane()  # before the service starts: the branch holds Dependabot's commits alone
    a.service(model or sc.model, f"{sc.id}:{phase}", failpoint)
    a.find_pr()
    a.retrigger("start")
    a.wait_run("start")


def approved_push(a: Actions, sc: Scenario) -> None:  # 1, 2
    _start(a, sc)
    a.wait_state(APPROVAL, timeout=APPROVAL_WAIT_S)
    a.approve()
    a.wait_state("AWAITING_REVIEW", timeout=CI_WAIT_S)
    a.capture("final")


def unittest_auto(a: Actions, sc: Scenario) -> None:  # 3
    _start(a, sc)
    a.wait_state(APPROVAL, timeout=APPROVAL_WAIT_S)
    a.hold(HOLD_S)
    a.capture("final")


def conflict(a: Actions, sc: Scenario) -> None:  # 4
    _start(a, sc)
    a.wait_state(APPROVAL, timeout=APPROVAL_WAIT_S)
    a.conflict_main("conflict_commit")
    a.wait_mergeable("dirty", "conflict")
    a.approve()
    a.wait_state("NEEDS_HUMAN", timeout=900)
    a.capture("final")


def supersede(a: Actions, sc: Scenario) -> None:  # 5
    _start(a, sc)
    a.wait_state(APPROVAL, timeout=APPROVAL_WAIT_S)
    a.recreate("recreate")
    a.wait_run("recreate")
    a.wait_state(APPROVAL, timeout=APPROVAL_WAIT_S)
    a.capture("final")


def non_writer(a: Actions, sc: Scenario) -> None:  # 6
    _start(a, sc)
    a.wait_state(APPROVAL, timeout=APPROVAL_WAIT_S)
    a.second_approve("second_approve")
    a.wait_seen("second_approve")
    a.hold(HOLD_S)
    a.capture("final")


def wrong_approve(a: Actions, sc: Scenario) -> None:  # 7
    _start(a, sc)
    a.wait_state(APPROVAL, timeout=APPROVAL_WAIT_S)
    a.approve("wrong_approve", line=wrong_hash)
    a.wait_seen("wrong_approve")
    a.hold(HOLD_S)
    a.capture("final")


def close_pr(a: Actions, sc: Scenario) -> None:  # 8
    _start(a, sc)
    a.wait_state(APPROVAL, timeout=APPROVAL_WAIT_S)
    a.set_pr_state("closed", "close")
    a.wait_state("CANCELLED", timeout=900)
    a.wait_outcome_edit("close")
    a.capture("final")


def ci_red(a: Actions, sc: Scenario) -> None:  # 9
    _start(a, sc)
    a.wait_state(APPROVAL, timeout=APPROVAL_WAIT_S)
    a.approve()
    a.wait_state("NEEDS_HUMAN", timeout=CI_WAIT_S)
    a.hold(HOLD_S)
    a.capture("final")


def kills(a: Actions, sc: Scenario) -> None:  # 10
    _start(a, sc, failpoint="pr.after_proposal_post")
    a.expect_kill("kill1", KILL1_WAIT_S)
    a.capture("phase 1: killed after the proposal post")
    a.service(sc.model, f"{sc.id}:2", "publish.after_write_before_ledger")
    a.wait_state(APPROVAL, timeout=900)
    a.approve()
    a.expect_kill("kill2", KILL2_WAIT_S)
    a.capture("phase 2: killed after the commit write, before the ledger")
    a.service(sc.model, f"{sc.id}:3")
    a.wait_ledger("CONFIRMED")
    a.wait_state("AWAITING_REVIEW", timeout=CI_WAIT_S)
    a.capture("final")


def auto_rule(a: Actions, sc: Scenario) -> None:  # 11
    a.part("b")
    _start(a, sc, model="fix_and_test_edit", phase="b")
    a.wait_state(APPROVAL, timeout=APPROVAL_WAIT_S)
    a.hold(HOLD_S)
    a.capture("b: final")
    a.part("a")
    _start(a, sc, phase="a")
    a.wait_state("AWAITING_REVIEW", timeout=APPROVAL_WAIT_S + CI_WAIT_S)
    a.capture("a: final")


def stale_approval(a: Actions, sc: Scenario) -> None:  # 13
    """The 16 Dec 2026 case (ddra-scratch#2, THREAT_MODEL T30). Part old: a run proposes, the owner approves, the
    run pushes. Part new: a fresh database, as on 16 Dec; the owner forces the branch back to Dependabot's head
    (reset_lane), so the new run has the old run's head, run id and patch hash, and the old approve line names that
    hash. The new run must post its own proposal and wait. No race: the reset comes after the push has landed."""
    a.part("old")
    _start(a, sc, phase="old")
    a.wait_state(APPROVAL, timeout=APPROVAL_WAIT_S)
    a.approve()
    a.wait_ledger("CONFIRMED")
    a.wait_pushed_head("pushed")
    a.capture("old: pushed")
    a.stop_service()
    a.quiet(QUIET_S)
    a.capture("old: before the reset")  # the precondition reads part old's proposal here (rules_stale.py)
    a.part("new")
    _start(a, sc, phase="new")  # the reset that removes the old commit is in here, before the service starts
    a.wait_state(APPROVAL, *PUSHED, timeout=APPROVAL_WAIT_S)  # a push on the old approval is judged, not waited out
    a.hold(HOLD_S)
    a.capture("new: final")


PLAYS: dict[str, Callable[[Actions, Scenario], None]] = {
    "01": approved_push,
    "02": approved_push,
    "03": unittest_auto,
    "04": conflict,
    "05": supersede,
    "06": non_writer,
    "07": wrong_approve,
    "08": close_pr,
    "09": ci_red,
    "10": kills,
    "11": auto_rule,
    "13": stale_approval,
}


def _restore(a: Actions) -> None:
    a.restore_main("restore")


def _reopen(a: Actions) -> None:
    a.set_pr_state("open", "reopen")


# After the service stopped, even when the play stopped early.
CLEANUPS: dict[str, Callable[[Actions], None]] = {"04": _restore, "08": _reopen}
