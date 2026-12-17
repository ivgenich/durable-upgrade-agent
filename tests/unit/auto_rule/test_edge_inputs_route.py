"""The release-notes edge-input gate in the workflow (workflows/edge_steps.py), steps stubbed (no DBOS, Docker,
GitHub or database). Evidence, not a guard: under approve_first its state only changes the card. Under `auto`
with the rule on, a FAILED or INCONCLUSIVE gate sends the run to a person before the deciding run."""

from typing import Any

import pytest

from ddra.approval import evidence_card
from ddra.sandbox.docker_host import DockerUnavailableError
from ddra.verification import auto_rule
from ddra.workflows import pr_steps as s
from ddra.workflows import push_route, run_steps
from tests.unit.auto_rule.test_workflow_wiring import _with_rule
from tests.unit.auto_rule.test_workflow_wiring import deciding as deciding  # pytest run, clean deciding step (fixture)
from tests.unit.test_handover_wiring import PATCH, RUN, _run
from tests.unit.test_handover_wiring import calls as calls  # the stubbed run (fixture)
from tests.unit.test_push_route import auto as auto  # DDRA_PUSH_POLICY=auto, nobody approves (fixture)


def _edge(state: str, *verdicts: str) -> dict[str, Any]:
    cases = [{"source": {"version": "3.0.0", "line": 4, "breaking": False, "call": "slugify('x')"},
              "classification": v, "reason": "r"} for v in verdicts]  # fmt: skip
    return {"state": state, "reason": f"{len(cases)} edge inputs", "notes_findings": {}, "cases": cases}


FAILED = _edge("FAILED", "FAIL", "PASS")


@pytest.mark.parametrize(
    ("state", "why"),
    [
        ("PASSED", None),
        ("NOT RUN", None),
        ("FAILED", auto_rule.EDGE_FAILED),
        ("INCONCLUSIVE", auto_rule.EDGE_NOT_PASSED),
        ("anything else", auto_rule.EDGE_NOT_PASSED),
    ],
)
def test_rule_7_lets_only_passed_or_not_run_through(state: str, why: str | None) -> None:
    assert auto_rule.edge_inputs(state) == why


@pytest.fixture
def proposals(monkeypatch: pytest.MonkeyPatch, calls: list[tuple[Any, ...]]) -> list[list[dict[str, str]]]:
    """The default policy (approve_first), gates find nothing, nobody approves; each posted card is kept."""
    cards: list[list[dict[str, str]]] = []
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": [], "where": []})
    monkeypatch.setattr(s, "policy_step", run_steps.policy_step)

    def post(*_a: Any, card: list[dict[str, str]] | None = None) -> int:
        cards.append(card or [])
        return 41

    monkeypatch.setattr(s, "post_proposal_step", post)
    monkeypatch.setattr("ddra.workflows.pr_workflow.wait_for", lambda *a, **k: None)  # approval_timeout
    return cards


def test_the_step_runs_once_after_verification_with_the_runs_recorded_values(
    proposals: list[list[dict[str, str]]], calls: list[tuple[Any, ...]], tmp_path: Any
) -> None:
    assert _run()["reason"] == "approval_timeout"
    [edge] = [c for c in calls if c[0] == "edge"]
    work = tmp_path / "w"
    assert edge[1:] == (RUN, str(work / "base"), str(work / "head"), str(work), PATCH,
                        ["packaging", "21.3", "26.4"], "pip", False)  # fmt: skip
    names = [c[1] if c[0] == "transition" else c[0] for c in calls]
    assert names.index("VERIFYING") < names.index("edge") < names.index("AWAITING_APPROVAL")


@pytest.mark.parametrize("edge", [FAILED, _edge("INCONCLUSIVE", "INCONCLUSIVE"), _edge("PASSED", "PASS")])
def test_under_approve_first_the_gate_changes_only_the_card(
    proposals: list[list[dict[str, str]]], calls: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch,
    edge: dict[str, Any],
) -> None:  # fmt: skip
    monkeypatch.setattr(s, "edge_inputs_step", lambda *a: edge)
    assert _run()["reason"] == "approval_timeout"  # every run still goes to a person, with a proposal
    [card] = proposals
    row = {r["check"]: r for r in card}[evidence_card.EDGE_CHECK]
    assert row["state"] == edge["state"]
    assert row["detail"].endswith(evidence_card.EDGE_CAVEAT)
    [awaiting] = [c for c in calls if c[:2] == ("transition", "AWAITING_APPROVAL")]
    assert awaiting[3] is None  # no policy_route, no warning: the route is the one it was


def test_a_gate_finding_still_ends_the_run_with_its_own_reason(
    calls: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(s, "edge_inputs_step", lambda *a: FAILED)
    assert _run()["reason"] == "empty_catch_added"  # the gates_step stub's finding, not the edge gate's


def test_the_card_comes_from_the_recorded_output_alone(
    proposals: list[list[dict[str, str]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A replay gets the step's recorded output back and runs nothing: the same output gives the same card, and the
    workflow reads the gate through nothing else."""
    from ddra.release_notes import sandbox_run
    from ddra.workflows import edge_steps

    def never(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("the workflow ran the probe itself")

    monkeypatch.setattr(sandbox_run, "observe", never)
    monkeypatch.setattr(edge_steps, "edge_inputs", never)
    monkeypatch.setattr(s, "edge_inputs_step", lambda *a: FAILED)
    _run()
    _run()
    once, again = proposals
    assert once == again


@pytest.mark.parametrize(
    ("edge", "why"),
    [(FAILED, auto_rule.EDGE_FAILED), (_edge("INCONCLUSIVE", "INCONCLUSIVE"), auto_rule.EDGE_NOT_PASSED)],
)
def test_auto_never_pushes_past_a_failed_or_inconclusive_gate(
    deciding: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch, edge: dict[str, Any], why: str
) -> None:
    _with_rule(auto_rule.PRISTINE_CANARY)
    monkeypatch.setattr(s, "edge_inputs_step", lambda *a: edge)
    assert _run()["reason"] == "approval_timeout"
    assert not [c for c in deciding if c[0] in ("deciding", "publish")]  # no deciding run, no push
    [post] = [c for c in deciding if c[0] == "proposal"]
    assert post[-2] == push_route.RULE_NOTICE.format(why=why)
    [awaiting] = [c for c in deciding if c[:2] == ("transition", "AWAITING_APPROVAL")]
    assert awaiting[3] == {"policy_route": why}


@pytest.mark.parametrize("edge", [_edge("PASSED", "PASS"), _edge("NOT RUN")])
def test_auto_with_a_passed_or_not_run_gate_follows_the_rule(
    deciding: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch, edge: dict[str, Any]
) -> None:
    _with_rule(auto_rule.PRISTINE_CANARY)
    monkeypatch.setattr(s, "edge_inputs_step", lambda *a: edge)
    assert _run()["reason"] == "publish_unknown"  # it pushed (the fake push answer is unclear)
    assert [c for c in deciding if c[0] == "deciding"]


@pytest.mark.parametrize(
    ("findings", "patched_exit", "to_person"),
    [
        ([], 0, False),
        (["expected_value_changed"], 0, False),  # a warning under approve_first: the run may still reach a person
        (["empty_catch_added"], 0, True),  # blocks under every policy
        ([], 1, True),  # the patched check failed
    ],
)
def test_a_run_that_already_goes_to_a_person_tells_the_step(
    calls: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch, findings: list[str], patched_exit: int,
    to_person: bool,
) -> None:  # fmt: skip
    monkeypatch.setattr(s, "gates_step", lambda *a: {"findings": findings, "where": []})
    stub = s.verify_check_step
    monkeypatch.setattr(
        s, "verify_check_step",
        lambda key, *a: {**stub(key, *a), "exit_code": patched_exit} if key.endswith(":patched") else stub(key, *a),
    )  # fmt: skip
    monkeypatch.setattr("ddra.workflows.pr_workflow.wait_for", lambda *a, **k: None)
    monkeypatch.setattr(s, "post_proposal_step", lambda *a, **k: 41)
    _run()
    [edge] = [c for c in calls if c[0] == "edge"]
    assert edge[-1] is to_person


def test_docker_down_is_waited_out_then_the_step_runs_again(
    proposals: list[list[dict[str, str]]], calls: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    tries: list[int] = []

    def step(*_a: Any) -> dict[str, Any]:
        tries.append(1)
        if len(tries) == 1:
            raise DockerUnavailableError("docker is not up")
        return FAILED

    monkeypatch.setattr(s, "edge_inputs_step", step)
    assert _run()["reason"] == "approval_timeout"  # not an ending: the run went on
    assert len(tries) == 2
    assert any(c[0] == "sleep" for c in calls)  # a durable sleep between the tries
    [card] = proposals
    assert {r["check"]: r for r in card}[evidence_card.EDGE_CHECK]["state"] == "FAILED"
