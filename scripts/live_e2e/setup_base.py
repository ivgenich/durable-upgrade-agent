"""`driver setup-base --lane <lane>`: push the lane's base files to its new repo's main, as one commit.

For a repo the owner has just created (empty, or with only a README). The commands run with the owner's own git
credentials, in an allowlisted environment (toolenv); `--dry-run` prints them and runs nothing. Only the
matrix's scratch repos can be set up. After the push, Dependabot reads .github/dependabot.yml and
opens the lane's PR (usually within minutes; `driver run` waits for it).
"""

import shutil
import subprocess
from pathlib import Path

from scripts.live_e2e.lanes import LANES, repo_refusal
from scripts.live_e2e.toolenv import tool_env

# The public repos get the owner's public identity, never the machine's global git identity (it may be a work email).
IDENTITY = ("-c", "user.name=ivgenich", "-c", "user.email=5586115+ivgenich@users.noreply.github.com")

MESSAGES = {
    "py-pytest": "e2e matrix base: click 7.1.2 pinned, pytest tests that break on click 8.1+",
    "py-unittest": "e2e matrix base: click 7.1.2 pinned, unittest tests that break on click 8.1+",
    "npm": "e2e matrix base: js-yaml 3.14.1 pinned, node --test tests that break on js-yaml 4+",
}


def commands(lane_name: str, work: Path) -> list[list[str]]:
    lane = LANES[lane_name]
    if lane.base is None:
        raise SystemExit(f"lane {lane_name} has no base files to set up")
    refused = repo_refusal(lane.repo)
    if refused:
        raise SystemExit(refused)
    clone = work / lane.repo.replace("/", "_")
    return [
        ["git", "clone", f"https://github.com/{lane.repo}.git", str(clone)],
        ["cp", "-R", f"{lane.base}/.", str(clone)],
        ["git", "-C", str(clone), "add", "."],
        ["git", "-C", str(clone), *IDENTITY, "commit", "-m", MESSAGES[lane_name]],
        ["git", "-C", str(clone), "push", "origin", "HEAD:main"],
    ]


def run(lane_name: str, work: Path, dry_run: bool) -> int:
    argvs = commands(lane_name, work)
    for argv in argvs:
        print(" ".join(argv))
    if dry_run:
        return 0
    clone = Path(argvs[0][-1])
    if clone.exists():
        shutil.rmtree(clone)
    work.mkdir(parents=True, exist_ok=True)
    for argv in argvs:
        subprocess.run(argv, check=True, env=tool_env(git=True))
    return 0
