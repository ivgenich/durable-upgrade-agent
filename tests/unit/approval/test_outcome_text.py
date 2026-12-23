"""The outcome section: its marker carries the exact run id, and every reason code has a fixed next step."""

import ast
from pathlib import Path

from ddra.app.drainer import DEAD_WORKFLOW
from ddra.approval import outcome, proposal
from ddra.approval.next_steps import FALLBACK, NEXT_STEP, next_step
from ddra.security.reasons import Reason
from ddra.storage.spend_scope import DAILY_CAP
from ddra.workflows import durable_retry

SRC = Path(__file__).parents[3] / "src" / "ddra"
LIVE_RUN = "ddra:v1:ivgenich/ddra-scratch:6:296287eedf4fb17e81fe825bb6e75118e6005616"  # 2026-12-14 live test


def test_the_outcome_marker_carries_the_exact_run_id() -> None:
    assert outcome.marker(LIVE_RUN) == f"<!-- ddra:outcome run={LIVE_RUN} -->"
    assert f"run={LIVE_RUN} " in proposal.marker(LIVE_RUN, "0" * 64)  # the same id as the proposal marker
    assert outcome.render(LIVE_RUN, "NEEDS_HUMAN", "no_ci").startswith(outcome.marker(LIVE_RUN) + "\n")


def test_the_marker_still_filters_what_could_end_the_comment() -> None:
    m = outcome.marker("ddra:v1:o/r:1:h --> <b>x</b>")
    assert m.count(">") == 1  # only the comment's own end
    assert m.endswith(" -->")
    assert "<b>" not in m


def test_an_edit_made_by_ddra_5_is_still_recognised() -> None:
    assert outcome.markers(LIVE_RUN) == (
        f"<!-- ddra:outcome run={LIVE_RUN} -->",
        f"<!-- ddra:outcome run={LIVE_RUN.replace('/', '_')} -->",
    )
    assert outcome.markers("ddra:v1:no-slash:1:h") == ("<!-- ddra:outcome run=ddra:v1:no-slash:1:h -->",)


def _literals(node: ast.expr) -> set[str]:
    """A string literal, or both branches of `"a" if x else "b"`."""
    if isinstance(node, ast.IfExp):
        return _literals(node.body) | _literals(node.orelse)
    return {node.value} if isinstance(node, ast.Constant) and isinstance(node.value, str) else set()


def _calls(tree: ast.AST, name: str, arg: int) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name:
            found |= _literals(node.args[arg]) if len(node.args) > arg else set()
    return found


def _workflow_reasons() -> set[str]:
    """Every literal reason pr_workflow.py ends a run with: _end(run_id, State.X, "reason"), _superseded(run_id,
    repo, number, "reason"), and the (State.X, "reason") tuples _publish_blocker returns."""
    tree = ast.parse((SRC / "workflows" / "pr_workflow.py").read_text())
    tuples = {
        node.elts[1].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Tuple)
        and len(node.elts) == 2
        and isinstance(node.elts[0], ast.Attribute)
        and isinstance(node.elts[0].value, ast.Name)
        and node.elts[0].value.id == "State"
        and isinstance(node.elts[1], ast.Constant)
        and isinstance(node.elts[1].value, str)
    }
    return _calls(tree, "_end", 2) | _calls(tree, "_superseded", 3) | tuples


def _publisher_hand_overs() -> set[str]:
    """publish_<reason> for every PublishResult(<status>, ..., "reason") in publisher.py that can be NEEDS_HUMAN: an
    explicit Status.NEEDS_HUMAN, or a status read from the ledger (`entry.status`, the "already_decided" case)."""
    tree = ast.parse((SRC / "publish" / "publisher.py").read_text())
    return {
        f"publish_{reason}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "PublishResult"
        and isinstance(node.args[0], ast.Attribute)
        and (
            node.args[0].attr == "NEEDS_HUMAN"
            or (isinstance(node.args[0].value, ast.Name) and node.args[0].value.id != "Status")
        )
        for reason in _literals(node.args[2])
    }


def _error_endings() -> set[str]:
    tree = ast.parse((SRC / "workflows" / "run_endings.py").read_text())
    literals = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    outages = {
        c.reason
        for c in vars(durable_retry).values()
        if isinstance(c, type) and issubclass(c, durable_retry.OutageError)
    }
    return {s for s in literals if s.startswith("internal_error")} | outages | _literal_returns("_error_reason")


def _literal_returns(function: str, path: Path = SRC / "workflows" / "pr_workflow.py") -> set[str]:
    """The string literals `function` returns, alone or first in a returned tuple."""
    tree = ast.parse(path.read_text())
    found: set[str] = set()
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef) and fn.name == function:
            for node in ast.walk(fn):
                if isinstance(node, ast.Return) and node.value is not None:
                    value = node.value.elts[0] if isinstance(node.value, ast.Tuple) else node.value
                    found |= _literals(value)
    return found


def _load_refusals() -> set[str]:
    """The codes load_pr_step's `refused` can hold (github/event_router.refusal_code): pr_run ends with them."""
    return _literal_returns("refusal_code", SRC / "github" / "event_router.py")


def _gate_and_verdict_reasons() -> set[str]:
    """Every gate reason code (security.reasons), every verdict reason (verification.verify), and every code
    verification.outcomes.compare returns: all of them can end a run before a proposal, in the hand-over comment."""
    verify = ast.parse((SRC / "verification" / "verify.py").read_text())
    verdicts = {
        elt.value
        for node in ast.walk(verify)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Decision"
        and len(node.args) == 2 and isinstance(node.args[1], ast.Tuple)
        for elt in node.args[1].elts
        if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
    }  # fmt: skip
    outcomes = ast.parse((SRC / "verification" / "outcomes.py").read_text())
    codes = {
        node.elts[0].value
        for node in ast.walk(outcomes)
        if isinstance(node, ast.Tuple) and len(node.elts) == 2 and isinstance(node.elts[0], ast.Constant)
        and isinstance(node.elts[0].value, str) and isinstance(node.elts[1], ast.JoinedStr)
    }  # fmt: skip
    return {r.value for r in Reason} | verdicts | codes


def _drainer_endings() -> set[str]:
    """The reasons the drainer ends a run with from outside its workflow (app/drainer.py): workflow_<status> for
    each dead DBOS status, and its literal workflow_* reasons (retired version, stalled)."""
    tree = ast.parse((SRC / "app" / "drainer.py").read_text())
    literals = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    return {s for s in literals if s.startswith("workflow_") and s != "workflow_"} | {  # not the f-string head
        f"workflow_{status.lower()}" for status in DEAD_WORKFLOW
    }


def test_every_reason_code_has_its_own_next_step() -> None:
    codes = (
        _workflow_reasons()
        | _publisher_hand_overs()
        | _error_endings()
        | _gate_and_verdict_reasons()
        | _load_refusals()
        | _drainer_endings()
        | _literal_returns("_install_reason", SRC / "workflows" / "repair_round.py")
        | {DAILY_CAP}  # the round's other reason (tests/integration/test_repair_round.py)
    )
    assert {"workflow_version_retired", "workflow_stalled", "workflow_error", "workflow_cancelled"} <= codes
    # the collection itself works: these are known endings from each source
    assert {"merge_conflict", "no_ci", "auto_merge_enabled", "review_approved", "branch_moved"} <= codes
    assert {"changes_requested", "review_timeout"} <= codes  # the two branches of one conditional
    assert {"publish_attempts_exhausted", "publish_write_refused", "internal_error_after_push"} <= codes
    assert {"github_unavailable", "model_unavailable", "service_unavailable"} <= codes
    assert "publish_already_decided" in codes
    assert {"database_unavailable", "fork_pr", "not_a_bump_pr", "pr_closed_during_repair"} <= codes
    assert sorted(codes - set(NEXT_STEP)) == []  # every code has its own line
    assert sorted(set(NEXT_STEP) - codes) == []  # and no line is for a code nothing produces
    assert {"requirements_encoding", "foreign_attribute_write", "bump_outside_test_env"} <= codes
    assert {"test_report_missing", "test_runner_tampered", "test_count_reduced"} <= codes
    assert {"empty_catch_added", "still_failing", "base_already_red", "yarnrc_changed"} <= codes
    # 40 workflow and error endings + 62 core.reasons + 5 verdicts + 6 outcome-check codes + 5 drainer endings
    # + daily_cap
    assert len(codes) == 120
    assert next_step("internal_error:ValueError") != FALLBACK
    assert next_step("agent_budget") != FALLBACK


def test_every_next_step_is_one_plain_line_that_names_no_one() -> None:
    for code, line in NEXT_STEP.items():
        assert "\n" not in line, code
        assert "@" not in line, code  # an @mention would notify (or command) someone
        assert line.endswith("."), code


def test_the_outcome_names_the_next_step_for_its_reason() -> None:
    body = outcome.render(LIVE_RUN, "NEEDS_HUMAN", "merge_conflict")
    assert f"Next step: {NEXT_STEP['merge_conflict']}" in body
    assert "merge conflicts" in body
    assert f"Next step: {FALLBACK}" in outcome.render(LIVE_RUN, "NEEDS_HUMAN", "some_gate_finding")
