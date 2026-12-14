"""Put back what a repair round reads from disk when a replay finds it gone.

DBOS can recover the child round before (or without) the parent rebuilding its work folder, so the round does
not trust the parent: it re-checks-out its own source at the recorded head sha, and re-runs the dependency
install when the node_modules snapshot is missing. Neither is a step; both run on every execution and do
nothing when the files are there. The recorded tree digest proves a rebuilt tree is the one first seen.
"""

from pathlib import Path

from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.workflows.checkout_steps import ensure_checkout


class RebuildError(RuntimeError):
    pass


def ensure_source(repo_dir: str, repo: str | None, head_sha: str | None) -> None:
    if Path(repo_dir).is_dir():  # checkout() renames a folder into place only once complete (marker inside)
        return
    if not repo or not head_sha:
        raise RebuildError(f"{repo_dir} is gone and the round has no repo/head sha to check it out again")
    ensure_checkout(repo, head_sha, repo_dir)  # marker-idempotent, keyed on the sha


def check_same_tree(tree: CanonicalTree, recorded_digest: str) -> None:
    if tree.base_digest() != recorded_digest:
        raise RebuildError("the rebuilt checkout differs from the tree this round started on")


def ensure_snapshot(
    tree: CanonicalTree, *, run_id: str, image: str, snapshot: str, sdists: list[list[object]] | None = None
) -> None:
    """The install already succeeded once (recorded); redo it if its host snapshot was wiped."""
    if Path(snapshot).is_dir():
        return
    redone = checks.install_run(tree, run_id=run_id, image=image, snapshot_dir=Path(snapshot), sdists=sdists or ())
    if not redone.passed or tree.deps_snapshot is None:
        raise RebuildError(f"re-install after a wiped snapshot failed: {redone.output_tail[-500:]}")
