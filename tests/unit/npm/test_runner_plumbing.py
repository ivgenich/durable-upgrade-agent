"""The detected npm Runner is recorded once, from the base tree, and reaches the outcome check; npm per-test checks
stay off (verification.npm_outcomes) until the reporters exist. No Docker, no GitHub."""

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


def test_npm_per_test_checks_are_off() -> None:
    """Pinned off: steps 3 to 5 flip it, together with this test."""
    assert npm_outcomes.NPM_PER_TEST_ENABLED is False


@pytest.mark.parametrize("runner", [JEST, None], ids=["runner", "script"])
def test_while_off_npm_gets_no_per_test_check(runner: Runner | None) -> None:
    assert outcomes.status("npm test", "npm", runner) is None
    assert outcomes.reported("npm test", "npm", runner) is False
    assert npm_outcomes.runner(runner) is None
    assert npm_outcomes.instrument("npm test", runner) == "npm test"


def test_while_off_the_verdict_needs_no_npm_report() -> None:
    def row(rc: int) -> dict[str, Any]:
        return {"exit_code": rc, "output_tail": "", "duration_s": 1.0, "timed_out": False}

    assert pr_workflow._outcome_codes(row(0), row(1), row(0), "npm test", "npm", JEST) is None
    assert pr_workflow._verdict(row(0), row(1), row(0), []).verdict == "accept"


def test_the_switch_alone_turns_the_runner_into_a_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(npm_outcomes, "NPM_PER_TEST_ENABLED", True)
    assert outcomes.status("npm test", "npm", JEST) == outcomes.CHECKED
    assert outcomes.status("npm test", "npm", None) == outcomes.SCRIPT_RUNNER
    assert outcomes.reported("npm test", "npm", JEST) is True
    assert outcomes.reported("npm test", "npm", None) is False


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


def test_npm_compare_is_used_only_for_a_round_recorded_with_the_new_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    """A new runner error on head + patch is a regression for npm_compare only; outcomes.compare (the old route)
    does not see it. So an older round record replays with the comparison it had."""
    monkeypatch.setattr(npm_outcomes, "NPM_PER_TEST_ENABLED", True)
    k = outcomes.RUNNER_KEY
    base = {"a.test.js::t": "passed", k: "intact"}
    head = {"a.test.js::t": "failed", k: "intact"}
    patched = {"a.test.js::t": "passed", "ddra:runner-made:a.test.js": "error", k: "intact"}

    def row(rc: int, tests: dict[str, str]) -> dict[str, Any]:
        return {"exit_code": rc, "output_tail": "", "duration_s": 1.0, "timed_out": False, "outcomes": tests}

    args = (row(0, base), row(1, head), row(0, patched), "npm test", "npm", JEST)
    assert pr_workflow._outcome_codes(*args) == []
    assert pr_workflow._outcome_codes(*args, new_routes=True) == ["test_outcome_regressed"]
