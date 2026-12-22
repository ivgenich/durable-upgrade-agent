"""Fetch a public GitHub repository at one pinned commit and apply patches, with git only. No repository code runs.

The content is untrusted: no hooks (empty template, core.hooksPath=/dev/null), no submodules, https only, no user
or system git config (so no credential helper, LFS filter or alias applies), no prompt. `git apply` refuses paths
outside the work tree and writes through symlinks.
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

FETCH_TIMEOUT_S = 1200
GIT_TIMEOUT_S = 300
_PASS_ENV = ("PATH", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy", "SSL_CERT_FILE")
_FIXED_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_LFS_SKIP_SMUDGE": "1",
    "GIT_ALLOW_PROTOCOL": "https",
}
_HARDEN = (
    *("-c", "core.hooksPath=/dev/null"),
    *("-c", "core.fsmonitor=false"),
    *("-c", "submodule.recurse=false"),
    *("-c", "fetch.recurseSubmodules=false"),
    *("-c", "protocol.allow=never"),
    *("-c", "protocol.https.allow=always"),
    *("-c", "advice.detachedHead=false"),
)


class GitError(RuntimeError):
    pass


def _env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k in _PASS_ENV} | _FIXED_ENV


def git(*args: str, cwd: Path, timeout_s: float = GIT_TIMEOUT_S) -> str:
    """One hardened git command (argv, no shell). Raises GitError on a non-zero exit or a timeout."""
    git_bin = shutil.which("git")
    if git_bin is None:
        raise GitError("git is not on PATH")
    try:
        proc = subprocess.run(  # noqa: S603 - argv list, no shell
            [git_bin, *_HARDEN, *args], cwd=cwd, env=_env(), capture_output=True, text=True, timeout=timeout_s
        )
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git {args[0]} timed out after {timeout_s:.0f}s") from exc
    if proc.returncode != 0:
        raise GitError(f"git {' '.join(args[:3])} failed (rc {proc.returncode}): {proc.stderr.strip()[-800:]}")
    return proc.stdout


def _has_commit(dest: Path, sha: str) -> bool:
    if not (dest / ".git").is_dir():
        return False
    try:
        git("cat-file", "-e", f"{sha}^{{commit}}", cwd=dest)
    except GitError:
        return False
    return True


def fetch(url: str, sha: str, dest: Path) -> Path:
    """`dest` holds `url` at commit `sha` (depth 1, nothing checked out yet). Reused when already fetched."""
    if _has_commit(dest, sha):
        return dest
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    git("init", "-q", "--template=", ".", cwd=dest)
    git("remote", "add", "origin", url, cwd=dest)
    git("fetch", "-q", "--depth", "1", "--no-tags", "--no-recurse-submodules", "origin", sha, cwd=dest,
        timeout_s=FETCH_TIMEOUT_S)  # fmt: skip
    if git("rev-parse", "FETCH_HEAD", cwd=dest).strip() != sha:
        raise GitError(f"{url}: fetched commit is not {sha}")
    return dest


def reset(dest: Path, sha: str) -> None:
    """Check out `sha` and drop every other change and untracked file."""
    git("checkout", "-q", "-f", "--detach", sha, cwd=dest)
    git("clean", "-q", "-ffdx", cwd=dest)


def is_regular(root: Path, rel: str) -> bool:
    """`rel` is a regular file under `root` with no symlink on the way: a repository's link may name a host file."""
    path = root
    for part in PurePosixPath(rel).parts:
        path = path / part
        if part == ".." or path.is_symlink():
            return False
    return path.is_file()


def apply(dest: Path, patch: Path) -> None:
    """`git apply` a patch file (as DepBench's own scripts do, then with --recount). Empty patches are skipped.

    Some DepBench patches lack the newline after their last line, which git reads as a corrupt patch; that one
    newline is added to a temporary copy (the dataset file is not touched)."""
    if not patch.is_file() or patch.stat().st_size == 0:
        return
    data = patch.read_bytes()
    if data.endswith(b"\n"):
        _apply(dest, patch.resolve())
        return
    with tempfile.TemporaryDirectory(prefix="ddra-patch-") as tmp:
        fixed = Path(tmp) / patch.name
        fixed.write_bytes(data + b"\n")
        _apply(dest, fixed)


def _apply(dest: Path, patch: Path) -> None:
    try:
        git("apply", "--whitespace=nowarn", str(patch), cwd=dest)
    except GitError:
        git("apply", "--whitespace=nowarn", "--recount", str(patch), cwd=dest)
