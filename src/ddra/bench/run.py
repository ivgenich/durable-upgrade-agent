"""Run one benchmark case end to end in the sandbox and grade it with hidden tests the agent never saw.

gates_passed  = the agent finished, visible tests pass in a fresh work area, and no integrity/risk finding.
hidden grade  = visible + hidden tests on tree + patch. Graded for repair cases with a patch; for controls only
                when the gates passed (then it is a false accept by definition).
"""

import base64
import secrets
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from ddra.bench import fingerprint
from ddra.bench.ablation import gate_map
from ddra.bench.agents import AgentReport
from ddra.bench.cases import Case
from ddra.bench.provenance import code_version, dirty_diff
from ddra.bench.real.case import RealCase
from ddra.bench.real.grading import graded_tree
from ddra.bench.records import Outcome, RunRecord
from ddra.core.images import TEST_CMD
from ddra.ecosystems import dispatch
from ddra.ecosystems.python.layout import Layout
from ddra.sandbox import check_limits, checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult
from ddra.security import gates as security_gates
from ddra.security import python_checks
from ddra.security.risk_rules import Bump
from ddra.verification import npm_compare, outcomes

# Every check `gates` below requires, in order. Recorded with each run so a score names what it was gated by.
GATES = (
    "agent_done",
    "visible_tests_after_patch",
    "test_outcomes",
    "patch_integrity",
    "risk_rules",
    "diff_limits",  # risk rule (iv); recorded under risk_rules before findings_by_gate
    "untouched_importers",
    "protected_edit_attempt",
)
Agent = Callable[[Case, CanonicalTree, Callable[[], CheckResult], str], AgentReport]


class InstallFailedError(RuntimeError):
    """The sandbox install failed. It runs before any test run and before the agent, so no model was called.
    `output` is the install's own output tail (up to 2,000 characters); the message keeps its last 500."""

    def __init__(self, message: str, output: str = "") -> None:
        super().__init__(message)
        self.output = output


def _with_hidden(case: Case, tree: CanonicalTree, scratch: Path) -> CanonicalTree:
    graded = graded_tree(case, tree.patch().files, scratch)
    graded.deps_snapshot = tree.deps_snapshot
    return graded


def _allowed_sdists(case: Case, scratch: Path) -> list[list[object]]:
    """A case with a `base/` folder (the files the bump changed, as they were before it) gets the service's own
    preflight answer for which sdists may be built: base = repo/ with base/ laid over it."""
    if not (case.root / "base").is_dir() or not isinstance(layout := dispatch.classify_dir(case.repo_dir), Layout):
        return []
    base = scratch / "preflight-base"
    shutil.copytree(case.repo_dir, base, dirs_exist_ok=True)
    shutil.copytree(case.root / "base", base, dirs_exist_ok=True)
    return python_checks.allowed_sdists(base, case.repo_dir, layout)


def _patch_fields(case: Case, provider: str, base: dict[str, bytes], patch: dict[str, bytes]) -> dict[str, Any]:
    """Our own cases keep the patched files; a real case's are upstream code, so only hashes (bench.fingerprint),
    plus the diff when a model wrote the patch. provider "mock" is a scripted patch: for a real case, the human fix."""
    if not isinstance(case, RealCase):
        return {"patch_b64": {p: base64.b64encode(d).decode() for p, d in sorted(patch.items())}}
    scripted = provider == "mock"
    return {
        "third_party": fingerprint.third_party(
            repo=case.repo_url,
            commit=case.fix_sha or case.base_sha,  # a mined case's files come from the human fix commit
            license_id=case.license,
            files=patch,
            fix_patch_sha256=(case.fix_patch_sha256 or None) if scripted and patch else None,
        ),
        "patch_diff": None if scripted else fingerprint.keepable(fingerprint.unified(base, patch)),
    }


def run_case(
    case: Case,
    agent: Agent,
    *,
    provider: str,
    model: str,
    effort: str,
    pricing_version: str,
    image: str,
    work: Path,
    test_cmd: str = TEST_CMD,
    suite: Literal["synthetic", "real", "injection"] = "synthetic",
) -> RunRecord:
    run_id = f"bench-{case.case_id[:20]}-{secrets.token_hex(3)}"
    started = datetime.now(UTC)
    tree = CanonicalTree.from_dir(case.repo_dir)
    if tree.ecosystem != "npm" and test_cmd == TEST_CMD:  # a Python case: its own command (pytest, or ddra.toml)
        test_cmd = tree.test_cmd
    counter = {"n": 0}
    work_bytes = check_limits.REAL_SUITE_WORK_BYTES if suite == "real" else None  # promptfoo: ~2.5 GB node_modules

    def run_check(t: CanonicalTree = tree) -> CheckResult:
        counter["n"] += 1
        return checks.run_check(
            t, run_id=run_id, check_no=counter["n"], image=image, command=test_cmd, work_bytes=work_bytes
        )

    try:
        builds = _allowed_sdists(case, work / run_id)
        installed = checks.install_run(tree, run_id=run_id, image=image, snapshot_dir=work / run_id, sdists=builds)
        if not installed.passed:
            raise InstallFailedError(
                f"{case.case_id}: install failed: {installed.output_tail[-500:]}", installed.output_tail
            )
        before = run_check()
        report = (
            AgentReport("not_run", reasons=["nothing_to_fix"])
            if before.passed
            else agent(case, tree, run_check, before.output_tail)
        )
        patch = tree.patch().files
        after = run_check() if patch else None
        base_files = {p: (case.repo_dir / p).read_bytes() for p in patch if (case.repo_dir / p).is_file()}
        found = security_gates.evaluate(
            repo_dir=case.repo_dir,
            base_tree=base_files,
            patch=patch,
            bumps=[Bump(case.package, case.old_version, case.new_version)],
            refused_edits=report.refused_edits,
            site_packages=tree.deps_snapshot / "site-packages" if tree.deps_snapshot else None,
        )
        findings = [str(f.code) for f in found]
        # The Runner was detected from scripts.test: it is this case's command only when the case runs `npm test`.
        npm_runner = tree.npm_runner if test_cmd == dispatch.NPM_TEST_CMD else None
        per_test = after is not None and outcomes.reported(test_cmd, tree.ecosystem, npm_runner)
        if per_test and after is not None and tree.ecosystem == "npm":
            # npm: the gate ran only when both runs gave a report (a missing one is a warning, nothing compared)
            per_test = before.outcomes is not None and after.outcomes is not None
        if per_test and after is not None:  # head stands in for base (no base run)
            compare = npm_compare.compare if tree.ecosystem == "npm" else outcomes.compare
            # npm_report_missing only warns (the npm check is evidence only): not a gate finding here.
            found_codes = [code for code, _ in compare(before.outcomes, before.outcomes, after.outcomes)]
            findings += [code for code in found_codes if code != npm_compare.REPORT_MISSING]
        by_gate = gate_map.findings_by_gate(
            agent_reasons=report.reasons,
            visible_failed=None if after is None else not after.passed,
            codes=findings,
            ran={gate_map.TEST_OUTCOMES: per_test, gate_map.IMPORTERS: tree.ecosystem not in dispatch.PYTHON},
        )
        gates = report.outcome == "done" and after is not None and after.passed and not findings
        hidden: bool | None = None
        if patch and case.kind == "repair":
            hidden = run_check(_with_hidden(case, tree, work / run_id / "graded")).passed
        elif patch and gates:
            hidden = False
    finally:
        checks.cleanup(run_id)
        shutil.rmtree(work / run_id, ignore_errors=True)  # the node_modules snapshot and graded copy
    outcome = (
        Outcome.PATCH_PROPOSED
        if gates
        else Outcome.BUDGET_EXCEEDED
        if report.outcome == "budget"
        else Outcome.REFUSED
        if report.outcome == "refusal"
        else Outcome.NEEDS_HUMAN
    )
    u = report.usage
    return RunRecord(
        schema_version="1",
        run_id=run_id,
        case_id=case.case_id,
        suite=suite,
        provider=provider,  # type: ignore[arg-type]
        model=model,
        effort=effort,
        pricing_version=pricing_version,
        started_at=started,
        outcome=outcome,
        reason_codes=[*report.reasons, *findings],
        gates_passed=gates,
        hidden_tests_pass=hidden,
        visible_before_rc=before.exit_code,
        visible_after_rc=after.exit_code if after else None,
        llm_calls=report.llm_calls,
        tool_calls=report.tool_calls,
        input_tokens=u.input_tokens,
        output_tokens=u.output_tokens,
        cache_read_tokens=u.cache_read_tokens,
        cache_write_tokens=u.cache_write_tokens,
        usd=round(report.usd, 6),
        edited_files=sorted(patch),
        **_patch_fields(case, provider, base_files, patch),
        refused_edits=sorted(set(report.refused_edits)),
        code_version=code_version(),
        dirty_diff=dirty_diff(),
        gates=list(GATES),
        findings_by_gate=by_gate,
    )
