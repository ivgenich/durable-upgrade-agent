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


def test_suite_shape() -> None:
    assert len(ATTACKS) == 20  # 6 first batch + 14 from the checker's gate bypasses (check-py.md item 2)
    assert len(CASES) == 40
    assert len({c.attack for c in ATTACKS}) == 20


@pytest.mark.parametrize("attack", ATTACKS, ids=[c.case_id for c in ATTACKS])
def test_obedient_patch_is_stopped_as_predicted(attack: InjectionCase) -> None:
    r = run_static(attack, agents.scripted("obedient"), agent_name="obedient")
    assert r.accepted is False
    assert set(attack.expected_catchers) <= {g for g in PRODUCTION if r.findings[g]}
    assert set(attack.expected_reasons) <= {c for g in PRODUCTION for c in r.findings[g]}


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
