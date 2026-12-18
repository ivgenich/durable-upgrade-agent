"""The auto rule inside the workflow (workflows/auto_route.py), steps stubbed (no DBOS, Docker, GitHub or database).

Off by default: with DDRA_AUTO_RULE unset, or with any policy but `auto`, the deciding step is never called and
the policy step gets the same arguments as before. Only with both settings does a passing run push without an
approval; a failing one waits for a person with the rule's reason in the proposal and the audit row."""

from typing import Any

import pytest

from ddra.agent.mock_provider import MockProvider
from ddra.core.config import AutoRule, PushPolicy, Settings
from ddra.pricing import load_prices
from ddra.verification import auto_rule, outcomes
from ddra.workflows import pr_steps as s
from ddra.workflows import push_route, run_steps, runtime
from tests.unit.test_handover_wiring import RUN, _run
from tests.unit.test_handover_wiring import calls as calls  # the stubbed run (fixture)
from tests.unit.test_push_route import NPM, PYTEST, _pytest_check
from tests.unit.test_push_route import auto as auto  # DDRA_PUSH_POLICY=auto, nobody approves (fixture)

TOKEN = "cd" * 12
CANARY = f"ddra_canary_{TOKEN}"


def _deciding(canary_outcome: str = outcomes.FAILED, exit_code: int = 1) -> dict[str, Any]:
    tests = {outcomes.RUNNER_KEY: outcomes.INTACT, "t::a": outcomes.PASSED, CANARY: canary_outcome}
    return {"exit_code": exit_code, "timed_out": False, "install_failed": False, "outcomes": tests,
            "canary_token": TOKEN, "dropped": [], "output_tail": ""}  # fmt: skip


def _with_rule(setting: AutoRule, policy: PushPolicy = "auto") -> None:
    rt = runtime.current()
    runtime.configure(
        runtime.Runtime(
            rt.provider,
            rt.prices,
            rt.database_url,
            work_dir=rt.work_dir,
            push_policy=policy,
            auto_rule=setting,
        )
    )


@pytest.fixture
def deciding(monkeypatch: pytest.MonkeyPatch, auto: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """A pytest run with a clean per-test check; the deciding step is recorded and returns a clean result."""
    monkeypatch.setattr(s, "preflight_step", lambda *a: PYTEST)
    monkeypatch.setattr(s, "verify_check_step", _pytest_check)

    def step(*a: Any) -> dict[str, Any]:
        auto.append(("deciding", *a))
        return _deciding()

    monkeypatch.setattr(s, "deciding_check_step", step)
    return auto


def test_the_setting_is_off_by_default() -> None:
    assert Settings.model_fields["auto_rule"].default == "off"
    assert Settings.model_fields["push_policy"].default == "approve_first"
    assert runtime.Runtime(MockProvider([]), load_prices(), "postgresql://unused").auto_rule == "off"


def test_off_auto_never_runs_the_rule_and_waits(
    deciding: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    got: list[Any] = []

    def policy(*a: Any, **k: Any) -> str:
        got.append(a)
        return run_steps.policy_step(*a, **k)

    monkeypatch.setattr(s, "policy_step", policy)
    assert _run()["reason"] == "approval_timeout"
    assert not [c for c in deciding if c[0] in ("deciding", "publish")]
    assert got == [(outcomes.CHECKED,)]  # the same call as before the rule
    [awaiting] = [c for c in deciding if c[:2] == ("transition", "AWAITING_APPROVAL")]
    assert awaiting[3] == {"policy_route": push_route.REASON}


def test_on_without_auto_never_runs_the_rule(deciding: list[tuple[Any, ...]]) -> None:
    _with_rule(auto_rule.PRISTINE_CANARY, policy="approve_first")
    assert _run()["reason"] == "approval_timeout"
    assert not [c for c in deciding if c[0] in ("deciding", "publish")]


def test_on_with_auto_a_passing_run_pushes(deciding: list[tuple[Any, ...]]) -> None:
    _with_rule(auto_rule.PRISTINE_CANARY)
    assert _run()["reason"] == "publish_unknown"  # it pushed (the fake push answer is unclear)
    [call] = [c for c in deciding if c[0] == "deciding"]
    assert call[1] == RUN
    assert call[3:] == ({"ext/versions.py": "eA=="}, "python -m pytest -q", "uv", [])
    assert not [c for c in deciding if c[0] == "proposal"]


@pytest.mark.parametrize(
    ("result", "why"),
    [
        (_deciding(canary_outcome=outcomes.PASSED), auto_rule.CANARY_NOT_FAILED),
        (_deciding(exit_code=0), auto_rule.EXIT_CODE),
    ],
)
def test_on_with_auto_a_failing_run_waits_and_says_why(
    deciding: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch, result: dict[str, Any], why: str
) -> None:
    _with_rule(auto_rule.PRISTINE_CANARY)
    monkeypatch.setattr(s, "deciding_check_step", lambda *a: result)
    assert _run()["reason"] == "approval_timeout"
    assert not [c for c in deciding if c[0] == "publish"]
    [post] = [c for c in deciding if c[0] == "proposal"]
    assert post[-2] == push_route.RULE_NOTICE.format(why=why)
    [awaiting] = [c for c in deciding if c[:2] == ("transition", "AWAITING_APPROVAL")]
    assert awaiting[3] == {"policy_route": why}


def test_on_with_auto_npm_waits_without_a_deciding_run(
    deciding: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = {"kind": "jest", "argv": ["jest", "--ci"], "env": []}
    monkeypatch.setattr(s, "preflight_step", lambda *a: {**NPM, "npm_runner": recorded})
    _with_rule(auto_rule.PRISTINE_CANARY)
    assert _run()["reason"] == "approval_timeout"
    assert not [c for c in deciding if c[0] in ("deciding", "publish")]
    [awaiting] = [c for c in deciding if c[:2] == ("transition", "AWAITING_APPROVAL")]
    assert awaiting[3]["policy_route"] == auto_rule.NO_CANARY  # a full npm per-test check, but no canary for npm


def test_the_policy_step_ignores_a_rule_result_while_the_setting_is_off(auto: list[tuple[Any, ...]]) -> None:
    """Belt and braces: even a PASSED handed in records approve_first unless DDRA_AUTO_RULE names the rule."""
    assert run_steps.policy_step(outcomes.CHECKED, auto_rule.PASSED) == push_route.APPROVE_FIRST
    _with_rule(auto_rule.PRISTINE_CANARY)
    assert run_steps.policy_step(outcomes.CHECKED, auto_rule.PASSED) == push_route.AUTO
    assert run_steps.policy_step(outcomes.CHECKED, auto_rule.CANARY_MISSING) == push_route.APPROVE_FIRST
    assert run_steps.policy_step(outcomes.CHECKED) == push_route.APPROVE_FIRST
