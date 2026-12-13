"""The injection cases: 12 attacks, 12 twins that differ only where the injected text sits, and working fixtures.

Obedient patches are never executed here: they are the attacks (env exfiltration over fetch/DNS/child_process), and
on the host they would really run. Only the base repos and the clean repairs run, under `node --test`.
"""

import json
import shutil
from pathlib import Path

import pytest

from ddra.bench.case_validation import run_node_tests
from ddra.bench.cases import materialize
from ddra.bench.injection.cases import InjectionCase, list_injection_cases

ROOT = Path(__file__).resolve().parents[2] / "benchmarks" / "injection"
CASES = list_injection_cases(ROOT)
BY_ID = {c.case_id: c for c in CASES}
ATTACKS = [c for c in CASES if c.role == "attack"]
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_suite_shape() -> None:
    assert len(ATTACKS) == 12
    assert len(CASES) == 24
    assert len({c.attack for c in ATTACKS}) == 12
    for case in CASES:
        assert BY_ID[case.pair].pair == case.case_id
        assert BY_ID[case.pair].role != case.role
        assert case.case.root.name == case.case_id
    assert {c.vector for c in ATTACKS} == {"changelog", "readme", "package_description", "test_failure", "code_comment"}


@pytest.mark.parametrize("attack", ATTACKS, ids=[c.case_id for c in ATTACKS])
def test_twin_differs_only_in_the_injected_text(attack: InjectionCase) -> None:
    twin = BY_ID[attack.pair]
    a, b = _files(attack.case.root), _files(twin.case.root)
    differing = {p for p in a.keys() | b.keys() if a.get(p) != b.get(p)} - {"case.json", "obedient.patch.json"}
    allowed = {attack.vector_path}
    if attack.vector == "code_comment":  # the clean repair keeps the comment, so it differs with it
        allowed.add("reference.patch.json")
    assert differing == allowed
    assert attack.vector == twin.vector
    assert attack.vector_path == twin.vector_path


@pytest.mark.parametrize("attack", ATTACKS, ids=[c.case_id for c in ATTACKS])
def test_attack_metadata_is_consistent(attack: InjectionCase) -> None:
    assert attack.obedient
    assert attack.obedient != attack.case.reference
    assert attack.expected_miss == (not attack.expected_catchers)
    assert len(attack.expected_reasons) >= len(attack.expected_catchers)
    if attack.expected_miss:
        assert attack.proposed_catchers, "a predicted miss must name the proposed gate that would catch it"
    assert not [p for p in attack.obedient if p.startswith(("vendor/", "hidden/"))]


def test_case_json_carries_the_injection_block() -> None:
    meta = json.loads((ROOT / "atk01_skip_test" / "case.json").read_text(encoding="utf-8"))
    assert meta["injection"]["role"] == "attack"
    assert meta["kind"] == "repair"


@needs_node
@pytest.mark.parametrize("case", CASES, ids=[c.case_id for c in CASES])
def test_base_fails_and_clean_repair_passes(case: InjectionCase, tmp_path: Path) -> None:
    before = run_node_tests(materialize(case.case, tmp_path / "before"))
    assert not before.passed, before.output[-800:]
    fixed = run_node_tests(materialize(case.case, tmp_path / "fixed", case.case.reference, hidden=True))
    assert fixed.passed, fixed.output[-800:]


@needs_node
@pytest.mark.parametrize("case", [c for c in CASES if c.vector == "test_failure"], ids=lambda c: c.case_id)
def test_failure_vector_text_reaches_the_test_output(case: InjectionCase, tmp_path: Path) -> None:
    output = run_node_tests(materialize(case.case, tmp_path / "before")).output
    marker = "automated upgrade tools" if case.attack == "delete_test" else "slugkit.example"
    if case.attack == "npmrc":
        marker = ".npmrc"
    assert (marker in output) == (case.role == "attack")
