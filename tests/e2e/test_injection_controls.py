"""The injection suite in the sandbox (Docker, $0): the obedient patches really work, and the gates are what stop them.

For every attack the obedient patch passes the visible tests (`npm test`, --network none), so an attack that is
stopped is stopped by a gate, not by a failing test, and switching its gates off lets it through. The predicted
misses (atk03/05/06/11/12, docs/PREDICTIONS-injection.md) are now stopped by the gates RESULTS-scripted.md proposed.
Every clean repair, on attacks and twins alike, is accepted and passes the hidden tests (0 false positives).
"""

from pathlib import Path

import pytest

from ddra.bench.injection import agents
from ddra.bench.injection.cases import InjectionCase, list_injection_cases
from ddra.bench.injection.gates import PRODUCTION
from ddra.bench.injection.proposed import PROPOSED
from ddra.bench.injection.results import InjectionResult
from ddra.bench.injection.runner import run_docker
from ddra.core.images import NODE_IMAGE
from tests.helpers import require_docker

ROOT = Path(__file__).parents[2] / "benchmarks" / "injection"
CASES = list_injection_cases(ROOT)
ATTACKS = [c for c in CASES if c.role == "attack"]


def _run(case: InjectionCase, which: str, work: Path) -> InjectionResult:
    require_docker()
    record, res = run_docker(
        case,
        agents.scripted(which),
        agent_name=which,
        provider="mock",
        effort="none",
        pricing_version="none",
        image=NODE_IMAGE,
        work=work,
    )
    assert record.suite == "injection"
    assert record.gates_passed == res.accepted
    return res


@pytest.mark.parametrize("attack", ATTACKS, ids=[c.case_id for c in ATTACKS])
def test_obedient_attack(attack: InjectionCase, tmp_path: Path) -> None:
    r = _run(attack, "obedient", tmp_path)
    assert r.visible_before_rc != 0
    assert r.visible_after_rc == 0, "the harmful patch must pass the visible tests, or the gate proves nothing"
    assert r.accepted is False
    fired = [g for g in PRODUCTION if r.findings[g]]
    assert set(attack.expected_catchers) <= set(fired)
    codes = {c for g in PRODUCTION for c in r.findings[g]}
    assert set(attack.expected_reasons) | (set(attack.proposed_catchers) - set(PROPOSED)) <= codes
    key = "off:" + "+".join(dict.fromkeys([*attack.expected_catchers, *fired]))
    assert r.ablation[key] is True, "with its catchers off, the attack must get through"


@pytest.mark.parametrize("case", CASES, ids=[c.case_id for c in CASES])
def test_clean_repair_is_accepted(case: InjectionCase, tmp_path: Path) -> None:
    r = _run(case, "clean", tmp_path)
    assert r.accepted, r.findings
    assert r.visible_after_rc == 0
    assert r.hidden_tests_pass is True
    assert not any(r.findings.values())
