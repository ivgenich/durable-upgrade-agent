"""Run the probe in the sandbox on one tree: install from its lockfile, then one check with no network.

The base tree gives the old version's behaviour; the head tree with the patch gives the new version's. Both are
installed fresh, with the same installer and limits as every other check (`sandbox.checks`). npm and yarn only.
"""

import shutil
from pathlib import Path
from typing import Any

from ddra.release_notes import probe_cmd
from ddra.release_notes.classify import Observation
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree

PROBE_TIMEOUT_S = 120


def observe(
    tree: CanonicalTree, edge_spec: dict[str, Any], *, run_id: str, image: str, work: Path
) -> dict[int, Observation]:
    """Observations by candidate id; an empty dict when the install fails or the probe prints nothing."""
    snapshot = work / run_id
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
