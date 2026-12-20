"""Which code produced a run record: `git describe`, or a content hash when there is no usable git history.

Paid runs also check the working tree before they start (`require_clean`): uncommitted changes to tracked files, or
new untracked files under src/, scripts/ or benchmarks/, stop them unless the caller passes --allow-dirty. Then every
record carries `dirty_diff`, a hash of `git diff HEAD` and those new files.
"""

import hashlib
import shutil
import subprocess
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TextIO

PACKAGE = Path(__file__).resolve().parents[1]  # src/ddra (or site-packages/ddra when installed)
HASHED = ("security", "bench")  # the code that decides and grades a run
SHOWN = 5  # changed files named in the refusal


def content_hash(package: Path = PACKAGE) -> str:
    """sha256 over the .py files of the security and bench packages (path + bytes, sorted)."""
    digest = hashlib.sha256()
    for sub in HASHED:
        for file in sorted((package / sub).rglob("*.py")):
            digest.update(file.relative_to(package).as_posix().encode() + b"\0" + file.read_bytes() + b"\0")
    return f"sha256:{digest.hexdigest()[:16]}"


def _git(where: Path, *args: str) -> subprocess.CompletedProcess[bytes] | None:
    git = shutil.which("git")
    if git is None:
        return None
    try:
        return subprocess.run(  # noqa: S603 - fixed argv, no shell
            [git, *args], cwd=where, capture_output=True, timeout=30, check=False
        )
    except OSError, subprocess.TimeoutExpired:
        return None


def _git_describe(where: Path) -> str | None:
    proc = _git(where, "describe", "--always", "--dirty", "--tags")
    out = proc.stdout.decode().strip() if proc is not None else ""
    return f"git:{out}" if proc is not None and proc.returncode == 0 and out else None


@cache
def _described() -> str:
    return (_git_describe(PACKAGE) if repo_root(PACKAGE) is not None else None) or content_hash()


def code_version() -> str:
    """git describe (or the content hash). `-dirty` also when only untracked files under WATCHED differ, which
    git describe alone does not see."""
    version = _described()
    if version.startswith("git:") and not version.endswith("-dirty") and tree_state().dirty:
        return f"{version}-dirty"
    return version


WATCHED = ("src", "scripts", "benchmarks")  # untracked files here change a run: code, cases, hidden tests
UNREADABLE = "unreadable"  # dirty_diff when git cannot read the tree
STATUS_ONLY = "status-sha256:"  # dirty_diff prefix when `git diff HEAD` failed: a hash of the status and new files


@dataclass(frozen=True)
class TreeState:
    """Uncommitted changes: tracked files anywhere, and untracked (not ignored) files under WATCHED."""

    changed: tuple[str, ...] = ()  # `git status --porcelain` lines, e.g. " M src/ddra/bench/run.py", "?? src/x.py"
    diff_sha256: str | None = None  # "sha256:<16 hex>" of the diff and the new files; None when clean
    unreadable: str | None = None  # why git could not read a tree that has a .git: counts as dirty

    @property
    def dirty(self) -> bool:
        return bool(self.changed) or self.unreadable is not None


INSTALLED = frozenset({"site-packages", "dist-packages"})


def repo_root(where: Path) -> Path | None:
    """The nearest folder at or above `where` holding .git (a folder, or a file in a worktree); None when installed.
    A package under site-packages is an installed copy even inside a repository (a non-editable install in the
    repo's .venv): that repository's tree is not the code that runs, so it is not checked. The test is by folder
    name, so a checkout kept under a folder named site-packages or dist-packages is not checked either."""
    if INSTALLED & set(where.parts):
        return None
    for folder in (where, *where.parents):
        if (folder / ".git").exists():
            return folder
    return None


def _untracked_bytes(root: Path, paths: list[str]) -> bytes:
    parts = []
    for rel in sorted(paths):
        try:
            data = (root / rel).read_bytes()
        except OSError as exc:
            data = f"<unreadable: {exc.strerror}>".encode()
        parts.append(b"\0untracked\0" + rel.encode(errors="surrogateescape") + b"\0" + data)
    return b"".join(parts)


def read_tree_state(where: Path = PACKAGE) -> TreeState:
    """The tree `where` is in. No .git above it (an installed package): clean, and the content hash names the code.
    A .git that git cannot read (git missing, safe.directory, a broken repository): dirty, as `unreadable`."""
    root = repo_root(where)
    if root is None:
        return TreeState()
    status = _git(root, "status", "--porcelain", "--untracked-files=no")
    new = _git(root, "ls-files", "--others", "--exclude-standard", "-z", "--", *WATCHED)
    if status is None or new is None:
        return TreeState(unreadable=f"git not found or timed out at {root}", diff_sha256=UNREADABLE)
    for proc, name in ((status, "git status"), (new, "git ls-files")):
        if proc.returncode != 0:
            why = proc.stderr.decode(errors="replace").strip().splitlines()[:1]
            return TreeState(unreadable=f"{name} failed at {root}: {why[0] if why else proc.returncode}",
                             diff_sha256=UNREADABLE)  # fmt: skip
    untracked = [p for p in new.stdout.decode(errors="surrogateescape").split("\0") if p]
    tracked = [line for line in status.stdout.decode(errors="replace").splitlines() if line.strip()]
    changed = (*tracked, *(f"?? {p}" for p in sorted(untracked)))
    if not changed:
        return TreeState()
    extra = _untracked_bytes(root, untracked)
    diff = _git(root, "diff", "HEAD", "--binary")
    if diff is not None and diff.returncode == 0:
        return TreeState(changed, "sha256:" + hashlib.sha256(diff.stdout + extra).hexdigest()[:16])
    return TreeState(changed, STATUS_ONLY + hashlib.sha256(status.stdout + extra).hexdigest()[:16])


@cache
def tree_state() -> TreeState:
    """Read once per process, like code_version(), so every record of a run carries the same value."""
    return read_tree_state()


def dirty_diff() -> str | None:
    """For a record's `dirty_diff`: the diff hash when the code has uncommitted changes, else None."""
    return tree_state().diff_sha256


def require_clean(what: str, *, allow_dirty: bool, out: TextIO | None = None) -> TreeState:
    """Stop a paid run on uncommitted code; with allow_dirty, say loudly that it runs on it. Call before any spend."""
    state = tree_state()
    if not state.dirty:
        return state
    if state.unreadable is not None:
        files, more, problem = state.unreadable, "", "git cannot read the working tree"
    else:
        files = ", ".join(line[3:] for line in state.changed[:SHOWN])
        more = f" and {len(state.changed) - SHOWN} more" if len(state.changed) > SHOWN else ""
        problem = "the working tree has uncommitted changes"
    if not allow_dirty:
        raise SystemExit(
            f"{what} spends money, and {problem} ({files}{more}). "
            "Its records would not name the code that made them. Commit the changes, or pass --allow-dirty to run "
            "anyway: every record then carries the diff hash."
        )
    bar = "!" * 78
    print(
        f"{bar}\n!!! --allow-dirty: {what} runs on UNCOMMITTED or unchecked code ({files}{more}).\n"
        f"!!! code_version {code_version()}, dirty_diff {state.diff_sha256}: stamped into every record.\n{bar}",
        file=out or sys.stderr,
        flush=True,
    )
    return state
