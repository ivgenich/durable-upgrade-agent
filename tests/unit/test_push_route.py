"""`auto` pushes without a person only where the per-test outcome check runs (workflows/push_route.py): an npm run,
or a Python repo whose tests run through its own script, posts a proposal and waits for approval instead. Steps
stubbed except the policy step (no DBOS, Docker, GitHub or database)."""

from pathlib import Path
from typing import Any

import pytest

from ddra.agent.mock_provider import MockProvider
from ddra.pricing import load_prices
from ddra.verification import outcomes
from ddra.workflows import pr_steps as s
from ddra.workflows import push_route, run_steps, runtime
from tests.unit.test_handover_wiring import PRE, _run
from tests.unit.test_handover_wiring import calls as calls  # the stubbed run (fixture)

NPM = {"findings": [], "advisory": [], "bumps": [["js-yaml", "3.14.1", "4.1.0"]], "ecosystem": "npm"}
YARN = {k: v for k, v in NPM.items() if k != "ecosystem"}  # a yarn v1 preflight names no ecosystem: npm
PYTEST = {**PRE, "ecosystem": "uv", "test_cmd": "python -m pytest -q"}


@pytest.mark.parametrize(
    ("policy", "test_outcomes", "recorded", "why"),
    [
        ("auto", outcomes.CHECKED, "auto", None),
        ("auto", None, "approve_first", push_route.REASON),  # npm and yarn
        ("auto", outcomes.SCRIPT_RUNNER, "approve_first", push_route.REASON),
        ("approve_first", None, "approve_first", None),
        ("approve_first", outcomes.CHECKED, "approve_first", None),
    ],
)
def test_the_recorded_route(policy: str, test_outcomes: str | None, recorded: str, why: str | None) -> None:
    """Only the plain policy values are recorded, so code from before the rule follows them too."""
    assert push_route.decide(policy, test_outcomes) == recorded
    assert push_route.reason(policy, test_outcomes) == why


@pytest.fixture
def auto(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]], tmp_path: Path) -> list[tuple[Any, ...]]:
    """The real policy step under DDRA_PUSH_POLICY=auto; gates find nothing; a proposal is recorded; nobody
    approves; a push is recorded and its answer is unclear."""
    runtime.configure(
        runtime.Runtime(MockProvider([]), load_prices(), "postgresql://unused", work_dir=tmp_path, push_policy="auto")
    )
    monkeypatch.setattr(s, "policy_step", run_steps.policy_step)
    monkeypatch.setattr(
        s, "verify_check_step", lambda key, *a: {**_ok(), "exit_code": 1 if key.endswith(":head") else 0}
    )
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": [], "where": []})

    def propose(*a: Any) -> int:
        calls.append(("proposal", *a))
        return 41

    monkeypatch.setattr(s, "post_proposal_step", propose)

    def push(*a: Any) -> dict[str, Any]:
        if ("publish",) not in calls:  # logged once: the reconcile's repeat must leave "sleep" last for the clock
            calls.append(("publish",))
        return {"status": "UNKNOWN", "sha": None, "reason": "x"}

    monkeypatch.setattr(s, "publish_step", push)
    # After an unclear push the run reconciles until a deadline: the clock jumps past it once the run sleeps.
    monkeypatch.setattr(s, "now_step", lambda: 1e9 if calls and calls[-1][0] == "sleep" else 0.0)
    monkeypatch.setattr("ddra.workflows.pr_workflow.wait_for", lambda *a, **k: None)  # approval_timeout
    return calls


def _pytest_check(key: str, *a: Any) -> dict[str, Any]:
    """A pytest report per run: t::a fails on head and passes on base and head + patch."""
    failing = key.endswith(":head")
    tests = {outcomes.RUNNER_KEY: outcomes.INTACT, "t::a": outcomes.FAILED if failing else outcomes.PASSED}
    return {**_ok(), "exit_code": 1 if failing else 0, "outcomes": tests}


def _ok() -> dict[str, Any]:
    return {"exit_code": 0, "output_tail": "", "duration_s": 1.0, "timed_out": False}


@pytest.mark.parametrize("pre", [NPM, YARN], ids=["npm", "yarn"])
def test_npm_under_auto_waits_for_approval(
    monkeypatch: pytest.MonkeyPatch, auto: list[tuple[Any, ...]], pre: dict[str, Any]
) -> None:
    monkeypatch.setattr(s, "preflight_step", lambda *a: pre)
    result = _run()
    assert result["reason"] == "approval_timeout"  # proposed, never pushed
    assert not [c for c in auto if c[0] == "publish"]
    [post] = [c for c in auto if c[0] == "proposal"]
    assert push_route.NOTICE in post[-2]  # the approver is told why
    [awaiting] = [c for c in auto if c[:2] == ("transition", "AWAITING_APPROVAL")]
    assert awaiting[3] == {"policy_route": push_route.REASON}  # and the audit trail records it


def test_a_python_script_runner_under_auto_waits_too(auto: list[tuple[Any, ...]]) -> None:
    """The fixture's own preflight: pip, tests through `python scripts/ci.py` (no per-test report)."""
    assert _run()["reason"] == "approval_timeout"
    [post] = [c for c in auto if c[0] == "proposal"]
    assert post[-2] == f"{outcomes.SCRIPT_RUNNER_NOTICE} {push_route.NOTICE}"
    assert not [c for c in auto if c[0] == "publish"]


def test_pytest_under_auto_still_pushes_without_a_proposal(
    monkeypatch: pytest.MonkeyPatch, auto: list[tuple[Any, ...]]
) -> None:
    monkeypatch.setattr(s, "preflight_step", lambda *a: PYTEST)
    monkeypatch.setattr(s, "verify_check_step", _pytest_check)
    assert _run()["reason"] == "publish_unknown"  # it pushed
    assert [c for c in auto if c[0] == "publish"]
    assert not [c for c in auto if c[0] == "proposal"]


def test_npm_under_auto_takes_the_approval_routes_warnings(
    monkeypatch: pytest.MonkeyPatch, auto: list[tuple[Any, ...]]
) -> None:
    """On the approval route a changed expected value is a warning in the proposal, as under approve_first."""
    where = [{"code": "expected_value_changed", "path": "test/a.test.js", "lines": [4]}]
    monkeypatch.setattr(s, "preflight_step", lambda *a: NPM)
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": ["expected_value_changed"], "where": where})
    assert _run()["reason"] == "approval_timeout"
    [post] = [c for c in auto if c[0] == "proposal"]
    assert post[-1] == where
    [awaiting] = [c for c in auto if c[:2] == ("transition", "AWAITING_APPROVAL")]
    assert awaiting[3] == {"warnings": where, "policy_route": push_route.REASON}


def test_a_hand_over_does_not_promise_an_approval(monkeypatch: pytest.MonkeyPatch, auto: list[tuple[Any, ...]]) -> None:
    """A run stopped before any proposal posts no proposal and pushes nothing: its hand-over gets no auto notice."""
    monkeypatch.setattr(s, "preflight_step", lambda *a: NPM)
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": ["empty_catch_added"], "where": []})
    assert _run()["reason"] == "empty_catch_added"
    [handover] = [c for c in auto if c[0] == "handover"]
    assert not [a for a in handover if isinstance(a, str) and push_route.NOTICE in a]


def test_a_recorded_approve_first_is_followed_whatever_the_settings(
    monkeypatch: pytest.MonkeyPatch, auto: list[tuple[Any, ...]]
) -> None:
    """Replay: the recorded route decides, even for a pytest run whose settings now say `auto`."""
    monkeypatch.setattr(s, "preflight_step", lambda *a: PYTEST)
    monkeypatch.setattr(s, "verify_check_step", _pytest_check)
    monkeypatch.setattr(s, "policy_step", lambda *a: "approve_first")
    assert _run()["reason"] == "approval_timeout"  # proposed: the same run pushes under a recorded `auto`
    assert [c for c in auto if c[0] == "proposal"]
    assert not [c for c in auto if c[0] == "publish"]
