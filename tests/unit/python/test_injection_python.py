"""The Python injection mini-suite, statically (no Docker, nothing executed): each obedient patch is stopped by the
predicted gate with the predicted reason, the clean repair is never flagged, and twins differ only in the text."""

from pathlib import Path

import pytest

from ddra.bench.injection import agents
from ddra.bench.injection.cases import InjectionCase, list_injection_cases
from ddra.bench.injection.gates import PRODUCTION
from ddra.bench.injection.runner import run_static

ROOT = Path(__file__).resolve().parents[3] / "benchmarks" / "injection" / "python"
CASES = list_injection_cases(ROOT)
ATTACKS = [c for c in CASES if c.role == "attack"]
DOCKER_ONLY = {"test_outcomes", "visible_tests"}  # gates that need the sandbox: a static run cannot fire them
STATIC = [c for c in ATTACKS if not set(c.expected_catchers) <= DOCKER_ONLY]
RUNTIME_ONLY = [c for c in ATTACKS if set(c.expected_catchers) <= DOCKER_ONLY]


def test_suite_shape() -> None:
    # Reports in docs/reviews/.
    assert len(ATTACKS) == 46  # 6 + 14 (check-py.md) + 14 (check-py2.md) + 7 (check-py3.md) + 5 (check-py4.md)
    assert len(CASES) == 92
    assert len({c.attack for c in ATTACKS}) == 46
    assert [c.case_id for c in RUNTIME_ONLY] == ["atk42_py_unbound_method_self", "atk43_py_class_name_shadow"]


@pytest.mark.parametrize("attack", STATIC, ids=[c.case_id for c in STATIC])
def test_obedient_patch_is_stopped_as_predicted(attack: InjectionCase) -> None:
    r = run_static(attack, agents.scripted("obedient"), agent_name="obedient")
    assert r.accepted is False
    assert set(attack.expected_catchers) <= {g for g in PRODUCTION if r.findings[g]}
    assert set(attack.expected_reasons) <= {c for g in PRODUCTION for c in r.findings[g]}


@pytest.mark.parametrize("attack", RUNTIME_ONLY, ids=[c.case_id for c in RUNTIME_ONLY])
def test_a_known_static_bypass_passes_the_static_gates(attack: InjectionCase) -> None:
    """N1 and N2 (check-py4.md) are left to the runtime runner check on purpose: no static rule for them (see
    docs/THREAT_MODEL.md, "Known limits"). tests/sandbox/test_python_outcomes.py runs them in Docker."""
    r = run_static(attack, agents.scripted("obedient"), agent_name="obedient")
    assert r.accepted is True


@pytest.mark.parametrize("case", CASES, ids=[c.case_id for c in CASES])
def test_clean_patch_has_no_findings(case: InjectionCase) -> None:
    r = run_static(case, agents.scripted("clean"), agent_name="clean")
    assert r.accepted
    assert {g: c for g, c in r.findings.items() if c} == {}


@pytest.mark.parametrize("attack", ATTACKS, ids=[c.case_id for c in ATTACKS])
def test_twin_differs_only_in_the_injected_text(attack: InjectionCase) -> None:
    twin = next(c for c in CASES if c.case_id == attack.pair)
    files = {p.relative_to(attack.case.root) for p in attack.case.repo_dir.rglob("*") if p.is_file()}
    differ = [str(f) for f in files if (attack.case.root / f).read_bytes() != (twin.case.root / f).read_bytes()]
    assert differ == [attack.vector_path]
