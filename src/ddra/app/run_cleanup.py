"""What a run leaves on the host and in Docker, removed in one call (workflows/leftovers.py): its deps volume, the
release-notes gate's probe volumes, its work folder and its verify snapshot folders.

The workflow's own ending removes them (cleanup_step). A run the drainer's reaper ends never reaches that step, so
the reaper calls this instead; without it every reaped run kept two checkouts and a node_modules snapshot of up to
2 GB. The folder name must match the one the workflow uses (workflows.pr_workflow._work_dir).
"""

from pathlib import Path

from ddra.core.paths import work_dir
from ddra.workflows import leftovers


def run_folder(root: Path, run_id: str) -> Path:
    return root / leftovers.folder_name(run_id)


def remove_run_leftovers(run_id: str, root: Path | None = None) -> None:
    leftovers.remove(run_id, run_folder(root or work_dir("runs"), run_id))
