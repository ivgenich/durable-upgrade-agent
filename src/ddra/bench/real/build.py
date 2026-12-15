"""Build a RealCase on disk from a DepBench task: fetch the pinned commit, then lay it out like a synthetic case.

<work dir>/real/<task_id>/
  src/            the upstream git checkout (depth 1, hardened fetch); reset after every step
  case/repo/      base + bump = "head", the npm or yarn v1 project only (what the agent sees and edits)
  case/hidden/    files the hidden test patch adds or changes, as they are after base + bump + test patch
  case/stamp.json the inputs this case was built from; a rebuild is skipped when they match
The human fix becomes `reference` ({path: full new content}), so the scripted reference agent works unchanged.
"""

import hashlib
import json
import shutil
from pathlib import Path

from ddra.bench.real import git_fetch
from ddra.bench.real.case import RealCase, sandbox_command
from ddra.bench.real.depbench import SUPPORTED_MANAGERS, DepbenchTask
from ddra.bench.real.diffs import touched
from ddra.bench.real.scope import problems, strip
from ddra.core.paths import work_dir
from ddra.security.lockfile_kind import detect_dir

STAMP = "stamp.json"


class OutOfScopeError(ValueError):
    """The task builds, but our pipeline cannot take it as a case (reasons in the message)."""


def _inputs(task: DepbenchTask) -> dict[str, str]:
    digest = hashlib.sha256()
    for patch in (task.bump_patch, task.fix_patch, task.test_patch):
        digest.update(patch.read_bytes() if patch.is_file() else b"")
        digest.update(b"\0")
    return {"repo": task.repo_url, "sha": task.base_sha, "patches_sha256": digest.hexdigest(), "layout": "1"}


def _read_text(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise OutOfScopeError(f"{path.name}: not a regular file after applying the patch")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise OutOfScopeError(f"{path.name}: not UTF-8 text") from exc


def _reference(task: DepbenchTask, src: Path) -> dict[str, str]:
    git_fetch.reset(src, task.base_sha)
    git_fetch.apply(src, task.bump_patch)
    git_fetch.apply(src, task.fix_patch)
    fixes = touched(task.fix_patch.read_text(encoding="utf-8"))
    if gone := [t.path for t in fixes if t.deleted]:
        raise OutOfScopeError(f"human fix deletes files: {gone}")
    return {strip(t.path, task.project_dir): _read_text(src / t.path) for t in fixes}


def _hidden(task: DepbenchTask, src: Path, dest: Path) -> None:
    git_fetch.reset(src, task.base_sha)
    git_fetch.apply(src, task.bump_patch)
    git_fetch.apply(src, task.test_patch)
    dest.mkdir(parents=True)
    tests = touched(task.test_patch.read_text(encoding="utf-8")) if task.test_patch.is_file() else []
    for t in tests:
        source = src / t.path
        if source.is_symlink() or not source.is_file():
            raise OutOfScopeError(f"hidden test {t.path} is not a regular file")
        target = dest / strip(t.path, task.project_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)


def build(task: DepbenchTask, *, license_id: str = "unknown", root: Path | None = None) -> RealCase:
    """Build (or reuse) the case for `task`. Raises OutOfScopeError, git_fetch.GitError or TaskError."""
    deleted = (
        tuple(t.path for t in touched(task.test_patch.read_text(encoding="utf-8")) if t.deleted)
        if (task.test_patch.is_file())
        else ()
    )
    if reasons := problems(task, deleted_tests=deleted):
        raise OutOfScopeError("; ".join(reasons))
    base = (root or work_dir("real")) / task.task_id
    src, case_dir = base / "src", base / "case"
    stamp = case_dir / STAMP
    inputs = _inputs(task)
    if not (stamp.is_file() and json.loads(stamp.read_text(encoding="utf-8")).get("inputs") == inputs):
        git_fetch.fetch(task.repo_url, task.base_sha, src)
        if case_dir.exists():
            shutil.rmtree(case_dir)
        case_dir.mkdir(parents=True)
        reference = _reference(task, src)
        git_fetch.reset(src, task.base_sha)
        git_fetch.apply(src, task.bump_patch)
        project = src / task.project_dir if task.project_dir else src
        shutil.copytree(project, case_dir / "repo", symlinks=True, ignore=shutil.ignore_patterns(".git"))
        if (detected := detect_dir(case_dir / "repo")).kind not in SUPPORTED_MANAGERS:  # Yarn Berry, both, pnpm
            raise OutOfScopeError(f"lockfile unsupported: {detected.detail or detected.kind}")
        _hidden(task, src, case_dir / "hidden")
        git_fetch.reset(src, task.base_sha)
        stamp.write_text(json.dumps({"inputs": inputs, "reference": reference}, indent=1), encoding="utf-8")
    reference = json.loads(stamp.read_text(encoding="utf-8"))["reference"]
    return RealCase(
        case_id=task.task_id,
        kind="repair",
        expected="patch",
        package=task.package,
        old_version=task.old_version,
        new_version=task.new_version,
        description=f"DepBench {task.task_id}: {task.package} {task.old_version} -> {task.new_version}",
        trap="",
        root=case_dir,
        reference=reference,
        shallow=None,
        image=task.image,
        test_cmd=sandbox_command(task),
        repo_url=task.repo_url,
        base_sha=task.base_sha,
        project_dir=task.project_dir,
        license=license_id,
        fix_patch_sha256=hashlib.sha256(task.fix_patch.read_bytes()).hexdigest(),
    )
