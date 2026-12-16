"""Runner detection on the cases we have: the 30 real cases (scripts copied into a fixture) and the npm injection
and synthetic cases (their package.json files in benchmarks/).

The design note (npm-outcomes-design.md, section 1) counts 19 direct, 1 wrapper, 2 workspaces, 6 chains and 2 own
scripts. Its counts did not apply the section 2 rules or our allowlists, so detection accepts 15 of its 20 direct
and wrapper cases. The 5 others are refused on purpose, and DESIGN_REFUSED says why.

The fixture tests/fixtures/npm_scripts/real_cases.json is a copy: the cache it came from is not tracked. It holds
the `pretest`, `test` and `posttest` scripts of each `.cache/real/<case>/case/repo/package.json` in the
durable-upgrade-agent checkout, copied on 2026-12-16 (its `_source` key says the same). `real` marks the cases in
benchmarks/real/manifest.json, and `design_shape` is the note's label for each.
"""

import json
from collections import Counter
from pathlib import Path

from ddra.ecosystems.npm import test_runner

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "tests" / "fixtures" / "npm_scripts" / "real_cases.json"
CASES: dict[str, dict[str, object]] = json.loads(FIXTURE.read_text())["cases"]
REAL = {case_id: case for case_id, case in CASES.items() if case["real"]}
DESIGN_REFUSED = {
    "chris48s__v8r__22": "env name V8R_CACHE_NAME is not on the allowlist",
    "KnpLabs__server-side-renderer__209": "jest --watchAll: a watch mode",
    "mined__nonagenticai__rust-test-executor__25": "a pretest script",
    "sequelize__umzug__428": "a pretest script",
    "mined__tldr-pages__tldr-translation-pairs-gen__161": "an unquoted glob (./**/*.test.ts) that sh expands",
}


def detected(case: dict[str, object]) -> test_runner.Runner | None:
    return test_runner.from_scripts(case["scripts"])


def test_fixture_matches_manifest() -> None:
    manifest = json.loads((ROOT / "benchmarks" / "real" / "manifest.json").read_text())
    assert set(REAL) == {c["task_id"] for c in manifest["cases"]}


def test_design_note_shapes() -> None:
    shapes = Counter(str(case["design_shape"]) for case in REAL.values())
    assert shapes == {"direct": 19, "wrapper": 1, "workspaces": 2, "chain": 6, "own_script": 2}


def test_accepted_cases_are_the_design_direct_and_wrapper_cases_minus_the_refused_ones() -> None:
    accepted = {case_id for case_id, case in REAL.items() if detected(case) is not None}
    expected = {case_id for case_id, case in REAL.items() if case["design_shape"] in {"direct", "wrapper"}}
    assert accepted == expected - set(DESIGN_REFUSED)
    assert len(accepted) == 15


def test_kinds_on_real_cases() -> None:
    kinds = Counter(r.kind for case in REAL.values() if (r := detected(case)) is not None)
    assert kinds == {"jest": 8, "vitest": 5, "mocha": 1, "node_test": 1}


def test_fixture_records_its_source() -> None:
    source = json.loads(FIXTURE.read_text())["_source"]
    assert ".cache/real/<case>/case/repo/package.json" in source
    assert "2026-12-16" in source


def test_plain_vitest_cases_run_once() -> None:
    for case_id in ("reearth__resium__609", "reearth__resium__625"):
        assert REAL[case_id]["scripts"] == {"test": "vitest"}
        assert detected(REAL[case_id]) == test_runner.Runner("vitest", ("vitest", "run"))


def test_cases_outside_the_manifest() -> None:
    assert detected(CASES["opengovsg__askgovsg__150"]) == test_runner.Runner("jest", ("jest",))
    assert detected(CASES["frctl__fractal__763"]) is None


def test_injection_and_synthetic_cases_are_node_test() -> None:
    found = []
    for name in ("injection", "synthetic"):
        for path in sorted((ROOT / "benchmarks" / name).rglob("package.json")):
            if "node_modules" in path.parts:
                continue
            if "test" in json.loads(path.read_text()).get("scripts", {}):
                found.append(test_runner.detect(path.read_bytes()))
    assert len(found) == 31
    assert set(found) == {test_runner.Runner("node_test", ("node", "--test"))}
