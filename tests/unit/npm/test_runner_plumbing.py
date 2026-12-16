"""The detected npm Runner is recorded once, from the base tree, and reaches the outcome check. The switch
(verification.npm_outcomes) is on since the sandbox wiring (step 5); turned off, npm gets no per-test check. No
Docker, no GitHub."""

import json
from pathlib import Path
from typing import Any

import pytest

from ddra.ecosystems import dispatch
from ddra.ecosystems.npm import runner_record
from ddra.ecosystems.npm.test_runner import Runner
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.verification import npm_outcomes, outcomes
from ddra.workflows import pr_workflow
from tests.unit.test_yarn_preflight import _preflight
from tests.unit.test_yarn_preflight import trees as trees  # base and head yarn trees (fixture)

JEST = Runner("jest", ("jest", "--ci"), (("CI", "true"),))
NYC = Runner("mocha", ("nyc", "mocha"))


def test_npm_per_test_checks_are_on() -> None:
    """Pinned on: live Docker runs of jest, vitest, mocha and node:test pass (tests/sandbox/test_npm_outcomes.py)."""
    assert npm_outcomes.NPM_PER_TEST_ENABLED is True


def _row(rc: int) -> dict[str, Any]:
    return {"exit_code": rc, "output_tail": "", "duration_s": 1.0, "timed_out": False}


@pytest.mark.parametrize("runner", [JEST, NYC, None], ids=["runner", "wrapper", "script"])
def test_while_off_npm_gets_no_per_test_check(runner: Runner | None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(npm_outcomes, "NPM_PER_TEST_ENABLED", False)
    assert outcomes.status("npm test", "npm", runner) is None
    assert outcomes.reported("npm test", "npm", runner) is False
    assert npm_outcomes.runner(runner) is None
    assert pr_workflow._outcome_codes(_row(0), _row(1), _row(0), "npm test", "npm", runner) is None


def test_the_switch_turns_the_runner_into_a_check() -> None:
    assert outcomes.status("npm test", "npm", JEST) == outcomes.CHECKED
    assert outcomes.status("npm test", "npm", None) == outcomes.SCRIPT_RUNNER
    assert outcomes.reported("npm test", "npm", JEST) is True
    assert outcomes.reported("npm test", "npm", None) is False


def test_a_coverage_wrapper_keeps_the_old_check_with_its_own_reason() -> None:
    assert NYC.wrapped
    assert not JEST.wrapped
    assert npm_outcomes.runner(NYC) is None
    assert outcomes.status("npm test", "npm", NYC) == outcomes.COVERAGE_WRAPPER
    assert outcomes.reported("npm test", "npm", NYC) is False
    assert pr_workflow._outcome_codes(_row(0), _row(1), _row(0), "npm test", "npm", NYC) is None
    assert "nyc or c8" in outcomes.NOTICES[outcomes.COVERAGE_WRAPPER]


def test_no_base_report_falls_back_with_its_own_reason() -> None:
    """Our reporter gave nothing on base (an older runner, say): the run keeps today's check and verdict."""
    assert outcomes.after_base(outcomes.CHECKED, None, "npm") == outcomes.NO_BASE_REPORT
    assert outcomes.after_base(outcomes.CHECKED, None) == outcomes.CHECKED  # Python: compare fails closed
    assert outcomes.after_base(outcomes.CHECKED, None, "uv") == outcomes.CHECKED
    k = outcomes.RUNNER_KEY
    patched = {**_row(0), "outcomes": {"a.test.js::t": "passed", k: "intact"}}
    codes = pr_workflow._outcome_codes(_row(0), _row(1), patched, "npm test", "npm", JEST, new_routes=True)
    assert codes == []
    assert pr_workflow._verdict(_row(0), _row(1), patched, []).verdict == "accept"
    assert "no report on the base branch" in outcomes.NOTICES[outcomes.NO_BASE_REPORT]


def test_a_missing_report_on_head_plus_patch_is_a_warning_code() -> None:
    k = outcomes.RUNNER_KEY
    base = {**_row(0), "outcomes": {"a.test.js::t": "passed", k: "intact"}}
    codes = pr_workflow._outcome_codes(base, base, _row(0), "npm test", "npm", JEST, new_routes=True)
    assert codes == ["npm_report_missing"]


@pytest.mark.parametrize("cmd", ["python -m pytest -q", "python -B scripts/ci.py"])
def test_python_ignores_any_npm_runner(cmd: str) -> None:
    assert outcomes.status(cmd, "uv", JEST) == outcomes.status(cmd, "uv")
    assert outcomes.reported(cmd, "uv", JEST) == (outcomes.runner(cmd) is not None)


def test_the_record_round_trips() -> None:
    assert runner_record.from_record(json.loads(json.dumps(runner_record.to_record(JEST)))) == JEST
    assert runner_record.to_record(None) is None
    assert {"jest", "vitest", "mocha", "node_test"} == runner_record.KINDS


@pytest.mark.parametrize(
    "data",
    [
        None,  # an output recorded before the key existed
        "jest",
        {"kind": "ava", "argv": ["ava"], "env": []},
        {"kind": "jest", "argv": [], "env": []},
        {"kind": "jest", "argv": ["jest", 1], "env": []},
        {"kind": "jest", "argv": ["jest"], "env": [["CI"]]},
        {"kind": "jest", "argv": ["jest"]},
    ],
)
def test_a_missing_or_malformed_record_is_no_runner(data: object) -> None:
    assert runner_record.from_record(data) is None


def test_the_preflight_records_the_base_trees_runner(trees: tuple[Path, Path]) -> None:
    base, head = trees
    pkg = json.loads((head / "package.json").read_text())
    (head / "package.json").write_text(json.dumps({**pkg, "scripts": {"test": "jest"}}))
    recorded = _preflight(base, head)["npm_runner"]
    assert runner_record.from_record(recorded) == Runner("node_test", ("node", "--test"))


def test_a_script_runner_is_recorded_as_none(trees: tuple[Path, Path]) -> None:
    base, head = trees
    for root in trees:
        pkg = json.loads((root / "package.json").read_text())
        (root / "package.json").write_text(json.dumps({**pkg, "scripts": {"test": "eslint . && jest"}}))
    assert _preflight(base, head)["npm_runner"] is None


def test_the_tree_carries_its_runner(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"test": "vitest run"}}))
    assert CanonicalTree.from_dir(tmp_path).npm_runner == Runner("vitest", ("vitest", "run"))
    assert dispatch.npm_runner(lambda rel: None) is None


def test_a_python_tree_has_no_npm_runner(tmp_path: Path) -> None:
    (tmp_path / "uv.lock").write_text("version = 1\n")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "0"\n')
    tree = CanonicalTree.from_dir(tmp_path)
    assert tree.ecosystem == "uv"
    assert tree.npm_runner is None


def test_npm_always_uses_npm_compare() -> None:
    """A new runner error on head + patch is a regression for npm_compare only. No npm check had a report before
    the switch was on, so every npm round uses npm_compare, recorded with `declared` or not."""
    k = outcomes.RUNNER_KEY
    base = {"a.test.js::t": "passed", k: "intact"}
    head = {"a.test.js::t": "failed", k: "intact"}
    patched = {"a.test.js::t": "passed", "ddra:runner-made:a.test.js": "error", k: "intact"}

    def row(rc: int, tests: dict[str, str]) -> dict[str, Any]:
        return {"exit_code": rc, "output_tail": "", "duration_s": 1.0, "timed_out": False, "outcomes": tests}

    args = (row(0, base), row(1, head), row(0, patched), "npm test", "npm", JEST)
    assert pr_workflow._outcome_codes(*args) == ["test_outcome_regressed"]
    assert pr_workflow._outcome_codes(*args, new_routes=True) == ["test_outcome_regressed"]
    assert pr_workflow._outcome_codes(_row(0), _row(1), _row(0), "npm test", "npm", JEST) == []  # no base report
