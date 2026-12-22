"""`auto` is turned off for every ecosystem (workflows/push_route.py): under DDRA_PUSH_POLICY=auto every run posts
a proposal and waits for approval, with the notice and the audit's `policy_route`. A run that recorded `auto` before
this change still replays it. Steps stubbed except the policy step (no DBOS, Docker, GitHub or database)."""

import inspect
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ddra.agent.mock_provider import MockProvider
from ddra.core.repo_settings import RepoEntry, RepoPolicy
from ddra.pricing import load_prices
from ddra.verification import outcomes
from ddra.workflows import github_steps, push_route, run_steps, runtime
from ddra.workflows import pr_steps as s
from tests.unit.test_handover_wiring import PRE, _run
from tests.unit.test_handover_wiring import calls as calls  # the stubbed run (fixture)

NPM = {"findings": [], "advisory": [], "bumps": [["js-yaml", "3.14.1", "4.1.0"]], "ecosystem": "npm"}
YARN = {k: v for k, v in NPM.items() if k != "ecosystem"}  # a yarn v1 preflight names no ecosystem: npm
PYTEST = {**PRE, "ecosystem": "uv", "test_cmd": "python -m pytest -q"}
UNITTEST = {**PRE, "ecosystem": "uv", "test_cmd": "python -m unittest"}


@pytest.mark.parametrize(
    ("policy", "test_outcomes", "recorded", "why"),
    [
        ("auto", outcomes.CHECKED, "approve_first", push_route.REASON),  # pytest, unittest: forgeable report
        ("auto", None, "approve_first", push_route.REASON),  # npm and yarn
        ("auto", outcomes.SCRIPT_RUNNER, "approve_first", push_route.REASON),
        ("auto", outcomes.NO_BASE_TESTS, "approve_first", push_route.REASON),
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

    def propose(*a: Any, **_k: Any) -> int:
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


@pytest.mark.parametrize(
    ("pre", "checks", "notice"),
    [
        (PYTEST, True, push_route.NOTICE),
        (UNITTEST, True, push_route.NOTICE),
        (NPM, False, f"{outcomes.SCRIPT_RUNNER_NOTICE} {push_route.NOTICE}"),  # no npm_runner recorded
        (YARN, False, f"{outcomes.SCRIPT_RUNNER_NOTICE} {push_route.NOTICE}"),
        (PRE, False, f"{outcomes.SCRIPT_RUNNER_NOTICE} {push_route.NOTICE}"),
    ],
    ids=["python-pytest", "python-unittest", "npm", "yarn", "script-runner"],
)
def test_auto_takes_the_approval_route_for_every_runner(
    monkeypatch: pytest.MonkeyPatch, auto: list[tuple[Any, ...]], pre: dict[str, Any], checks: bool, notice: str
) -> None:
    """auto is off: a clean run of each kind posts a proposal with the notice, records why, and pushes nothing."""
    monkeypatch.setattr(s, "preflight_step", lambda *a: pre)
    if checks:
        monkeypatch.setattr(s, "verify_check_step", _pytest_check)
    assert _run()["reason"] == "approval_timeout"
    assert not [c for c in auto if c[0] == "publish"]
    [post] = [c for c in auto if c[0] == "proposal"]
    assert post[-2] == notice
    [awaiting] = [c for c in auto if c[:2] == ("transition", "AWAITING_APPROVAL")]
    assert awaiting[3] == {"policy_route": "auto_disabled_forgeable_checks"}


def test_a_recorded_auto_still_pushes_on_replay(monkeypatch: pytest.MonkeyPatch, auto: list[tuple[Any, ...]]) -> None:
    """Replay: a run that recorded `auto` before auto was turned off follows its recorded route and pushes."""
    monkeypatch.setattr(s, "preflight_step", lambda *a: PYTEST)
    monkeypatch.setattr(s, "verify_check_step", _pytest_check)
    monkeypatch.setattr(s, "policy_step", lambda *a, **k: "auto")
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
    monkeypatch.setattr(s, "policy_step", lambda *a, **k: "approve_first")
    assert _run()["reason"] == "approval_timeout"  # proposed
    assert [c for c in auto if c[0] == "proposal"]
    assert not [c for c in auto if c[0] == "publish"]


def _zero_base_tests(key: str, *a: Any) -> dict[str, Any]:
    """Base passes with no test at all (a filter that matches nothing); t::a fails on head and passes with the
    patch. The comparison is clean, with nothing checked."""
    if key.endswith(":base"):
        return {**_ok(), "outcomes": {outcomes.RUNNER_KEY: outcomes.INTACT}}
    return _pytest_check(key, *a)


@pytest.mark.parametrize(
    ("checked", "base", "route_status"),
    [
        (outcomes.CHECKED, {outcomes.RUNNER_KEY: outcomes.INTACT, "t::a": outcomes.PASSED}, outcomes.CHECKED),
        (outcomes.CHECKED, {outcomes.RUNNER_KEY: outcomes.INTACT}, outcomes.NO_BASE_TESTS),
        (outcomes.CHECKED, {"t::a": outcomes.SKIPPED, "t::b": outcomes.XFAILED}, outcomes.NO_BASE_TESTS),
        (outcomes.CHECKED, {outcomes.RUNNER_KEY: outcomes.PASSED}, outcomes.NO_BASE_TESTS),  # not a test
        (outcomes.CHECKED, None, outcomes.CHECKED),  # no report: the verdict blocks it (test_report_missing)
        (outcomes.SCRIPT_RUNNER, None, outcomes.SCRIPT_RUNNER),
        (None, {"t::a": outcomes.PASSED}, None),  # npm: no per-test check, whatever the base
    ],
)
def test_a_run_counts_as_checked_only_when_a_test_passed_on_base(
    checked: str | None, base: dict[str, str] | None, route_status: str | None
) -> None:
    assert outcomes.after_base(checked, base) == route_status


def test_no_base_tests_is_not_checked_for_the_route() -> None:
    assert push_route.decide("auto", outcomes.NO_BASE_TESTS) == "approve_first"
    assert push_route.reason("auto", outcomes.NO_BASE_TESTS) == push_route.REASON


def test_pytest_with_no_test_on_base_under_auto_waits_for_approval(
    monkeypatch: pytest.MonkeyPatch, auto: list[tuple[Any, ...]]
) -> None:
    monkeypatch.setattr(s, "preflight_step", lambda *a: PYTEST)
    monkeypatch.setattr(s, "verify_check_step", _zero_base_tests)
    assert _run()["reason"] == "approval_timeout"  # proposed, never pushed
    assert not [c for c in auto if c[0] == "publish"]
    [post] = [c for c in auto if c[0] == "proposal"]
    assert post[-2] == f"{outcomes.NO_BASE_TESTS_NOTICE} {push_route.NOTICE}"
    [verifying] = [c for c in auto if c[:2] == ("transition", "VERIFYING")]
    assert verifying[3] == {"test_outcomes": outcomes.CHECKED}  # recorded before the checks ran
    [awaiting] = [c for c in auto if c[:2] == ("transition", "AWAITING_APPROVAL")]
    assert awaiting[3] == {"policy_route": push_route.REASON, "test_outcomes": outcomes.NO_BASE_TESTS}


def test_pytest_with_no_test_on_base_under_approve_first_says_why(
    monkeypatch: pytest.MonkeyPatch, auto: list[tuple[Any, ...]]
) -> None:
    monkeypatch.setattr(s, "preflight_step", lambda *a: PYTEST)
    monkeypatch.setattr(s, "verify_check_step", _zero_base_tests)
    rt = runtime.current()
    runtime.configure(runtime.Runtime(rt.provider, rt.prices, rt.database_url, work_dir=rt.work_dir))
    assert runtime.current().push_policy == "approve_first"
    assert _run()["reason"] == "approval_timeout"
    [post] = [c for c in auto if c[0] == "proposal"]
    assert post[-2] == outcomes.NO_BASE_TESTS_NOTICE
    [awaiting] = [c for c in auto if c[:2] == ("transition", "AWAITING_APPROVAL")]
    assert awaiting[3] == {"test_outcomes": outcomes.NO_BASE_TESTS}


def test_the_policy_step_gets_the_status_after_the_base_check(
    monkeypatch: pytest.MonkeyPatch, auto: list[tuple[Any, ...]]
) -> None:
    """The normal pytest run: the policy step still gets `per_test`; auto is off, so it waits for approval."""
    got: list[Any] = []
    monkeypatch.setattr(s, "preflight_step", lambda *a: PYTEST)
    monkeypatch.setattr(s, "verify_check_step", _pytest_check)

    def policy(*a: Any, **k: Any) -> str:
        got.append(a)
        return run_steps.policy_step(*a, **k)

    monkeypatch.setattr(s, "policy_step", policy)
    assert _run()["reason"] == "approval_timeout"
    assert got == [(outcomes.CHECKED,)]
    [verifying] = [c for c in auto if c[:2] == ("transition", "VERIFYING")]
    assert verifying[3] == {"test_outcomes": outcomes.CHECKED}


def test_npm_with_a_recorded_runner_still_waits_for_approval(
    monkeypatch: pytest.MonkeyPatch, auto: list[tuple[Any, ...]]
) -> None:
    """A detected Runner makes the run `per_test`; the checks here carry no report (as with an older runner), so
    the run falls back to the old check with its notice, and auto is off either way."""
    recorded = {"kind": "jest", "argv": ["jest", "--ci"], "env": []}
    monkeypatch.setattr(s, "preflight_step", lambda *a: {**NPM, "npm_runner": recorded})
    assert _run()["reason"] == "approval_timeout"
    assert not [c for c in auto if c[0] == "publish"]
    [verifying] = [c for c in auto if c[:2] == ("transition", "VERIFYING")]
    assert verifying[3] == {"test_outcomes": outcomes.CHECKED}
    [awaiting] = [c for c in auto if c[:2] == ("transition", "AWAITING_APPROVAL")]
    assert awaiting[3] == {"policy_route": push_route.REASON, "test_outcomes": outcomes.NO_BASE_REPORT}
    [post] = [c for c in auto if c[0] == "proposal"]
    assert post[-2] == f"{outcomes.NO_BASE_REPORT_NOTICE} {push_route.NOTICE}"


def test_npm_with_a_coverage_wrapper_says_so(monkeypatch: pytest.MonkeyPatch, auto: list[tuple[Any, ...]]) -> None:
    recorded = {"kind": "mocha", "argv": ["nyc", "mocha"], "env": []}
    monkeypatch.setattr(s, "preflight_step", lambda *a: {**NPM, "npm_runner": recorded})
    assert _run()["reason"] == "approval_timeout"
    [verifying] = [c for c in auto if c[:2] == ("transition", "VERIFYING")]
    assert verifying[3] == {"test_outcomes": outcomes.COVERAGE_WRAPPER}
    [post] = [c for c in auto if c[0] == "proposal"]
    assert post[-2] == f"{outcomes.COVERAGE_WRAPPER_NOTICE} {push_route.NOTICE}"


@pytest.mark.parametrize("policy", ["AUTO", "approve-first", "", "auto ", "anything"])
def test_an_unexpected_policy_value_takes_the_approval_route(policy: str) -> None:
    assert push_route.decide(policy, outcomes.CHECKED) == push_route.APPROVE_FIRST


@pytest.mark.parametrize(("extra", "pushed"), [(["acme-updates[bot]"], True), (None, False)])
def test_auto_does_not_push_for_a_bot_taken_off_the_list(
    monkeypatch: pytest.MonkeyPatch, auto: list[tuple[Any, ...]], tmp_path: Path, extra: list[str] | None, pushed: bool
) -> None:
    """No approval is read on the `auto` route, so the PR read right before the push checks the author. The real
    pr_head_step, with the settings as they are now."""
    bot = {"login": "acme-updates[bot]", "type": "Bot"}
    pull = {"user": bot, "head": {"sha": "h1"}, "state": "open", "mergeable": True}
    github: Any = lambda _repo: SimpleNamespace(get=lambda _path: pull)  # noqa: E731
    policy = RepoPolicy(repos={"acme/app": RepoEntry(extra_update_bots=extra)}, names=("acme/app",))
    runtime.configure(
        runtime.Runtime(MockProvider([]), load_prices(), "unused", github=github, work_dir=tmp_path, repo_policy=policy)
    )
    monkeypatch.setattr(s, "pr_head_step", inspect.unwrap(github_steps.pr_head_step))
    monkeypatch.setattr(s, "preflight_step", lambda *a: PYTEST)
    monkeypatch.setattr(s, "verify_check_step", _pytest_check)
    monkeypatch.setattr(s, "policy_step", lambda *a, **k: "auto")
    assert _run()["reason"] == ("publish_unknown" if pushed else "not_a_bump_pr")
    assert bool([c for c in auto if c[0] == "publish"]) is pushed
