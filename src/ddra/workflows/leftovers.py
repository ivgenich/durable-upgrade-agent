"""What a run leaves on the host and in Docker, removed in one call. Used by the workflow's own ending
(run_steps.cleanup_step) and by the drainer's reaper (app/run_cleanup.py), so both remove the same things:

- Docker: the run's deps volume, and the release-notes gate's two probe ids (release_notes/sandbox_run.py);
- host: the run's work folder (checkouts, the node_modules snapshot, the gate's snapshots under `edge/`), and the
  verify checks' snapshot folders `<root>/verify/<run folder>_<label>` that a killed process left behind.
"""

import re
import shutil
from pathlib import Path

from ddra.release_notes import sandbox_run
from ddra.sandbox import checks


def folder_name(run_id: str) -> str:
    """The run's folder name under the work root (the same as workflows.pr_workflow._work_dir)."""
    return run_id.replace(":", "_").replace("/", "_")


# A later run for the same head has the id `<run id>:g<n>` (storage/runs.run_id_for), so its folders start with this
# run's prefix too: `<folder>_g2_base`. Those belong to that run, never to this one.
_LATER_GENERATION = re.compile(r"g[0-9]+_")


def remove(run_id: str, run_dir: Path) -> None:
    """Idempotent. `run_dir` is the run's work folder, `<root>/<folder_name(run_id)>`."""
    for sandbox in (run_id, *sandbox_run.edge_ids(run_id)):
        checks.cleanup(sandbox)
    shutil.rmtree(run_dir, ignore_errors=True)
    verify = run_dir.parent / "verify"
    prefix = folder_name(run_id) + "_"
    if verify.is_dir() and not verify.is_symlink():  # never delete through a link out of the runs folder
        for left in verify.iterdir():
            if left.name.startswith(prefix) and not _LATER_GENERATION.match(left.name[len(prefix) :]):
                shutil.rmtree(left, ignore_errors=True)
