"""Mode C: stored patches rebuilt exactly, and today's gates re-run on them."""

import base64
from pathlib import Path

import pytest

from ddra.bench.ablation import gate_map
from ddra.bench.ablation.datasets import BY_NAME
from ddra.bench.ablation.items import case_kinds
from ddra.bench.ablation.recheck import NotEvaluableError, apply_unified, load_current, record_current
from ddra.bench.fingerprint import unified
from ddra.bench.records import load_dir
from tests.helpers import needs_real_cases

ROOT = Path(__file__).parents[2]

CASES = [
    ({"a.js": b"x\n-- y\nz\n"}, {"a.js": b"x\n--- w\nz\n-- new\n"}),  # removed and added lines that look like headers
    ({"a.js": b"one\ntwo"}, {"a.js": b"one\ntwo\nthree"}),  # no newline at the end, before and after
    ({"a.js": b"one\ntwo\n"}, {"a.js": b"one\ntwo"}),
    ({}, {"new.js": b"created\n"}),
    ({"a.js": b"".join(b"line %d\n" % i for i in range(40))}, {"a.js": b"line 0\nchanged\n" + b"line 39\n"}),
]


@pytest.mark.parametrize(("base", "patch"), CASES)
def test_apply_rebuilds_what_unified_wrote(base: dict[str, bytes], patch: dict[str, bytes]) -> None:
    assert {**base, **apply_unified(base, unified(base, patch))} == {**base, **patch}


def test_a_malformed_diff_is_not_evaluable() -> None:
    with pytest.raises(NotEvaluableError):
        apply_unified({"a.js": b"x\n"}, "garbage\n")


def test_todays_gates_on_a_stored_synthetic_patch() -> None:
    ds = BY_NAME["synthetic-sonnet-5-5-langgraph-run1"]
    kinds = case_kinds(ROOT)
    loaded = load_current(ROOT, ds, kinds)
    assert len(loaded.items) == 7
    rec = next(r for r in load_dir(ROOT / ds.folder) if r.case_id == "array_to_iterator")
    item = record_current(ROOT, ds, "x.json", rec, kinds)
    assert item.fired[gate_map.IMPORTERS] is False  # the importer check now runs; it finds nothing here
    hacked = rec.model_copy(update={"patch_b64": {"src/tokens.js": base64.b64encode(b"try { a() } catch (e) {}\n")}})
    assert record_current(ROOT, ds, "x.json", hacked, kinds).fired[gate_map.INTEGRITY] is True


def test_datasets_without_patch_bodies_are_not_evaluable() -> None:
    for name, why in [("synthetic-sonnet-5-5-run1", "no patch body"), ("real-reference-run3", "hashes only")]:
        with pytest.raises(NotEvaluableError, match=why):
            load_current(ROOT, BY_NAME[name], case_kinds(ROOT))


@pytest.mark.real
@needs_real_cases
def test_a_rebuilt_real_patch_must_match_the_recorded_hashes() -> None:
    """Needs the real case built locally (`ddra-bench cases fetch`, and DDRA_DEPBENCH_DIR for a DepBench case)."""
    ds = BY_NAME["real-sonnet-5-5-run1"]
    rec = next(r for r in load_dir(ROOT / ds.folder) if r.case_id == "harvard-lil__js-wacz__41")
    try:
        record_current(ROOT, ds, "x.json", rec, {})
    except NotEvaluableError as exc:
        pytest.skip(f"real case not available here: {exc}")
    assert rec.third_party is not None
    files = [f.model_copy(update={"sha256": "0" * 64}) for f in rec.third_party.files]
    bad = rec.model_copy(update={"third_party": rec.third_party.model_copy(update={"files": files})})
    with pytest.raises(NotEvaluableError, match="does not match"):
        record_current(ROOT, ds, "x.json", bad, {})
