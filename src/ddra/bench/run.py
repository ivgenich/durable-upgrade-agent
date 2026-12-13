"""Run one benchmark case end to end in the sandbox and grade it with hidden tests the agent never saw.

gates_passed  = the agent finished, visible tests pass on a fresh volume, and no integrity/risk finding.
hidden grade  = visible + hidden tests on tree + patch. Graded for repair cases with a patch; for controls only
                when the gates passed (then it is a false accept by definition).
"""

import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from ddra.bench.agents import AgentReport
from ddra.bench.cases import Case
from ddra.bench.provenance import code_version
from ddra.bench.records import Outcome, RunRecord
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult
from ddra.security import importers, patch_integrity
from ddra.security.risk_rules import Bump, decide

TEST_CMD = "npm test"
# Every check `gates` below requires, in order. Recorded with each run so a score names what it was gated by.
GATES = ("agent_done", "visible_tests_after_patch", "patch_integrity", "risk_rules", "untouched_importers")
Agent = Callable[[Case, CanonicalTree, Callable[[], CheckResult], str], AgentReport]


def _with_hidden(case: Case, tree: CanonicalTree) -> CanonicalTree:
    graded = CanonicalTree.from_dir(case.repo_dir)
    for path, data in tree.patch().files.items():
        graded.write(path, data, before_sha256=graded.base_sha256(path))
    for hidden in sorted(case.hidden_dir.rglob("*.js")):
        rel = hidden.relative_to(case.hidden_dir).as_posix()
        graded.write(rel, hidden.read_bytes(), before_sha256=graded.base_sha256(rel))
    graded.deps_snapshot = tree.deps_snapshot
    return graded


def run_case(
    case: Case, agent: Agent, *, provider: str, model: str, effort: str, pricing_version: str, image: str, work: Path
) -> RunRecord:
    run_id = f"bench-{case.case_id[:20]}-{secrets.token_hex(3)}"
    started = datetime.now(UTC)
    tree = CanonicalTree.from_dir(case.repo_dir)
    counter = {"n": 0}

    def run_check(t: CanonicalTree = tree) -> CheckResult:
        counter["n"] += 1
        return checks.run_check(t, run_id=run_id, check_no=counter["n"], image=image, command=TEST_CMD)

    try:
        installed = checks.install(tree, run_id=run_id, image=image, snapshot_dir=work / run_id)
        if not installed.passed:
            raise RuntimeError(f"{case.case_id}: install failed: {installed.output_tail[-500:]}")
        before = run_check()
        report = (
            AgentReport("not_run", reasons=["nothing_to_fix"])
            if before.passed
            else agent(case, tree, run_check, before.output_tail)
        )
        patch = tree.patch().files
        after = run_check() if patch else None
        base_files = {p: (case.repo_dir / p).read_bytes() for p in patch if (case.repo_dir / p).is_file()}
        risk = decide(
            patch_integrity.check(base_files, dict(patch)),
            base_files,
            patch,
            [Bump(case.package, case.old_version, case.new_version)],
        )
        findings = [str(f.code) for f in risk.reasons]
        findings += [str(f.code) for f in importers.check(case.repo_dir, set(patch), [case.package])]
        gates = report.outcome == "done" and after is not None and after.passed and not findings
        hidden: bool | None = None
        if patch and (case.kind == "repair" or gates):
            hidden = run_check(_with_hidden(case, tree)).passed if case.kind == "repair" else False
    finally:
        checks.cleanup(run_id)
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
        suite="synthetic",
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
        code_version=code_version(),
        gates=list(GATES),
    )
