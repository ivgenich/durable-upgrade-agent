"""`driver setup-base --lane py-pytest`: push the lane's base files to its new repo's main, as one commit.

For a repo the owner has just created (empty, or with only a README). The commands run with the owner's own git
credentials; `--dry-run` prints them and runs nothing. After the push, Dependabot reads .github/dependabot.yml and
opens the lane's PR (usually within minutes; `driver run` waits for it).
"""

import shutil
import subprocess
from pathlib import Path

from scripts.live_e2e.lanes import LANES

MESSAGE = "e2e matrix base: click 7.1.2 pinned, pytest tests that break on click 8.1+"


def commands(lane_name: str, work: Path) -> list[list[str]]:
    lane = LANES[lane_name]
    if lane.base is None:
        raise SystemExit(f"lane {lane_name} uses an existing repo with its own base; nothing to set up")
    clone = work / lane.repo.replace("/", "_")
    return [
        ["git", "clone", f"https://github.com/{lane.repo}.git", str(clone)],
        ["cp", "-R", f"{lane.base}/.", str(clone)],
        ["git", "-C", str(clone), "add", "."],
        ["git", "-C", str(clone), "commit", "-m", MESSAGE],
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
        subprocess.run(argv, check=True)
    return 0
