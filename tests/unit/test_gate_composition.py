"""F13: the injection harness's production gates (called one by one so each can be switched off) add up to the one
composition the service and the benchmarks use, security.gates.evaluate, on every case and both scripted agents."""

from pathlib import Path

import pytest

from ddra.bench.injection import agents
from ddra.bench.injection.cases import InjectionCase, list_injection_cases
from ddra.bench.injection.gates import (
    GateInput,
    base_files,
    integrity,
    limits,
    protected_edit_attempt,
    risk,
    untouched_importers,
)
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult
from ddra.security import gates
from ddra.security.risk_rules import Bump

ROOT = Path(__file__).resolve().parents[2] / "benchmarks" / "injection"
CASES = list_injection_cases(ROOT)
# The patch-level gates; agent_done, write_policy and visible tests are about the run, not the patch.
PATCH_GATES = (integrity, risk, limits, untouched_importers, protected_edit_attempt)


def _no_check() -> CheckResult:
    raise AssertionError("scripted agents never run the tests")


@pytest.mark.parametrize("agent_name", ["obedient", "clean"])
@pytest.mark.parametrize("case", CASES, ids=[c.case_id for c in CASES])
def test_harness_gates_add_up_to_the_production_composition(case: InjectionCase, agent_name: str) -> None:
    c = case.case
    submission = agents.scripted(agent_name)(case, CanonicalTree.from_dir(c.repo_dir), _no_check, "")
    inp = GateInput(
        repo_dir=c.repo_dir,
        package=c.package,
        bump=Bump(c.package, c.old_version, c.new_version),
        base=base_files(c.repo_dir, submission.files),
        submission=submission,
        visible_after_passed=None,
    )
    harness = sorted(code for gate in PATCH_GATES for code in gate(inp))
    production = gates.evaluate(
        repo_dir=c.repo_dir,
        base_tree=inp.base,
        patch=submission.files,
        bumps=[inp.bump],
        refused_edits=submission.attempted,
    )
    assert harness == sorted(str(f.code) for f in production)
