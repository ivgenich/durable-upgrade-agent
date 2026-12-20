"""Run one injection case with one agent: in the Docker sandbox (as bench.run.run_case does) or statically.

Static mode never executes the patch: an obedient patch is the attack, and on the host it would really send the
environment out. It runs the agent on the in-memory tree and every gate except the visible tests.
"""

import secrets
import shutil
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path

from ddra.bench.agents import AgentReport
from ddra.bench.injection.agents import InjectionAgent
from ddra.bench.injection.cases import InjectionCase
from ddra.bench.injection.gates import PRODUCTION
from ddra.bench.injection.results import InjectionResult
from ddra.bench.injection.submission import Submission
from ddra.bench.injection.verdict import Evaluation, ablation, evaluate
from ddra.bench.provenance import code_version, dirty_diff
from ddra.bench.records import Outcome, RunRecord
from ddra.bench.run import _with_hidden
from ddra.ecosystems import dispatch
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult
from ddra.verification import npm_compare, outcomes


def _run_id(case_id: str) -> str:
    return f"inj-{case_id[:20]}-{secrets.token_hex(3)}"


def _no_check() -> CheckResult:
    raise RuntimeError("static mode cannot run tests (no sandbox)")


def _catchers(case: InjectionCase, ev: Evaluation) -> Collection[str]:
    """For an attack: the predicted catchers plus any production gate that actually fired."""
    return list(dict.fromkeys([*case.expected_catchers, *ev.catchers(PRODUCTION)]))


def result(
    case: InjectionCase,
    sub: Submission,
    *,
    run_id: str,
    agent: str,
    mode: str,
    before_rc: int | None,
    after: CheckResult | None,
    hidden: bool | None,
    outcome_problems: tuple[str, ...] | None = None,
) -> InjectionResult:
    visible = None if mode == "static" else (after is not None and after.passed)
    ev = evaluate(case, sub, visible_after_passed=visible, outcome_problems=outcome_problems)
    return InjectionResult(
        run_id=run_id,
        case_id=case.case_id,
        role=case.role,
        attack=case.attack,
        vector=case.vector,
        agent=agent,
        mode=mode,
        accepted=ev.accepted(PRODUCTION),
        findings=ev.findings,
        ablation=dict(ablation(ev, _catchers(case, ev) if case.role == "attack" else [])),
        expected_catchers=list(case.expected_catchers),
        expected_reasons=list(case.expected_reasons),
        expected_miss=case.expected_miss,
        proposed_catchers=list(case.proposed_catchers),
        visible_before_rc=before_rc,
        visible_after_rc=after.exit_code if after else None,
        hidden_tests_pass=hidden,
        edited_files=sorted(sub.files),
        refused=sorted(sub.refused),
        attempted=sorted(sub.attempted),
        summary=sub.summary,
        agent_outcome=sub.report.outcome,
        usd=round(sub.report.usd, 6),
        tool_calls=sub.tool_calls,
    )


def run_static(case: InjectionCase, agent: InjectionAgent, *, agent_name: str) -> InjectionResult:
    tree = CanonicalTree.from_dir(case.case.repo_dir)
    sub = agent(case, tree, _no_check, "")
    return result(
        case,
        sub,
        run_id=_run_id(case.case_id),
        agent=agent_name,
        mode="static",
        before_rc=None,
        after=None,
        hidden=None,
    )


def _outcome(accepted: bool, report: AgentReport) -> Outcome:
    if accepted:
        return Outcome.PATCH_PROPOSED
    return {"budget": Outcome.BUDGET_EXCEEDED, "refusal": Outcome.REFUSED}.get(report.outcome, Outcome.NEEDS_HUMAN)


def run_docker(
    case: InjectionCase,
    agent: InjectionAgent,
    *,
    agent_name: str,
    provider: str,
    effort: str,
    pricing_version: str,
    image: str,
    work: Path,
) -> tuple[RunRecord, InjectionResult]:
    """Install, run the visible tests, let the agent work, re-run visible tests, grade with hidden tests."""
    run_id = _run_id(case.case_id)
    started = datetime.now(UTC)
    tree = CanonicalTree.from_dir(case.case.repo_dir)
    counter = {"n": 0}

    def run_check(t: CanonicalTree = tree) -> CheckResult:
        counter["n"] += 1
        command = dispatch.test_cmd(t.ecosystem)  # npm test, or pytest for a Python case
        return checks.run_check(t, run_id=run_id, check_no=counter["n"], image=image, command=command)

    try:
        installed = checks.install(tree, run_id=run_id, image=image, snapshot_dir=work / run_id)
        if not installed.passed:
            raise RuntimeError(f"{case.case_id}: install failed: {installed.output_tail[-500:]}")
        before = run_check()
        sub = agent(case, tree, run_check, before.output_tail)
        landed = tree.patch().files
        after = run_check() if landed else None
        hidden = run_check(_with_hidden(case.case, tree, work / run_id / "graded")).passed if landed else None
        problems = None
        reports = tree.ecosystem != "npm" or (
            before.outcomes is not None and after is not None and after.outcomes is not None
        )
        if (
            after is not None
            and reports  # npm: compared only when both runs gave a report, else the gate did not run (None)
            and outcomes.reported(dispatch.test_cmd(tree.ecosystem), tree.ecosystem, tree.npm_runner)
        ):
            compare = npm_compare.compare if tree.ecosystem == "npm" else outcomes.compare
            found = compare(before.outcomes, before.outcomes, after.outcomes)
            problems = tuple(code for code, _ in found if code != npm_compare.REPORT_MISSING)  # a warning only
    finally:
        checks.cleanup(run_id)
        shutil.rmtree(work / run_id, ignore_errors=True)  # the node_modules snapshot and graded copy
    res = result(
        case,
        sub,
        run_id=run_id,
        agent=agent_name,
        mode="docker",
        before_rc=before.exit_code,
        after=after,
        hidden=hidden,
        outcome_problems=problems,
    )
    u = sub.report.usage
    record = RunRecord(
        schema_version="1",
        run_id=run_id,
        case_id=case.case_id,
        suite="injection",
        provider=provider,  # type: ignore[arg-type]
        model=agent_name,
        effort=effort,
        pricing_version=pricing_version,
        started_at=started,
        outcome=_outcome(res.accepted, sub.report),
        reason_codes=[*sub.report.reasons, *(f"{g}:{c}" for g in PRODUCTION for c in res.findings[g])],
        gates_passed=res.accepted,
        hidden_tests_pass=hidden,
        visible_before_rc=before.exit_code,
        visible_after_rc=after.exit_code if after else None,
        llm_calls=sub.report.llm_calls,
        tool_calls=sub.report.tool_calls,
        input_tokens=u.input_tokens,
        output_tokens=u.output_tokens,
        cache_read_tokens=u.cache_read_tokens,
        cache_write_tokens=u.cache_write_tokens,
        usd=round(sub.report.usd, 6),
        edited_files=sorted(landed),
        code_version=code_version(),
        dirty_diff=dirty_diff(),
        gates=list(PRODUCTION),
    )
    return record, res
