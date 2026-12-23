"""A refused key, account or model ends the round at once with its own reason, and the PR's run with it."""

from dataclasses import dataclass
from typing import Any, cast

import anthropic
import httpx
import pytest
from dbos import DBOS, SetWorkflowID

from ddra.agent.provider import Turn
from ddra.workflows import pr_steps as s
from ddra.workflows import pr_workflow as wf
from ddra.workflows import round_steps
from ddra.workflows.durable_retry import ModelRefusedError
from ddra.workflows.repair_round import repair_round
from tests.integration.test_repair_round import RUN_ID, Env, _run
from tests.integration.test_repair_round import env as env  # the fixture

pytestmark = pytest.mark.integration
SECRET = "sk-ant-not-a-real-key"


@dataclass
class Refusing:
    status: int = 401
    kind: str = "authentication_error"
    cls: type[anthropic.APIStatusError] = anthropic.AuthenticationError
    message: str = f"invalid x-api-key {SECRET}"
    calls: int = 0

    def complete(self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> Turn:
        self.calls += 1
        req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
        body = {"type": "error", "error": {"type": self.kind, "message": self.message}}
        raise self.cls(self.message, response=cast(Any, httpx.Response(self.status, request=req)), body=body)


def _intent(env: Env) -> Any:
    return env.conn.execute("SELECT state FROM call_intents WHERE run_id = %s", (RUN_ID,)).fetchall()


def _names(workflow_id: str) -> list[str]:
    return [st["function_name"].rsplit(".", 1)[-1] for st in DBOS.list_workflow_steps(workflow_id)]


def test_a_dead_key_ends_the_round_at_once_and_releases_the_intent(env: Env) -> None:
    model = Refusing()
    env.configure(model)
    with pytest.raises(ModelRefusedError) as info:
        _run(env.spec(), "round-refused")
    assert (info.value.reason, str(info.value)) == ("model_refused", "AuthenticationError")
    assert model.calls == 1
    names = _names("round-refused")
    assert names.count("model_turn_step") == 1
    assert "DBOS.sleep" not in names
    assert "sleep" not in names
    assert env.usage() == []
    assert _intent(env) == [("open",)]  # as for any unpaid call: room is held again, nothing is orphaned


def test_a_bad_request_of_this_run_stays_a_bug(env: Env) -> None:
    env.configure(Refusing(400, "invalid_request_error", anthropic.BadRequestError, "prompt is too long"))
    with pytest.raises(anthropic.BadRequestError):
        _run(env.spec(), "round-bad-request")


def _pr_run(env: Env, monkeypatch: pytest.MonkeyPatch, workflow_id: str) -> tuple[dict[str, Any], list[Any]]:
    """The real pr_run around a real child round; only the steps before the round are left out."""
    spec = env.spec()
    posts: list[Any] = []

    def inner(run_id: str, posted: dict[str, Any], seen: dict[str, Any]) -> dict[str, Any]:
        seen.update(head_dir=spec["repo_dir"], repo="o/r", number=1)
        return repair_round(spec)

    monkeypatch.setattr(wf, "_pr_run", inner)

    def post(*args: Any) -> str:
        posts.append(args)
        return "CONFIRMED"

    monkeypatch.setattr(s, "handover_comment_step", post)
    with SetWorkflowID(workflow_id):
        result: dict[str, Any] = DBOS.start_workflow(wf.pr_run, RUN_ID).get_result()
    return result, posts


def test_the_pr_run_ends_model_refused_with_no_comment_and_no_message(
    env: Env,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The error crosses from the child workflow's record to pr_run."""
    env.configure(Refusing())
    result, posts = _pr_run(env, monkeypatch, RUN_ID)
    assert (result["state"], result["reason"], posts) == ("FAILED", "model_refused", [])
    row = env.conn.execute("SELECT string_agg(data::text, ' ') FROM audit_events").fetchone()
    assert row is not None
    kept = str(row[0])
    assert "model_refused" in kept
    assert SECRET not in kept
    assert "x-api-key" not in kept
    # What docs/RUNBOOK.md tells the operator to look for in the log.
    assert f"run {RUN_ID}: model_refused; ending the run" in caplog.text
    assert "ModelRefusedError: AuthenticationError" in caplog.text
    assert SECRET not in caplog.text


def test_a_step_recorded_by_v070_replays_to_its_old_ending(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """v0.7.0 recorded the API's own error in the model step. A replay under this code makes no call and raises it."""
    model = Refusing()
    env.configure(model)
    with monkeypatch.context() as old:
        old.setattr(round_steps, "concerns_account", lambda _exc: False)
        with pytest.raises(anthropic.AuthenticationError):
            _run(env.spec(), "round-v070")
    step = next(
        st["function_id"] for st in DBOS.list_workflow_steps("round-v070")
        if st["function_name"].endswith("model_turn_step")
    )  # fmt: skip
    with pytest.raises(Exception) as info:  # noqa: PT011 - the type is what is checked
        DBOS.fork_workflow("round-v070", step + 1).get_result()
    assert wf._error_reason(info.value) == ("internal_error:AuthenticationError", False)
    assert model.calls == 1
