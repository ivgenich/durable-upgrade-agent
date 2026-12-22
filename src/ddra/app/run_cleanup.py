"""What a run leaves on the host and in Docker, removed in one call (workflows/leftovers.py): its deps volume, the
release-notes gate's probe volumes, its work folder and its verify snapshot folders.

The workflow's own ending removes them (cleanup_step). A run the drainer's reaper ends never reaches that step, so
the reaper calls this instead; without it every reaped run kept two checkouts and a node_modules snapshot of up to
2 GB. The folder name must match the one the workflow uses (workflows.pr_workflow._work_dir). The service passes its
own runs folder (Settings.runs_dir), which an env file may set; without it, DDRA_WORK_DIR of the process counts.
"""

from pathlib import Path

from ddra.core.paths import work_dir
from ddra.workflows import leftovers


def run_folder(root: Path, run_id: str) -> Path:
    """The run's own folder, directly under `root`. An id that names `root` itself or its parent is refused: the
    folder is deleted."""
    name = leftovers.folder_name(run_id)
    if name in ("", ".", ".."):
        raise ValueError(f"run id {run_id!r} names no folder of its own")
    return root / name


def remove_run_leftovers(run_id: str, root: Path | None = None) -> None:
    leftovers.remove(run_id, run_folder(root or work_dir("runs"), run_id))
