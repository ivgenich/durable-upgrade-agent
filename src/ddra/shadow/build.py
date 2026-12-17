"""Build a repairable case from a "case" record: fetch its base and frozen head with git, check the bot's diff, lay out
case/repo/ (the npm or yarn v1 project at head) and an empty case/hidden/ (the hidden tests come only at grading).

<work dir>/shadow/cases/<owner>__<repo>__<pr>__<head12>/src   hardened git checkout (base and head, depth 1)
                                                    /case/repo  what the agent sees and edits
Nothing from the repository runs here: git only. The node image comes from the repo's own hints at head, read
from disk (.nvmrc, .node-version, the CI workflows' node-version, engines.node), as the miner reads them.
"""

import shutil
from pathlib import Path, PurePosixPath

from ddra.bench.real import git_fetch
from ddra.bench.real.build import OutOfScopeError
from ddra.bench.real.case import RealCase
from ddra.bench.real.depbench import SUPPORTED_MANAGERS
from ddra.bench.real.mined import node_image, repo_screen
from ddra.bench.real.mined.build import diff_status, fetch_commits
from ddra.bench.real.mined.entry import TEST_CMD
from ddra.bench.real.mined.files import Changed
from ddra.bench.real.mined.repo_screen import LOCKS
from ddra.bench.real.scope import inside
from ddra.core.paths import work_dir
from ddra.security.lockfile_kind import detect_dir
from ddra.shadow import lock_hosts
from ddra.shadow.ledger import CaseRecord

MAX_WORKFLOWS = 6


def project_dir(changed: list[Changed], ecosystem: str) -> str:
    """The npm project folder of the bot's diff (base -> head). Raises OutOfScopeError unless it changes exactly one
    lockfile of the record's kind plus package.json files inside that project, nothing else."""
    lock_name = next((name for name, kind in LOCKS.items() if kind == ecosystem), None)
    if lock_name is None:
        raise OutOfScopeError(f"ecosystem {ecosystem} is not built here")
    locks = [c.path for c in changed if PurePosixPath(c.path).name in LOCKS]
    if len(locks) != 1 or PurePosixPath(locks[0]).name != lock_name:
        raise OutOfScopeError(f"bump changes {locks[:3]}, not one {lock_name}")
    folder = PurePosixPath(locks[0]).parent.as_posix()
    project = "" if folder == "." else folder
    other = [c.path for c in changed if c.path != locks[0]
             and not (PurePosixPath(c.path).name == "package.json" and inside(c.path, project))]  # fmt: skip
    if other:
        raise OutOfScopeError(f"bump changes more than package.json files and the lockfile: {other[:3]}")
    return project


def _read(path: Path) -> str | None:
    if path.is_symlink() or not path.is_file():
        return None
    return path.read_text(encoding="utf-8", errors="replace")


def image_of(src: Path, project: str) -> tuple[str, str]:
    """(pinned image, why) from the checkout at head. Raises OutOfScopeError when no pinned image fits."""
    root = src / project if project else src
    nvmrc = _read(root / ".nvmrc") or _read(src / ".nvmrc") or _read(src / ".node-version")
    ci = None
    if not nvmrc and (src / ".github" / "workflows").is_dir():
        names = sorted(p for p in (src / ".github" / "workflows").iterdir() if p.suffix in (".yml", ".yaml"))
        majors = [m for p in names[:MAX_WORKFLOWS] if (t := _read(p)) and (m := node_image.from_ci(t)) is not None]
        ci = max(majors) if majors else None
    major, why = node_image.choose(nvmrc, ci, repo_screen.engines_node(_read(root / "package.json") or ""))
    image = node_image.image_for(major)
    if image is None:
        raise OutOfScopeError(f"node {major}: no pinned image")
    return image, why


def folder_name(record: CaseRecord) -> str:
    owner, name = record.repo.split("/", 1)
    return f"{owner}__{name}__{record.pr}__{record.head_sha[:12]}"


def build(record: CaseRecord, *, root: Path | None = None) -> RealCase:
    """The case for `record` at its frozen head. Raises OutOfScopeError (lock_hosts.BlockedHostError when the
    lockfile needs a host the sandbox proxy blocks) or git_fetch.GitError."""
    base = (root or work_dir("shadow", "cases")) / folder_name(record)
    src, case_dir = base / "src", base / "case"
    url = f"https://github.com/{record.repo}"
    fetch_commits(url, [record.head_sha, record.base_sha], src)
    project = project_dir(diff_status(src, record.base_sha, record.head_sha), record.ecosystem)
    git_fetch.reset(src, record.head_sha)
    image, _why = image_of(src, project)
    if case_dir.exists():
        shutil.rmtree(case_dir)
    case_dir.mkdir(parents=True)
    shutil.copytree(src / project if project else src, case_dir / "repo", symlinks=True,
                    ignore=shutil.ignore_patterns(".git"))  # fmt: skip
    (case_dir / "hidden").mkdir()
    if (detected := detect_dir(case_dir / "repo")).kind not in SUPPORTED_MANAGERS or detected.kind != record.ecosystem:
        raise OutOfScopeError(f"lockfile at head is {detected.detail or detected.kind}, not {record.ecosystem}")
    lock_hosts.check(case_dir / "repo", record.ecosystem)  # before any install: a host the proxy blocks ends it here
    return RealCase(
        case_id=folder_name(record),
        kind="repair",
        expected="patch",
        package=record.package,
        old_version=record.from_version,
        new_version=record.to_version,
        description=f"shadow {record.pr_url}: {record.package} {record.from_version} -> {record.to_version}",
        trap="",
        root=case_dir,
        reference={},  # no human fix yet: the repair never sees one
        shallow=None,
        image=image,
        test_cmd=TEST_CMD,
        repo_url=url,
        base_sha=record.head_sha,
        project_dir=project,
        license=record.licence or "",
        fix_sha=record.head_sha,  # the files a patch touches come from the frozen head
    )
