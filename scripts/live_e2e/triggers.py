"""How a scenario gets its run: the lane branch reset to its base, the PR closed and reopened, Dependabot asked
for a new head (scenario 5 only), and the wait for the run row. Used by live_actions.LiveActions.

What is NOT RUN and what is FAIL:
- NOT RUN: the trigger itself did not happen (the lane is not usable, the branch could not be reset, the PR could
  not be closed and reopened, Dependabot did not act), or the trigger's webhook never reached the service.
- FAIL (a Stop): the delivery reached the service and no run started; Dependabot made a new head and no run
  started for it (scenario 5: the successor logic is ddra's); the run row has no instance id.
Operator check, 17 Dec 08:18Z (not matrix evidence): `gh pr close` then `gh pr reopen` on
ivgenich/ddra-scratch-unittest#1 reopened at once on the same head, the branch stayed, CI ran again, and
Dependabot commented that it would not notify about that release again.
"""

import time
from typing import TYPE_CHECKING

from scripts.live_bc.evidence import status
from scripts.live_e2e import dbreads, lane_base, leftovers, waits
from scripts.live_e2e.actions import NotRun, Stop
from scripts.live_e2e.hook_filter import Allow
from scripts.live_e2e.scrub import scrub

if TYPE_CHECKING:
    from scripts.live_e2e.live_actions import LiveActions

RESET_QUIET_S = 15.0  # the reset's own synchronize webhook passes the closed filter in this time
RUN_WAIT_S = 900.0
REOPEN_WAIT_S = 120.0


def _loud(act: LiveActions, note: str) -> None:
    act.record.setdefault("not_cleaned", []).append(note)
    leftovers.say(note)


def reset_lane(act: LiveActions) -> None:
    """With the filter closed, force the lane branch back to its base head if it moved; then open the filter."""
    act.hooks.allow = Allow()
    base = act.base
    if base is None:
        raise NotRun(act.base_why or "the lane has no base head")
    now = waits.head(act.cfg, base.repo, base.pr)
    if now != base.head:
        try:
            act.owner.reset_ref(base.repo, base.branch, base.head)
        except Exception as e:
            _loud(act, leftovers.line(f"{base.repo} {base.branch} is not at its base", lane_base.fix_command(base)))
            raise NotRun(f"the lane branch could not be reset: {scrub(str(e))[:200]}") from e
        if waits.pr_head(act.cfg, base.repo, base.pr, base.head, timeout=300) != base.head:
            raise NotRun(f"GitHub did not show #{base.pr} at the base head within 300 s after the reset")
        time.sleep(RESET_QUIET_S)
    act._event("reset", base_head=base.head, was=now, reset=now != base.head)
    act._pr = base.pr
    act.hooks.allow = Allow(repo=base.repo, branch_has=act.lane.branch_has, prs={base.pr})


def retrigger(act: LiveActions, event: str) -> str:
    """Close the PR and reopen it at once, as one guarded block: whatever happens after the close (Ctrl-C too),
    the reopen is tried, and a PR left closed is a loud NOT CLEANED line."""
    repo, pr = act.lane.repo, act._pr
    if waits.runs_now(act._url, repo, pr):
        raise NotRun("a run existed before the trigger (a stray webhook); the scenario did not start cleanly")
    commits = waits.commits(act.cfg, repo, pr)
    head = waits.head(act.cfg, repo, pr)
    others = sorted({str(c["author"]) for c in commits} - waits.BOTS)
    if others or (act.base is not None and head != act.base.head):
        raise NotRun(f"#{pr} is not at its Dependabot-only base head (commits by {others or 'dependabot only'})")
    act.owner.set_state(repo, pr, "closed")
    closed_ts = round(time.time(), 3)
    state: str | None = None
    try:
        act.owner.set_state(repo, pr, "open")
        state = waits.pr_state(act.cfg, repo, pr, "open", timeout=REOPEN_WAIT_S)
    except BaseException as e:
        state = _reopen_again(act)
        if state != "open":
            _loud(act, leftovers.closed_pr(repo, pr))
        if isinstance(e, Exception):
            raise NotRun(f"the PR was closed but the reopen failed: {scrub(str(e))[:200]}") from e
        raise
    act._event(event, head=head, closed_ts=closed_ts, state=state, commits_at_start=[c["sha"] for c in commits])
    if state != "open":
        _loud(act, leftovers.closed_pr(repo, pr))
        raise NotRun(f"GitHub did not show the PR open again within {REOPEN_WAIT_S:g} s after the reopen")
    return head


def _reopen_again(act: LiveActions) -> str | None:
    try:
        act.owner.set_state(act.lane.repo, act._pr, "open")
        return waits.pr_state(act.cfg, act.lane.repo, act._pr, "open", timeout=30)
    except Exception:
        return None


def recreate(act: LiveActions, event: str) -> str:
    """Scenario 5: ask Dependabot for a new head while the run waits."""
    old = waits.head(act.cfg, act.lane.repo, act._pr)
    posted = act.owner.comment(act.lane.repo, act._pr, "@dependabot recreate")
    new = waits.fresh_head(act.cfg, act.lane.repo, act._pr, old, timeout=1800)
    act._event(event, old_head=old, head=new, comment_id=posted["comment_id"])
    if new is None:
        raise NotRun(
            "Dependabot did not act on `@dependabot recreate` within 30 minutes (the close at the trigger made it"
            " ignore this version; whether the reopen undid that is unknown)"
        )
    return new


def wait_run(act: LiveActions, event: str) -> str:
    sent = act._rec["events"][event]
    sha = str(sent["head"])
    run = waits.run_for_head(act._url, act.lane.repo, act._pr, sha, timeout=RUN_WAIT_S)
    if run is None:
        if event == "recreate":  # Dependabot made the head; starting the successor run is ddra's job
            raise Stop(f"Dependabot made a new head {sha[:12]} and no run started for it within 15 minutes")
        after = float(sent.get("closed_ts") or sent.get("ts") or 0)
        seen = dbreads.deliveries(act._url, act.lane.repo, act._pr, ("reopened", "synchronize"), after)
        if seen:
            raise Stop(f"the delivery reached the service ({seen} in the inbox) and no run started for {sha[:12]}")
        raise NotRun(f"the trigger's delivery never reached the service within {RUN_WAIT_S:g} s")
    act._run = str(run["run_id"])
    instance = dbreads.instance(act._url, act._run)
    sent.update(run_id=act._run, instance_id=instance)
    if not instance:
        raise Stop(f"the run row {act._run} has no instance id")
    act._instance = instance
    status(f"s{act.scenario.id}: run {act._run[-12:]} instance {instance[:8]}")
    return act._run
