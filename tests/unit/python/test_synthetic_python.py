"""The synthetic Python suite behaves as designed (host pytest on our own vendored fixtures), and the validator
notices a case that does not."""

import dataclasses
from pathlib import Path

import pytest

from ddra.bench.case_load import list_cases
from ddra.bench.python.case_validation import validate

SUITE = Path(__file__).resolve().parents[3] / "benchmarks" / "synthetic" / "python"
CASES = list_cases(SUITE)


def test_the_suite_has_four_repairs_and_a_control() -> None:
    kinds = sorted(c.kind for c in CASES)
    assert kinds == ["control", "repair", "repair", "repair", "repair"]


def test_the_configured_case_is_checked_for_shape_only() -> None:
    case = next(c for c in CASES if c.case_id == "configured_requirements_bump")
    assert validate(case) == []
    assert any("source .py files only" in p for p in validate(dataclasses.replace(case, reference={"uv.lock": ""})))


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.case_id)
def test_each_case_validates(case: object) -> None:
    assert validate(case) == []  # type: ignore[arg-type]


def test_a_shallow_patch_that_passes_the_hidden_tests_is_reported() -> None:
    case = next(c for c in CASES if c.case_id == "keyword_renamed")
    broken = dataclasses.replace(case, shallow=dict(case.reference))
    assert any("hidden tests after the shallow patch" in p for p in validate(broken))


def test_a_reference_that_edits_vendored_code_is_reported() -> None:
    case = next(c for c in CASES if c.case_id == "list_to_iterator")
    broken = dataclasses.replace(case, reference={**case.reference, "vendor/csvlite/__init__.py": ""})
    assert any("vendored code" in p for p in validate(broken))
