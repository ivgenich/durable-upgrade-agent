"""The release-notes edge-input gate (release_notes/gate.py) as one recorded step, after verification.

Evidence, not a guard: its state goes in the proposal's evidence card and never changes the route under
approve_first. Under `auto`, the auto rule sends a run whose gate is not PASSED or NOT RUN to a person
(auto_route.py). The new version writes the notes and its code prints the results, so a PASS never stands in for
the approval (docs/THREAT_MODEL.md, "Known limitations" 13).

`edge_inputs` (not recorded, so tests can call it whole) reads the bumped package's notes from the round's
node_modules snapshot, takes the names the patch adds, and runs the probe in the sandbox on the base tree (old
version) and on the head tree with the patch (new version), with the installer, limits and runtime of every other
check (sandbox_run). It never raises: an error anywhere gives INCONCLUSIVE with the error's type, and a probe that
gives nothing makes its inputs INCONCLUSIVE (classify). The step records the result, so a replay builds the same
card and takes the same route without running anything again.
"""

import base64
import hashlib
import logging
from pathlib import Path
from typing import Any

from dbos import DBOS

from ddra.release_notes import gate, package_notes, sandbox_run, used
from ddra.release_notes.classify import Observation
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.workflows import runtime
from ddra.workflows.checkout_steps import read_or_empty
from ddra.workflows.step_trace import annotate, traced
from ddra.workflows.verify_steps import record_evidence

log = logging.getLogger(__name__)
LABEL = "release_notes"


def _tree(repo_dir: str, patch: dict[str, bytes]) -> CanonicalTree:
    tree = CanonicalTree.from_dir(Path(repo_dir))
    for path, data in patch.items():
        tree.write(path, data, before_sha256=tree.base_sha256(path))
    return tree


def edge_inputs(
    run_id: str,
    base_dir: str,
    head_dir: str,
    deps_dir: str,
    patch_b64: dict[str, str],
    bump: list[str],
    ecosystem: str,
) -> dict[str, Any]:
    """The gate's result as a dict (gate.GateResult.to_dict)."""
    package, old, new = bump[0], bump[1], bump[2]
    try:
        if ecosystem != "npm":
            return gate.assess(None, package=package, old=old, new=new, used=set(), ecosystem=ecosystem,
                               observe=lambda *_: {}).to_dict()  # fmt: skip
        found = package_notes.read(Path(deps_dir), package)
        if found.notes is None:
            return gate.GateResult("NOT RUN", found.why).to_dict()
        patch = {p: base64.b64decode(d) for p, d in patch_b64.items()}
        names = used.added_names({p: read_or_empty(Path(head_dir) / p) for p in patch}, patch)
        rt = runtime.current()
        trees = {"old": lambda: _tree(base_dir, {}), "new": lambda: _tree(head_dir, patch)}

        def observe(which: str, edge_spec: dict[str, Any]) -> dict[int, Observation]:
            return sandbox_run.observe(
                trees[which](), edge_spec, run_id=run_id, which=which, image=rt.image, work=rt.work_dir / "edge"
            )

        return gate.assess(found.notes, package=package, old=old, new=new, used=names, ecosystem=ecosystem,
                           observe=observe).to_dict()  # fmt: skip
    except Exception as exc:  # any error is a gate that could not decide, never the run's ending
        log.warning("run %s: release-notes gate stopped: %s", run_id, type(exc).__name__)
        return gate.GateResult("INCONCLUSIVE", f"the gate stopped with an error ({type(exc).__name__})").to_dict()


@DBOS.step()
@traced
def edge_inputs_step(
    run_id: str,
    base_dir: str,
    head_dir: str,
    deps_dir: str,
    patch_b64: dict[str, str],
    bump: list[str],
    ecosystem: str,
) -> dict[str, Any]:
    """edge_inputs, recorded whole (each case with its source, input, expected and actual result). The run's
    `edge_inputs` evidence row keeps a summary with no notes text: each call as its sha256."""
    result = edge_inputs(run_id, base_dir, head_dir, deps_dir, patch_b64, bump, ecosystem)
    annotate(state=result["state"], cases=len(result["cases"]))
    record_evidence(run_id, "edge_inputs", LABEL, summary(result))
    return result


def summary(result: dict[str, Any]) -> dict[str, Any]:
    """The evidence row: state, reason, what the notes cleaning handled, and per case its verdict and where in the
    notes it came from."""
    cases = [
        {
            "version": c["source"]["version"],
            "line": c["source"]["line"],
            "breaking": c["source"]["breaking"],
            "call_sha256": hashlib.sha256(str(c["source"]["call"]).encode()).hexdigest(),
            "classification": c["classification"],
            "reason": c["reason"],
        }
        for c in result["cases"]
    ]
    return {"state": result["state"], "reason": result["reason"], "notes_findings": result["notes_findings"],
            "cases": cases}  # fmt: skip
