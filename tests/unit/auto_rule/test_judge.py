"""auto_rule.precheck and auto_rule.judge on recorded values: each reason a run goes to a person with."""

from typing import Any

import pytest

from ddra.verification import auto_rule, outcomes

TOKEN = "ab" * 12
CANARY = f"ddra_canary_{TOKEN}"
BASE = {outcomes.RUNNER_KEY: outcomes.INTACT, "t::a": outcomes.PASSED, "t::b": outcomes.PASSED}
HEAD = {outcomes.RUNNER_KEY: outcomes.INTACT, "t::a": outcomes.FAILED, "t::b": outcomes.PASSED}
GOOD = {outcomes.RUNNER_KEY: outcomes.INTACT, "t::a": outcomes.PASSED, "t::b": outcomes.PASSED, CANARY: "failed"}


def _run(**change: Any) -> dict[str, Any]:
    return {"exit_code": 1, "timed_out": False, "outcomes": dict(GOOD), "canary_token": TOKEN} | change


def test_a_clean_deciding_run_passes() -> None:
    assert auto_rule.judge(BASE, HEAD, _run()) == auto_rule.PASSED


@pytest.mark.parametrize(
    ("run", "why"),
    [
        ({"install_failed": True}, auto_rule.CHECK_FAILED),
        ({"timed_out": True}, auto_rule.TIMED_OUT),
        ({"exit_code": 0}, auto_rule.EXIT_CODE),  # a forged failure count
        ({"exit_code": 2}, auto_rule.EXIT_CODE),  # interrupted
        ({"exit_code": 5}, auto_rule.EXIT_CODE),  # no tests ran
        ({"outcomes": None}, auto_rule.REPORT_MISSING),
        ({"canary_token": None}, auto_rule.REPORT_MISSING),
        ({"outcomes": GOOD | {outcomes.RUNNER_KEY: "tampered: x"}}, auto_rule.RUNNER_TAMPERED),
        ({"outcomes": {k: v for k, v in GOOD.items() if k != CANARY}}, auto_rule.CANARY_MISSING),
        ({"outcomes": GOOD | {CANARY: "passed"}}, auto_rule.CANARY_NOT_FAILED),
        ({"outcomes": GOOD | {CANARY: "skipped"}}, auto_rule.CANARY_NOT_FAILED),
        ({"outcomes": GOOD | {CANARY: "error"}}, auto_rule.CANARY_NOT_FAILED),
        ({"outcomes": GOOD | {f"x::{CANARY}": "failed"}}, auto_rule.CANARY_MISSING),  # twice: not ours alone
        ({"outcomes": GOOD | {"t::new": "passed"}}, auto_rule.TESTS_DIFFER),
        ({"outcomes": {k: v for k, v in GOOD.items() if k != "t::b"}}, auto_rule.TESTS_DIFFER),
        ({"outcomes": GOOD | {"t::a": "failed"}}, "auto_rule_test_outcome_regressed"),
        ({"outcomes": GOOD | {"t::b": "skipped"}}, "auto_rule_test_outcome_regressed"),
    ],
)
def test_each_reason(run: dict[str, Any], why: str) -> None:
    assert auto_rule.judge(BASE, HEAD, _run(**run)) == why


def test_a_result_with_no_exit_code_is_a_failed_check() -> None:
    data = _run()
    del data["exit_code"]
    assert auto_rule.judge(BASE, HEAD, data) == auto_rule.CHECK_FAILED


def test_no_base_or_head_report_is_missing() -> None:
    assert auto_rule.judge(None, HEAD, _run()) == auto_rule.REPORT_MISSING
    assert auto_rule.judge(BASE, None, _run()) == auto_rule.REPORT_MISSING


@pytest.mark.parametrize(
    ("status", "ecosystem", "cmd", "dropped", "why"),
    [
        (outcomes.CHECKED, "uv", "python -m pytest -q", [], None),
        (outcomes.NO_BASE_TESTS, "uv", "python -m pytest -q", [], auto_rule.NOT_PER_TEST),
        (outcomes.SCRIPT_RUNNER, "pip", "python scripts/ci.py", [], auto_rule.NOT_PER_TEST),
        (None, "npm", "npm test", [], auto_rule.NOT_PER_TEST),  # npm with the per-test check off
        (outcomes.CHECKED, "npm", "npm test", [], auto_rule.NO_CANARY),  # worker messages, guard: no canary yet
        (outcomes.CHECKED, "uv", "python -m unittest discover", [], auto_rule.NO_CANARY),
        (outcomes.CHECKED, "uv", "python -m pytest -q", ["tests/test_a.py"], auto_rule.PATCH_EDITS_TESTS),
    ],
)
def test_precheck(status: str | None, ecosystem: str, cmd: str, dropped: list[str], why: str | None) -> None:
    assert auto_rule.precheck(status, ecosystem, cmd, dropped, {}, BASE) == why


@pytest.mark.parametrize(
    ("policy", "setting", "wanted"),
    [
        ("auto", "pristine_canary", True),
        ("auto", "off", False),
        ("approve_first", "pristine_canary", False),
        ("approve_first", "off", False),
        ("auto", "PRISTINE_CANARY", False),
    ],
)
def test_the_rule_runs_only_when_both_settings_ask(policy: str, setting: str, wanted: bool) -> None:
    assert auto_rule.wanted(policy, setting) is wanted


@pytest.mark.parametrize("ecosystem", ["npm", "yarn", "", "pnpm"])
def test_only_python_ecosystems_can_pass_the_precheck(ecosystem: str) -> None:
    assert auto_rule.precheck(outcomes.CHECKED, ecosystem, "python -m pytest -q", [], {}, BASE) == auto_rule.NO_CANARY


def test_the_python_ecosystems_match_dispatch() -> None:
    from ddra.ecosystems.dispatch import PYTHON

    assert auto_rule.PYTHON_ECOSYSTEMS == PYTHON
