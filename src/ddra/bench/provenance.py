"""Which code produced a run record: `git describe`, or a content hash when there is no usable git history."""

import hashlib
import shutil
import subprocess
from functools import cache
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]  # src/ddra (or site-packages/ddra when installed)
HASHED = ("security", "bench")  # the code that decides and grades a run


def content_hash(package: Path = PACKAGE) -> str:
    """sha256 over the .py files of the security and bench packages (path + bytes, sorted)."""
    digest = hashlib.sha256()
    for sub in HASHED:
        for file in sorted((package / sub).rglob("*.py")):
            digest.update(file.relative_to(package).as_posix().encode() + b"\0" + file.read_bytes() + b"\0")
    return f"sha256:{digest.hexdigest()[:16]}"


def _git_describe(where: Path) -> str | None:
    git = shutil.which("git")
    if git is None:
        return None
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [git, "describe", "--always", "--dirty", "--tags"],
            cwd=where,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    out = proc.stdout.strip()
    return f"git:{out}" if proc.returncode == 0 and out else None


@cache
def code_version() -> str:
    return _git_describe(PACKAGE) or content_hash()
