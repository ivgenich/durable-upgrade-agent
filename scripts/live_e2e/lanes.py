"""Lanes: a scratch repo plus the one Dependabot PR the matrix works on there.

A scenario never makes its own PR: ddra works only on update-bot PRs (github/event_router.refusal). It resets the
lane's PR with `@dependabot recreate`, which makes Dependabot force-push a fresh commit; the `synchronize` webhook
then starts the scenario's run on a fresh database. The webhook filter passes only events of the lane's branch, so
other PRs on the same repo never start a run.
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
    base: Path | None = None  # files of the base commit, for a repo the matrix sets up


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
        repo="ivgenich/ddra-scratch-python",
        title_has="Bump click from 7.1.2",
        branch_has="dependabot/pip/config/click-",
        ecosystem="pip",
        exists=True,
    ),
    "npm": Lane(
        name="npm",
        repo="ivgenich/ddra-scratch",
        title_has="Bump js-yaml from 3.14.1",
        branch_has="dependabot/npm_and_yarn/js-yaml-",
        ecosystem="npm",
        exists=True,
    ),
}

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
