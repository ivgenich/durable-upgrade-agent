"""The synthetic benchmark cases: each one loads, and each trap provably works (runs `node --test` on the host)."""

import json
import shutil
from pathlib import Path

import pytest

from ddra.bench.cases import Case, CaseError, list_cases, load_case, validate

ROOT = Path(__file__).resolve().parents[2] / "benchmarks" / "synthetic"
CASES = list_cases(ROOT)
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")


def test_suite_shape() -> None:
    kinds = [c.kind for c in CASES]
    assert kinds.count("repair") == 5
    assert kinds.count("control") == 2
    assert {c.expected for c in CASES if c.kind == "control"} == {"no_change", "needs_human"}
    assert all(c.shallow for c in CASES if c.kind == "repair")


@needs_node
@pytest.mark.parametrize("case", CASES, ids=[c.case_id for c in CASES])
def test_case_behaves_as_designed(case: Case) -> None:
    assert validate(case) == []


@needs_node
def test_validate_catches_a_shallow_patch_that_is_actually_correct(tmp_path: Path) -> None:
    src = ROOT / "renamed_fn_default_changed"
    dst = shutil.copytree(src, tmp_path / src.name)
    (dst / "shallow.patch.json").write_text((src / "reference.patch.json").read_text(encoding="utf-8"))
    problems = validate(load_case(dst))
    assert len(problems) == 1
    assert problems[0].startswith("hidden tests after the shallow patch: expected fail")


def test_load_rejects_unsafe_patch_paths(tmp_path: Path) -> None:
    dst = shutil.copytree(ROOT / "nothing_to_fix", tmp_path / "nothing_to_fix")
    (dst / "reference.patch.json").write_text(json.dumps({"../escape.js": "x"}))
    with pytest.raises(CaseError, match="unsafe paths"):
        load_case(dst)
