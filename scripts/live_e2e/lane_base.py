"""Each lane's base: its Dependabot PR and the head Dependabot left there, read once when the matrix starts.

Close and reopen (the trigger) do not reset the PR's branch. So before each scenario the owner forces the branch
back to this head: every scenario starts on Dependabot's commits alone, never on what an earlier scenario pushed.
At the end of the matrix each lane's branch is forced back to it once more. The head is taken only when every
commit on the PR is by dependabot[bot]; otherwise the lane is not used.
"""

from dataclasses import dataclass

from ddra.core.config import Settings
from scripts.live_bc import reads
from scripts.live_e2e import cited, waits
from scripts.live_e2e.lanes import Lane
from scripts.live_e2e.owner import reset_ref_argv

FIND_S = 120.0  # the lane's PR exists before the matrix starts; no long wait for it


@dataclass(frozen=True)
class Base:
    repo: str
    pr: int
    branch: str
    head: str


def read(cfg: Settings, lane: Lane) -> tuple[Base | None, str]:
    """(the lane's base, "") or (None, why the lane cannot be used)."""
    pr = waits.find_pr(cfg, lane.repo, lane.title_has, timeout=FIND_S)
    if pr is None:
        return None, f"no open Dependabot PR with {lane.title_has!r} on {lane.repo}"
    if why := cited.refusal(lane.repo, pr):
        return None, why
    gh = reads.client(cfg, lane.repo)
    pull, commits = reads.pull(gh, lane.repo, pr), reads.commits(gh, lane.repo, pr)
    others = sorted({str(c["author"]) for c in commits} - waits.BOTS)
    if others:
        fix = "reset the branch to Dependabot's commit, or comment `@dependabot recreate`, then start again"
        return None, f"{lane.repo}#{pr} holds commits by {', '.join(others)} at the start: {fix}"
    return Base(lane.repo, pr, str(pull["branch"]), str(pull["head_sha"])), ""


def fix_command(base: Base) -> str:
    return " ".join(reset_ref_argv(base.repo, base.branch, base.head))
