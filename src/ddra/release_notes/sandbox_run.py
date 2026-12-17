"""Run the probe in the sandbox on one tree: install from its lockfile, then one check with no network.

The base tree gives the old version's behaviour; the head tree with the patch gives the new version's. Both are
installed fresh, with the same installer and limits as every other check (`sandbox.checks`). npm and yarn only.
Each probe uses its own sandbox id, `<run id>:edge-<which>`, and cleans up only that: `checks.cleanup` removes
every volume of an id, so sharing the run's own id would delete the run's installed dependencies. The `<run id>:`
prefix makes the start-up sweep (sandbox/sweep.py) count them as the run's; a killed process's leftovers are also
removed with the run's own (workflows/leftovers.py, `edge_ids`). The host snapshot goes under `work`, which the
workflow puts inside the run's work folder.
"""

import shutil
from pathlib import Path
from typing import Any

from ddra.release_notes import probe_cmd
from ddra.release_notes.classify import Observation
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree

PROBE_TIMEOUT_S = 120


WHICH = ("old", "new")


def sandbox_id(run_id: str, which: str) -> str:
    return f"{run_id}:edge-{which}"


def edge_ids(run_id: str) -> list[str]:
    """Every sandbox id the gate may use for a run, for the run's cleanup."""
    return [sandbox_id(run_id, which) for which in WHICH]


def observe(
    tree: CanonicalTree, edge_spec: dict[str, Any], *, run_id: str, which: str, image: str, work: Path
) -> dict[int, Observation]:
    """Observations by candidate id (`which` is "old" or "new"); an empty dict when the install fails or the probe
    prints nothing."""
    run_id = sandbox_id(run_id, which)
    snapshot = work / run_id.replace(":", "_").replace("/", "_")  # a run id holds the repo's owner/name
    try:
        installed = checks.install_run(tree, run_id=run_id, image=image, snapshot_dir=snapshot)
        if not installed.passed:
            return {}
        done = checks.run_check(
            tree, run_id=run_id, check_no=1, image=image, command=probe_cmd.script(edge_spec), timeout_s=PROBE_TIMEOUT_S
        )
        return probe_cmd.parse(done.output_tail)
    finally:
        checks.cleanup(run_id)
        shutil.rmtree(snapshot, ignore_errors=True)
