"""Which code produced a run record: `git describe`, or a content hash when there is no usable git history.

Paid runs also check the working tree before they start (`require_clean`): uncommitted changes to tracked files
stop them unless the caller passes --allow-dirty. Then every record carries `dirty_diff`, the hash of `git diff HEAD`.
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
def code_version() -> str:
    return _git_describe(PACKAGE) or content_hash()


@dataclass(frozen=True)
class TreeState:
    """Uncommitted changes to tracked files, as `git describe --dirty` sees them (untracked files do not count)."""

    changed: tuple[str, ...] = ()  # `git status --porcelain` lines, e.g. " M src/ddra/bench/run.py"
    diff_sha256: str | None = None  # "sha256:<16 hex>" of `git diff HEAD --binary`; None when clean

    @property
    def dirty(self) -> bool:
        return bool(self.changed)


def read_tree_state(where: Path = PACKAGE) -> TreeState:
    """The tree `where` is in. No git, or not a repository (an installed package): clean, and the content hash names
    the code."""
    status = _git(where, "status", "--porcelain", "--untracked-files=no")
    if status is None or status.returncode != 0:
        return TreeState()
    changed = tuple(line for line in status.stdout.decode(errors="replace").splitlines() if line.strip())
    if not changed:
        return TreeState()
    diff = _git(where, "diff", "HEAD", "--binary")
    body = diff.stdout if diff is not None and diff.returncode == 0 else b"\0".join(c.encode() for c in changed)
    return TreeState(changed, f"sha256:{hashlib.sha256(body).hexdigest()[:16]}")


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
    files = ", ".join(line[3:] for line in state.changed[:SHOWN])
    more = f" and {len(state.changed) - SHOWN} more" if len(state.changed) > SHOWN else ""
    if not allow_dirty:
        raise SystemExit(
            f"{what} spends money, and the working tree has uncommitted changes ({files}{more}). "
            "Its records would not name the code that made them. Commit the changes, or pass --allow-dirty to run "
            "anyway: every record then carries the diff hash."
        )
    bar = "!" * 78
    print(
        f"{bar}\n!!! --allow-dirty: {what} runs on UNCOMMITTED code ({files}{more}).\n"
        f"!!! code_version {code_version()}, dirty_diff {state.diff_sha256}: stamped into every record.\n{bar}",
        file=out or sys.stderr,
        flush=True,
    )
    return state
