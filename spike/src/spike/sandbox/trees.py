"""Build source trees on the host with git only (clone, worktree, apply). No repo code runs here."""

import shutil
import subprocess
from pathlib import Path

from spike.common.paths import WORK_DIR
from spike.sandbox.task import Task


def _git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def _apply(tree: Path, patch: Path) -> None:
    if patch.exists() and patch.stat().st_size:
        _git("apply", "--whitespace=nowarn", str(patch), cwd=tree)


def _base_clone(task: Task) -> Path:
    base = WORK_DIR / task.name / "base"
    if not base.exists():
        base.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "-q", "--no-checkout", task.repo_url, str(base)], check=True)
        _git("-c", "advice.detachedHead=false", "checkout", "-q", task.base_sha, cwd=base)
    return base


def build(task: Task, variant: str) -> Path:
    """agent = base + bump (what the agent sees); head = agent + hidden tests; fixed = head + human fix."""
    base = _base_clone(task)
    tree = WORK_DIR / task.name / variant
    if tree.exists():
        shutil.rmtree(tree)
    _git("worktree", "prune", cwd=base)
    _git("worktree", "add", "-f", "--detach", str(tree), task.base_sha, cwd=base)
    _apply(tree, task.bump_patch)
    if variant == "fixed":
        _apply(tree, task.fix_patch)
    if variant != "agent":
        _apply(tree, task.test_patch)
    return tree
