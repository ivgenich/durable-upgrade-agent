"""Verification outside the model: fresh-volume test runs and the recorded integrity/risk gates."""

import base64
import hashlib
import logging
import shutil
from pathlib import Path
from typing import Any

import psycopg
from dbos import DBOS

from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.security import gates, helper_edits, tests_only
from ddra.security.gates import Manifests
from ddra.security.lockfile_kind import detect_dir
from ddra.security.risk_rules import Bump
from ddra.storage import evidence
from ddra.verification.warnings import WARN_UNDER_APPROVE_FIRST, WARN_WHEN_OUTCOMES_CLEAN
from ddra.workflows import runtime
from ddra.workflows.checkout_steps import read_or_empty
from ddra.workflows.db_retry import with_db
from ddra.workflows.step_trace import annotate, traced

log = logging.getLogger(__name__)


@DBOS.step()
@traced
def verify_check_step(
    key: str,
    repo_dir: str,
    patch_b64: dict[str, str],
    test_cmd: str,
    run_id: str | None = None,
    label: str | None = None,
    sdists: list[list[object]] | None = None,
) -> dict[str, Any]:
    """Install and test from scratch, independent of anything the agent ran or reported. With a run id, the result
    is also kept as the run's `check_output` evidence under `label` (base, head, patched)."""
    result = verify_check(key, repo_dir, patch_b64, test_cmd, sdists or [])
    image = result.pop("image", None)  # for the evidence only: the step's recorded output keeps its shape
    annotate(
        label=label,
        exit_code=result["exit_code"],
        timed_out=result["timed_out"],
        duration_s=result["duration_s"],
        install_failed=result["install_failed"],
    )
    if run_id is not None:
        tail = str(result["output_tail"])
        content = {k: v for k, v in result.items() if k != "output_tail"}
        content |= {"output_tail_sha256": hashlib.sha256(tail.encode()).hexdigest(), "output_tail_chars": len(tail)}
        content |= {"image": image} if image else {}
        record_evidence(run_id, "check_output", label or key, content)
    return result


def verify_check(
    key: str, repo_dir: str, patch_b64: dict[str, str], test_cmd: str, sdists: list[list[object]]
) -> dict[str, Any]:
    """One check from scratch on `repo_dir` + `patch_b64`, not recorded (verify_check_step and
    pristine_steps.deciding_check_step record it). `image` names the check's container image; the callers take it out
    of what they record as their output."""
    rt = runtime.current()
    tree = CanonicalTree.from_dir(Path(repo_dir))
    for path, data in patch_b64.items():
        before = tree.base_sha256(path)
        tree.write(path, base64.b64decode(data), before_sha256=before)
    snapshot = rt.work_dir / "verify" / key.replace(":", "_").replace("/", "_")
    try:
        installed = checks.install_run(tree, run_id=key, image=rt.image, snapshot_dir=snapshot, sdists=sdists)
        if not installed.passed:
            return {
                "exit_code": installed.exit_code,
                "output_tail": tree.masked_output(installed.output_tail),
                "duration_s": 0.0,
                "timed_out": installed.timed_out,
                "install_failed": True,
            }
        r = checks.run_check(tree, run_id=key, check_no=1, image=rt.image, command=test_cmd)
        found: dict[str, Any] = {"outcomes": r.outcomes} if r.outcomes is not None else {}  # a reporter of ours
        if r.results_from_workers is not None:  # npm: results made where the guard does not look (evidence only)
            found["results_from_workers"] = r.results_from_workers
        return {
            "exit_code": r.exit_code,
            "output_tail": tree.masked_output(r.output_tail),
            "duration_s": r.duration_s,
            "timed_out": r.timed_out,
            "install_failed": False,
            "image": checks.image_name(tree, rt.image),
            **found,
        }
    finally:
        checks.cleanup(key)
        shutil.rmtree(snapshot, ignore_errors=True)


@DBOS.step()
@traced
def gates_step(
    base_dir: str,
    head_dir: str,
    patch_b64: dict[str, str],
    bumps: list[list[str]],
    run_id: str | None = None,
    patch_sha256: str | None = None,
    refused_edits: list[str] | None = None,
) -> dict[str, Any]:
    """Integrity, risk and partial-migration findings, recorded: a replay never re-reads the work folders. With a run
    id, the patch (hashes and sizes only) and the findings are kept as the run's evidence.

    Returns `findings` (the codes, in gate order) and `where`: each finding that names lines of a file, or that can
    be a warning (verification.warnings), as (code, path, lines), for the proposal warning, plus the notes that the
    patch edits only files that look like tests (security.tests_only) or a test helper (security.helper_edits).
    Whether a finding blocks is the workflow's call."""
    bump_list = [Bump(*b) for b in bumps]
    patch = {p: base64.b64decode(d) for p, d in patch_b64.items()}
    lock = detect_dir(Path(head_dir))  # package-lock.json, or yarn.lock for a yarn v1 project
    manifests = Manifests(
        base_lock=read_or_empty(Path(base_dir) / lock.lockfile),
        head_lock=read_or_empty(Path(head_dir) / lock.lockfile),
        base_pkg=read_or_empty(Path(base_dir) / "package.json"),
        head_pkg=read_or_empty(Path(head_dir) / "package.json"),
        lock=lock,
    )
    base_tree = {p: read_or_empty(Path(head_dir) / p) for p in patch}
    # An edit the model tried on a protected path is direct evidence it followed text it should not have.
    found = gates.evaluate(
        repo_dir=Path(head_dir),
        base_tree=base_tree,
        patch=patch,
        bumps=bump_list,
        refused_edits=refused_edits or [],
        manifests=manifests,
        site_packages=Path(head_dir).parent / "deps" / "site-packages",  # the round's install (Python only)
    )
    findings = [str(f.code) for f in found]
    where: list[dict[str, Any]] = [
        {"code": str(f.code), "path": f.path, "lines": list(f.lines)}
        for f in found
        if f.lines or str(f.code) in WARN_UNDER_APPROVE_FIRST | WARN_WHEN_OUTCOMES_CLEAN
    ]
    # Notes for the approver, not in `findings`: they never block.
    where += [*tests_only.places(base_tree, patch), *helper_edits.places(base_tree, patch)]
    annotate(files=len(patch), findings=len(findings))
    if run_id is not None:
        files = {p: {"bytes": len(c), "sha256": hashlib.sha256(c).hexdigest()} for p, c in sorted(patch.items())}
        record_evidence(run_id, "patch", "patch", {"patch_sha256": patch_sha256, "files": files})
        record_evidence(run_id, "gate_findings", "gates", {"findings": findings, "where": where, "bumps": bumps})
    return {"findings": findings, "where": where}


def record_evidence(run_id: str, kind: str, label: str, content: dict[str, Any]) -> None:
    """A lost connection is waited out (db_retry.with_db; the write is an upsert, safe to repeat), so a Postgres
    restart does not lose the record. Any other database error only loses this copy: the verdict comes from the
    step's recorded output."""
    try:
        with_db(runtime.current().database_url, lambda conn: evidence.record(conn, run_id, kind, label, content))
    except psycopg.Error as exc:
        log.warning("run %s: %s/%s evidence not written: %s", run_id, kind, label, exc)
