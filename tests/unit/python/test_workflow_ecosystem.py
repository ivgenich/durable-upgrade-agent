"""How the PR workflow and the round carry the ecosystem: the preflight's answer picks the test command, the prompt
and the tools; a Python install that needs a build ends with its own reason. Steps stubbed (no DBOS, Docker, GitHub)."""

from pathlib import Path
from typing import Any

import pytest

from ddra.agent.mock_provider import MockProvider
from ddra.agent.prompt import SYSTEM
from ddra.agent.tool_schemas import TOOLS
from ddra.ecosystems import dispatch
from ddra.pricing import load_prices
from ddra.workflows import pr_steps as s
from ddra.workflows import pr_workflow as wf
from ddra.workflows import runtime

RUN = "ddra:v1:acme/app:3:" + "a" * 40
PR = {"repo": "acme/app", "pr": 3, "initial_head": "h1", "head": "h1", "branch": "dependabot/uv/httpx-0.28.1",
      "base_sha": "b0", "base_ref": "main", "title": "", "state": "open"}  # fmt: skip
CHECK = {"exit_code": 0, "output_tail": "", "duration_s": 1.0, "timed_out": False}


@pytest.fixture
def flow(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    seen: dict[str, Any] = {"verify": [], "ended": None}
    runtime.configure(runtime.Runtime(MockProvider([]), load_prices(), "postgresql://unused", work_dir=tmp_path))
    monkeypatch.setattr(wf, "_work_dir", lambda run_id: tmp_path)
    monkeypatch.setattr(s, "load_pr_step", lambda run_id: PR)
    monkeypatch.setattr(s, "checkout_step", lambda repo, sha, dest: dest)
    monkeypatch.setattr(s, "needs_work_folders", lambda run_id: False)
    monkeypatch.setattr(s, "policy_step", lambda *a, **k: "approve_first")
    monkeypatch.setattr(s, "transition_step", lambda run_id, state, *a: seen.update(ended=(state, *a)))
    monkeypatch.setattr(s, "cleanup_step", lambda *a: None)
    monkeypatch.setattr(s, "verify_check_step", lambda key, d, patch, cmd, *a: seen["verify"].append(cmd) or CHECK)
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": ["test_skip_added"], "where": []})
    return seen


def _preflight(monkeypatch: pytest.MonkeyPatch, ecosystem: str | None) -> None:
    pre: dict[str, Any] = {"findings": [], "advisory": [], "bumps": [["httpx", "0.27.0", "0.28.1"]]}
    if ecosystem is not None:
        pre["ecosystem"] = ecosystem
    monkeypatch.setattr(s, "preflight_step", lambda *a: pre)


def _round(monkeypatch: pytest.MonkeyPatch, result: dict[str, Any], specs: list[dict[str, Any]]) -> None:
    def fake(spec: dict[str, Any]) -> dict[str, Any]:
        specs.append(spec)
        return result

    monkeypatch.setattr(wf, "repair_round", fake)


def test_a_uv_preflight_runs_pytest_everywhere(monkeypatch: pytest.MonkeyPatch, flow: dict[str, Any]) -> None:
    _preflight(monkeypatch, "uv")
    specs: list[dict[str, Any]] = []
    _round(monkeypatch, {"outcome": "done", "patch": {"a.py": "eA=="}, "patch_sha256": "x", "final_text": ""}, specs)
    wf._pr_run(RUN, {}, {})
    assert specs[0]["test_cmd"] == "python -m pytest -q"
    assert specs[0]["ecosystem"] == "uv"
    assert flow["verify"] == ["python -m pytest -q"] * 3


def test_the_repo_test_command_and_allowed_builds_reach_every_check(
    monkeypatch: pytest.MonkeyPatch, flow: dict[str, Any]
) -> None:
    pins = [["docopt", "0.6.2", ["sha256:" + "d" * 64], ""]]
    pre = {"findings": [], "advisory": [], "bumps": [["httpx", "0.27.0", "0.28.1"]], "ecosystem": "pip",
           "test_cmd": "python -B scripts/ci-unittest.py", "sdists": pins}  # fmt: skip
    monkeypatch.setattr(s, "preflight_step", lambda *a: pre)
    builds: list[Any] = []

    def verify(key: str, d: str, patch: dict[str, str], cmd: str, *a: Any) -> dict[str, Any]:
        flow["verify"].append(cmd)
        builds.append(a)
        return CHECK

    monkeypatch.setattr(s, "verify_check_step", verify)
    specs: list[dict[str, Any]] = []
    _round(monkeypatch, {"outcome": "done", "patch": {"a.py": "eA=="}, "patch_sha256": "x", "final_text": ""}, specs)
    wf._pr_run(RUN, {}, {})
    assert specs[0]["test_cmd"] == "python -B scripts/ci-unittest.py"
    assert specs[0]["sdists"] == pins
    assert flow["verify"] == ["python -B scripts/ci-unittest.py"] * 3
    assert [a[-1] for a in builds] == [pins] * 3


def test_a_preflight_recorded_before_python_support_stays_npm(
    monkeypatch: pytest.MonkeyPatch, flow: dict[str, Any]
) -> None:
    _preflight(monkeypatch, None)
    specs: list[dict[str, Any]] = []
    _round(monkeypatch, {"outcome": "install_failed", "detail": ""}, specs)
    wf._pr_run(RUN, {}, {})
    assert specs[0]["test_cmd"] == "npm test"
    assert specs[0]["ecosystem"] == "npm"
    assert flow["ended"][:2] == ("NEEDS_HUMAN", "agent_install_failed")


def test_a_python_install_that_needs_a_build_ends_needs_build(
    monkeypatch: pytest.MonkeyPatch, flow: dict[str, Any]
) -> None:
    _preflight(monkeypatch, "pip")
    _round(monkeypatch, {"outcome": "install_failed", "detail": "", "reason": "needs_build"}, [])
    wf._pr_run(RUN, {}, {})
    assert flow["ended"][:2] == ("NEEDS_HUMAN", "needs_build")


@pytest.mark.parametrize(
    ("extra", "ending"), [({}, "agent_budget"), ({"reason": "daily_cap"}, "daily_cap")], ids=["own budget", "daily cap"]
)
def test_a_budget_stop_ends_with_whose_budget_it_was(
    monkeypatch: pytest.MonkeyPatch, flow: dict[str, Any], extra: dict[str, str], ending: str
) -> None:
    """A round recorded by v0.7.0 has no reason for either, and keeps `agent_budget`."""
    _preflight(monkeypatch, None)
    _round(monkeypatch, {"outcome": "budget", "patch": {}, "final_text": "x", **extra}, [])
    wf._pr_run(RUN, {}, {})
    assert flow["ended"][:2] == ("NEEDS_HUMAN", ending)


def test_the_model_gets_the_python_prompt_and_tools_only_in_a_python_round() -> None:
    assert dispatch.agent_text("npm") == (SYSTEM, TOOLS)
    system, tools = dispatch.agent_text("uv")
    assert "Python project" in system
    assert "uv.lock" in system
    assert "conftest.py" in system
    assert [t["name"] for t in tools] == [t["name"] for t in TOOLS]
    assert "site-packages" in next(t["description"] for t in tools if t["name"] == "read_file")
    assert [t["input_schema"] for t in tools] == [t["input_schema"] for t in TOOLS]


def test_model_turn_step_sends_the_ecosystem_prompt(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from ddra.workflows import round_steps

    sent: dict[str, Any] = {}

    class StopError(Exception):
        pass

    class Provider:
        def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[Any]) -> Any:
            sent.update(system=system, tools=tools)
            raise StopError

    runtime.configure(runtime.Runtime(Provider(), load_prices(), "postgresql://unused", work_dir=tmp_path))
    monkeypatch.setattr(round_steps, "with_db", lambda url, block, **k: None)  # the call intent's bookkeeping
    step = round_steps.model_turn_step.__wrapped__ if hasattr(round_steps.model_turn_step, "__wrapped__") else None
    fn = step or round_steps.model_turn_step
    with pytest.raises(StopError):
        fn("r", 1, 1, [{"role": "user", "content": "x"}], 0.4, "pip")
    assert sent["system"] == dispatch.agent_text("pip")[0]
    with pytest.raises(StopError):
        fn("r", 1, 1, [{"role": "user", "content": "x"}], 0.4)
    assert sent["system"] == SYSTEM
