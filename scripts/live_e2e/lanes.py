"""Lanes: a scratch repo plus the one Dependabot PR the matrix works on there.

A scenario never makes its own PR: ddra works only on update-bot PRs (github/event_router.refusal). Before each
scenario the owner forces the lane's branch back to the Dependabot-only head read when the matrix started
(lane_base.py), then closes and reopens the PR; the `reopened` webhook starts the scenario's run on a fresh
database (triggers.py). The webhook filter passes only events of the lane's repo and branch, so other PRs never
start a run.
"""

from dataclasses import dataclass
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@dataclass(frozen=True)
class Lane:
    name: str
    repo: str
    title_has: str  # in the Dependabot PR's title
    branch_has: str  # in the PR's head branch name: the webhook filter's allowlist
    ecosystem: str
    exists: bool  # False: the owner must create the repo and push the base (driver setup-base)
    base: Path | None = None  # files of the base commit (driver setup-base)


LANES: dict[str, Lane] = {
    "py-pytest": Lane(
        name="py-pytest",
        repo="ivgenich/ddra-scratch-pytest",
        title_has="Bump click from 7.1.2",
        branch_has="dependabot/pip/config/click-",
        ecosystem="pip",
        exists=False,
        base=FIXTURES / "py-pytest",
    ),
    "py-unittest": Lane(
        name="py-unittest",
        repo="ivgenich/ddra-scratch-unittest",
        title_has="Bump click from 7.1.2",
        branch_has="dependabot/pip/config/click-",
        ecosystem="pip",
        exists=False,
        base=FIXTURES / "py-unittest",
    ),
    "npm": Lane(
        name="npm",
        repo="ivgenich/ddra-scratch-npm",
        title_has="Bump js-yaml from 3.14.1",
        branch_has="dependabot/npm_and_yarn/js-yaml-",
        ecosystem="npm",
        exists=False,
        base=FIXTURES / "npm",
    ),
}

# The only repos the matrix may act on: the three scratch repos made for it. The PRs of the older scratch repos
# are cited as evidence (README, docs/, results/live/) and must stay as they are; a real project never is a lane.
ALLOWED_REPOS = frozenset(lane.repo for lane in LANES.values())
FORBIDDEN_REPOS = frozenset({"ivgenich/coach-mcp-for-garmin", "ivgenich/ddra-scratch", "ivgenich/ddra-scratch-python"})


def repo_refusal(repo: str) -> str | None:
    """Why the matrix may not act on `repo`, or None."""
    if repo in FORBIDDEN_REPOS:
        return f"{repo} is never a lane (a real project, or PRs cited as evidence)"
    if repo not in ALLOWED_REPOS:
        return f"{repo} is not one of the matrix's scratch repos ({', '.join(sorted(ALLOWED_REPOS))})"
    return None


# Scenario 4 puts this on main to make the lane's PR conflict (the PR rewrites the same lines), then restores the
# file. Swapping the two hash lines keeps the pin valid for pip.
CONFLICT_PATH = "config/requirements-cli.txt"


def conflicting(original: str) -> str:
    """The requirements file with its two click hash lines swapped: same pin, a change on the lines the PR edits."""
    lines = original.splitlines(keepends=True)
    hashes = [i for i, line in enumerate(lines) if line.lstrip().startswith("--hash=")]
    if len(hashes) != 2:
        raise ValueError(f"expected 2 hash lines in {CONFLICT_PATH}, found {len(hashes)}")
    a, b = hashes
    lines[a], lines[b] = lines[b].rstrip("\\\n").rstrip() + " \\\n", lines[a].rstrip("\\\n").rstrip() + "\n"
    return "".join(lines)
