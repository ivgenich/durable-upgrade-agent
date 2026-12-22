"""The last release, from git tags, and a release's own code in a folder with its own locked dependencies.

The last release is the highest vX.Y.Z tag that HEAD descends from, tags on HEAD itself left out:

- on a pull request, HEAD is the merge commit with main, so it is the newest release main holds;
- on the release pull request the new tag does not exist yet, so it is the release before;
- on main the commit that is being released may carry its tag already (a re-run after tagging). An upgrade from
  itself would test nothing, so that tag does not count.

No tag, or a shallow clone (its history is cut, so git cannot say which tags HEAD descends from), is an error and
never a skip. Not seen: a release tagged on a branch that was never merged into HEAD's history.
"""

import io
import re
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_RELEASE = re.compile(r"v([0-9]+)\.([0-9]+)\.([0-9]+)")
_FIX = "fetch them: `git fetch --tags --unshallow` or `git fetch --tags` (in CI: actions/checkout with fetch-depth: 0)"


class NoReleaseError(RuntimeError):
    pass


def _git(repo: Path, *args: str) -> bytes:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False)
    if done.returncode != 0:
        raise NoReleaseError(f"git {args[0]} failed: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def last_release(repo: Path = ROOT) -> str:
    if _git(repo, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise NoReleaseError(f"a shallow clone cannot tell the last release; {_FIX}")
    tags = _git(repo, "tag", "--merged", "HEAD", "--no-contains", "HEAD").decode().split()
    found = [(tuple(int(n) for n in m.groups()), tag) for tag in tags if (m := _RELEASE.fullmatch(tag))]
    if not found:
        raise NoReleaseError(f"no release tag (vX.Y.Z) before HEAD; {_FIX}")
    return max(found)[1]


def extract(tag: str, dest: Path, repo: Path = ROOT) -> None:
    """The files of the release `tag`, as git holds them. No git worktree: nothing is added to the repository."""
    with tarfile.open(fileobj=io.BytesIO(_git(repo, "archive", "--format=tar", f"refs/tags/{tag}"))) as tar:
        tar.extractall(dest, filter="data")
