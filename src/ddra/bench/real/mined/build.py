"""Build a RealCase from a mined manifest entry: fetch three commits, check the diffs, lay out the case.

<work dir>/real/<task_id>/
  src/            hardened git checkout holding the parent, bump and fix commits (depth 1 each); reset after use
  case/repo/      the bump commit (the bot's head), npm or yarn v1 project only: what the agent sees and edits
  case/hidden/    the test files the human fix changed, as they are at the fix commit
  case/stamp.json the inputs this case was built from, and the reference (source files the fix changed, at fix)
Nothing from the repository runs here: git only.
"""

import json
import shutil
from pathlib import Path

from ddra.bench.real import git_fetch
from ddra.bench.real.build import STAMP, OutOfScopeError
from ddra.bench.real.case import RealCase
from ddra.bench.real.depbench import SUPPORTED_MANAGERS
from ddra.bench.real.manifest import Entry
from ddra.bench.real.mined.files import Changed, split_fix
from ddra.bench.real.mined.repo_screen import LOCKS
from ddra.core.paths import work_dir
from ddra.security.lockfile_kind import detect_dir

_STATUS = {"A": "added", "M": "modified", "D": "removed", "T": "typechange"}


def fetch_commits(url: str, shas: list[str], dest: Path) -> None:
    """`dest` holds every commit in `shas` (each fetched at depth 1). Reused when already there."""
    if (dest / ".git").is_dir():
        try:
            for sha in shas:
                git_fetch.git("cat-file", "-e", f"{sha}^{{commit}}", cwd=dest)
        except git_fetch.GitError:
            pass
        else:
            return
    git_fetch.fetch(url, shas[0], dest)
    git_fetch.git("fetch", "-q", "--depth", "1", "--no-tags", "--no-recurse-submodules", "origin", *shas[1:],
                  cwd=dest, timeout_s=git_fetch.FETCH_TIMEOUT_S)  # fmt: skip
    for sha in shas:
        git_fetch.git("cat-file", "-e", f"{sha}^{{commit}}", cwd=dest)


def diff_status(src: Path, old: str, new: str) -> list[Changed]:
    out = git_fetch.git("diff", "--name-status", "--no-renames", "-z", old, new, cwd=src)
    fields = [f for f in out.split("\0") if f]
    return [Changed(path, _STATUS.get(code[:1], code)) for code, path in zip(fields[::2], fields[1::2], strict=True)]


def is_manifest(path: str) -> bool:
    return path.rsplit("/", 1)[-1] == "package.json"


def bump_problems(changed: list[Changed], entry: Entry) -> list[str]:
    """The bot's diff (parent -> bump) must change the project's lockfile and package.json files inside the project
    (a workspace bump changes several), nothing else."""
    prefix = f"{entry.project_dir}/" if entry.project_dir else ""
    lock = next(name for name, kind in LOCKS.items() if kind == entry.package_manager)
    paths = {c.path for c in changed}
    other = sorted(p for p in paths - {f"{prefix}{lock}"} if not (p.startswith(prefix) and is_manifest(p)))
    out = [f"bump changes {other[:5]} besides package.json files and the lockfile"] if other else []
    if f"{prefix}{lock}" not in paths:
        out.append(f"bump does not change {prefix}{lock}")
    return out


def _inputs(entry: Entry) -> dict[str, str]:
    keys = ("repo_url", "parent_sha", "bump_sha", "fix_sha", "project_dir", "package_manager")
    return {k: str(getattr(entry, k)) for k in keys} | {"layout": "mined-1"}


def _copy(src: Path, rel_paths: tuple[str, ...], project: Path, dest: Path) -> None:
    for rel in rel_paths:
        source = project / rel
        if source.is_symlink() or not source.is_file():
            raise OutOfScopeError(f"{rel} is not a regular file at the fix commit")
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest / rel)


def _layout(entry: Entry, src: Path, case_dir: Path) -> dict[str, str]:
    """Write repo/ and hidden/, return the reference. Raises OutOfScopeError."""
    if problems := bump_problems(diff_status(src, entry.parent_sha, entry.bump_sha), entry):
        raise OutOfScopeError("; ".join(problems))
    split = split_fix(diff_status(src, entry.bump_sha, entry.fix_sha), entry.project_dir)
    if split.problems:
        raise OutOfScopeError("; ".join(split.problems))
    project = src / entry.project_dir if entry.project_dir else src
    git_fetch.reset(src, entry.fix_sha)
    _copy(src, split.tests, project, case_dir / "hidden")
    (case_dir / "hidden").mkdir(exist_ok=True)
    reference = {}
    for rel in split.source:
        _copy(src, (rel,), project, case_dir / "ref")
        try:
            reference[rel] = (case_dir / "ref" / rel).read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise OutOfScopeError(f"{rel}: not UTF-8 text") from exc
    shutil.rmtree(case_dir / "ref", ignore_errors=True)
    git_fetch.reset(src, entry.bump_sha)
    shutil.copytree(project, case_dir / "repo", symlinks=True, ignore=shutil.ignore_patterns(".git"))
    if (detected := detect_dir(case_dir / "repo")).kind not in SUPPORTED_MANAGERS:
        raise OutOfScopeError(f"lockfile unsupported: {detected.detail or detected.kind}")
    if detected.kind != entry.package_manager:
        raise OutOfScopeError(f"lockfile is {detected.kind}, manifest says {entry.package_manager}")
    return reference


def build_mined(entry: Entry, *, root: Path | None = None) -> RealCase:
    """Build (or reuse) a mined case. Raises OutOfScopeError or git_fetch.GitError."""
    base = (root or work_dir("real")) / entry.task_id
    src, case_dir = base / "src", base / "case"
    stamp = case_dir / STAMP
    inputs = _inputs(entry)
    if not (stamp.is_file() and json.loads(stamp.read_text(encoding="utf-8")).get("inputs") == inputs):
        fetch_commits(entry.repo_url, [entry.fix_sha, entry.bump_sha, entry.parent_sha], src)
        if case_dir.exists():
            shutil.rmtree(case_dir)
        case_dir.mkdir(parents=True)
        try:
            reference = _layout(entry, src, case_dir)
        except OutOfScopeError:
            shutil.rmtree(case_dir, ignore_errors=True)
            raise
        finally:
            git_fetch.reset(src, entry.bump_sha)
        stamp.write_text(json.dumps({"inputs": inputs, "reference": reference}, indent=1), encoding="utf-8")
    reference = json.loads(stamp.read_text(encoding="utf-8"))["reference"]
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
        image=entry.image,
        test_cmd=entry.test_cmd,
        repo_url=entry.repo_url,
        base_sha=entry.parent_sha,
        project_dir=entry.project_dir,
        license=entry.license,
        fix_sha=entry.fix_sha,
    )
