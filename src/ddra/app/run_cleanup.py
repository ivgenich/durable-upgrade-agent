"""What a run leaves on the host and in Docker, removed in one call: its deps volume and its work folder.

The workflow's own ending removes both (cleanup_step). A run the drainer's reaper ends never reaches that step, so
the reaper calls this instead; without it every reaped run kept two checkouts and a node_modules snapshot of up to
2 GB. The folder name must match the one the workflow uses (workflows.pr_workflow._work_dir).
"""

import shutil
from pathlib import Path

from ddra.core.paths import work_dir
from ddra.sandbox import checks


def run_folder(root: Path, run_id: str) -> Path:
    return root / run_id.replace(":", "_").replace("/", "_")


def remove_run_leftovers(run_id: str, root: Path | None = None) -> None:
    checks.cleanup(run_id)
    shutil.rmtree(run_folder(root or work_dir("runs"), run_id), ignore_errors=True)
