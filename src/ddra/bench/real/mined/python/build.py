"""Build a RealCase from a mined Python entry: the npm builder's folders (mined/build.py) with the Python rules.

<work dir>/real-python/<task_id>/
  src/           hardened git checkout holding the parent, bump and fix commits; reset after use
  case/repo/     the bump commit: what the agent sees and edits (the project is at the repository root)
  case/base/     the lock and pin files the bump changed, as they were before it (which sdists may be built)
  case/hidden/   the test files the human fix changed, as they are at the fix commit
Nothing from the repository runs here: git only.
"""

import shutil
from pathlib import Path

from ddra.bench.python.mined_entry import MinedEntry
from ddra.bench.real import git_fetch
from ddra.bench.real.build import OutOfScopeError
from ddra.bench.real.case import RealCase
from ddra.bench.real.mined.build import _copy, diff_status, fetch_commits
from ddra.bench.real.mined.files import split_fix
from ddra.bench.real.mined.python.files import RULES, is_manifest
from ddra.ecosystems import dispatch
from ddra.ecosystems.python.layout import Layout


def _bump_files(entry: MinedEntry, src: Path) -> tuple[str, ...]:
    changed = diff_status(src, entry.parent_sha, entry.bump_sha)
    if other := [c.path for c in changed if not is_manifest(c.path.rsplit("/", 1)[-1])]:
        raise OutOfScopeError(f"bump changes {other[:5]} besides manifests and locks")
    return tuple(c.path for c in changed if c.status == "modified")


def _reference(src: Path, paths: tuple[str, ...]) -> dict[str, str]:
    out = {}
    for rel in paths:
        if not git_fetch.is_regular(src, rel):
            raise OutOfScopeError(f"{rel} is not a regular file at the fix commit")
        try:
            out[rel] = (src / rel).read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise OutOfScopeError(f"{rel}: not UTF-8 text") from exc
    return out


def build(entry: MinedEntry, root: Path) -> RealCase:
    """Build the case under root/<task_id>. Raises OutOfScopeError or git_fetch.GitError."""
    src, case_dir = root / entry.task_id / "src", root / entry.task_id / "case"
    fetch_commits(entry.repo_url, [entry.fix_sha, entry.bump_sha, entry.parent_sha], src)
    bumped = _bump_files(entry, src)
    split = split_fix(diff_status(src, entry.bump_sha, entry.fix_sha), "", RULES)
    if split.problems:
        raise OutOfScopeError("; ".join(split.problems))
    if case_dir.exists():
        shutil.rmtree(case_dir)
    (case_dir / "hidden").mkdir(parents=True)
    git_fetch.reset(src, entry.fix_sha)
    _copy(src, split.tests, src, case_dir / "hidden")
    reference = _reference(src, split.source)
    git_fetch.reset(src, entry.parent_sha)
    _copy(src, bumped, src, case_dir / "base")
    git_fetch.reset(src, entry.bump_sha)
    shutil.copytree(src, case_dir / "repo", symlinks=True, ignore=shutil.ignore_patterns(".git"))
    layout = dispatch.classify_dir(case_dir / "repo")
    if not isinstance(layout, Layout):
        raise OutOfScopeError(f"layout: {layout}")
    if layout.kind != entry.lock or entry.python not in ("", layout.python):
        raise OutOfScopeError(f"layout is {layout.kind} {layout.python}, manifest says {entry.lock} {entry.python}")
    return RealCase(
        case_id=entry.task_id,
        kind="repair",
        expected="patch",
        package=entry.package,
        old_version=entry.old_version,
        new_version=entry.new_version,
        description=f"mined {entry.repo_url}/pull/{entry.pr}: {entry.package} {entry.old_version} -> "
        f"{entry.new_version}",
        trap="",
        root=case_dir,
        reference=reference,
        shallow=None,
        image=f"python:{layout.python}",  # informational: the sandbox builds its own pinned image
        test_cmd=dispatch.test_cmd(layout.kind, layout),
        repo_url=entry.repo_url,
        base_sha=entry.parent_sha,
        project_dir="",
        license=entry.license,
        fix_sha=entry.fix_sha,
        platform=entry.platform,
    )
