"""Verification outside the model: fresh-volume test runs and the recorded integrity/risk gates."""

import base64
import shutil
from pathlib import Path
from typing import Any

from dbos import DBOS

from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.security import importers
from ddra.security.risk_rules import Bump, GateInput, assess
from ddra.workflows import runtime
from ddra.workflows.checkout_steps import read_or_empty


@DBOS.step()
def verify_check_step(key: str, repo_dir: str, patch_b64: dict[str, str], test_cmd: str) -> dict[str, Any]:
    """Install and test from scratch, independent of anything the agent ran or reported."""
    rt = runtime.current()
    tree = CanonicalTree.from_dir(Path(repo_dir))
    for path, data in patch_b64.items():
        before = tree.base_sha256(path)
        tree.write(path, base64.b64decode(data), before_sha256=before)
    snapshot = rt.work_dir / "verify" / key.replace(":", "_").replace("/", "_")
    try:
        installed = checks.install(tree, run_id=key, image=rt.image, snapshot_dir=snapshot)
        if not installed.passed:
            return {
                "exit_code": installed.exit_code,
                "output_tail": installed.output_tail,
                "duration_s": 0.0,
                "timed_out": installed.timed_out,
                "install_failed": True,
            }
        r = checks.run_check(tree, run_id=key, check_no=1, image=rt.image, command=test_cmd)
        return {
            "exit_code": r.exit_code,
            "output_tail": r.output_tail,
            "duration_s": r.duration_s,
            "timed_out": r.timed_out,
            "install_failed": False,
        }
    finally:
        checks.cleanup(key)
        shutil.rmtree(snapshot, ignore_errors=True)


@DBOS.step()
def gates_step(base_dir: str, head_dir: str, patch_b64: dict[str, str], bumps: list[list[str]]) -> list[str]:
    """Integrity, risk and partial-migration findings, recorded: a replay never re-reads the work folders."""
    bump_list = [Bump(*b) for b in bumps]
    patch = {p: base64.b64decode(d) for p, d in patch_b64.items()}
    risk = assess(
        GateInput(
            base_tree={p: read_or_empty(Path(head_dir) / p) for p in patch},
            patch=patch,
            base_lock=read_or_empty(Path(base_dir) / "package-lock.json"),
            head_lock=read_or_empty(Path(head_dir) / "package-lock.json"),
            base_pkg=read_or_empty(Path(base_dir) / "package.json"),
            head_pkg=read_or_empty(Path(head_dir) / "package.json"),
            bumps=bump_list,
        )
    )
    partial = importers.check(Path(head_dir), set(patch), [b.package for b in bump_list])
    return [str(f.code) for f in (*risk.reasons, *partial)]
