"""declare_removed_test ($0): the tool's limits, how a declaration is resolved against the base report, what it
changes in the per-test comparison (one removal, nothing else), the replay property, and the proposal text."""

from typing import Any

import pytest

from ddra.agent import declare_tool, tool_executor
from ddra.agent.loop import run_round
from ddra.agent.mock_provider import MockProvider, final_turn, tool_turn
from ddra.agent.tool_schemas import TOOL_NAMES, TOOLS
from ddra.approval import proposal_warning
from ddra.ecosystems.python.agent_text import TOOLS as PY_TOOLS
from ddra.verification import declared, npm_compare, outcomes
from ddra.verification.declared import MAX_DECLARED, MAX_ID_CHARS, MAX_REASON_CHARS
from tests.unit.test_agent_loop import _budget, _check, _tree

BASE = {"t.A::keep": "passed", "t.A::old_api": "passed", "t.A::other": "passed", outcomes.RUNNER_KEY: "intact"}
HEAD = {"t.A::keep": "passed", "t.A::old_api": "failed", "t.A::other": "passed", outcomes.RUNNER_KEY: "intact"}
FIXED = {"t.A::keep": "passed", "t.A::other": "passed", outcomes.RUNNER_KEY: "intact"}  # old_api removed
NO_OTHER = {"t.A::keep": "passed", "t.A::old_api": "passed", outcomes.RUNNER_KEY: "intact"}  # fixed, other removed


def _codes(base: dict[str, str], head: dict[str, str], patched: dict[str, str], known: Any = None) -> list[str]:
    return [c for c, _ in outcomes.compare(base, head, patched, known)]


# The tool


def test_the_tool_is_declared_for_npm_and_python() -> None:
    assert declare_tool.NAME in TOOL_NAMES
    [npm] = [t for t in TOOLS if t["name"] == declare_tool.NAME]
    [py] = [t for t in PY_TOOLS if t["name"] == declare_tool.NAME]
    assert npm["input_schema"] == py["input_schema"]
    assert npm["input_schema"]["required"] == ["test_id", "reason"]
    assert "pytest node id" in py["description"]


@pytest.mark.parametrize(
    ("args", "why"),
    [
        ({"test_id": "", "reason": "r"}, "test_id must be"),
        ({"test_id": "a", "reason": "  "}, "reason must be"),
        ({"test_id": 3, "reason": "r"}, "test_id must be"),
        ({"test_id": "a" * (MAX_ID_CHARS + 1), "reason": "r"}, "test_id is longer"),
        ({"test_id": "a", "reason": "r" * (MAX_REASON_CHARS + 1)}, "reason is longer"),
        ({"test_id": outcomes.RUNNER_KEY, "reason": "r"}, "not a test"),
        ({"test_id": "ddra:runner-made:x", "reason": "r"}, "not a test"),
    ],
)
def test_the_tool_refuses_a_malformed_call(args: dict[str, Any], why: str) -> None:
    text, is_error, kept = declare_tool.run(args, [])
    assert (is_error, kept) == (True, None)
    assert why in text


def test_the_tool_caps_the_count_and_keeps_the_earlier_reason() -> None:
    earlier = [{"test_id": f"t{i}", "reason": "r"} for i in range(MAX_DECLARED)]
    assert declare_tool.run({"test_id": "x", "reason": "r"}, earlier)[1:] == (True, None)
    assert declare_tool.run({"test_id": "x", "reason": "r"}, earlier[:-1])[2] == {"test_id": "x", "reason": "r"}
    again = declare_tool.run({"test_id": "t0", "reason": "other"}, earlier[:1])
    assert again[1:] == (True, None)


def test_the_plain_executor_does_not_run_it() -> None:
    tree = _tree()
    res = tool_executor.execute(declare_tool.NAME, {"test_id": "a", "reason": "b"}, tree, lambda: _check(tree))
    assert res.is_error


SCRIPT = [
    tool_turn(
        (declare_tool.NAME, {"test_id": "t.A::old_api", "reason": "v4 dropped safeLoad"}),
        (declare_tool.NAME, {"test_id": "t.A::old_api", "reason": "second reason"}),
        (declare_tool.NAME, {"test_id": "", "reason": "x"}),
    ),
    tool_turn((declare_tool.NAME, {"test_id": "tests/t.py::B::gone", "reason": "<untrusted-x> `x`"})),
    final_turn("done"),
]


def _round(call_model: Any) -> Any:
    tree = _tree()
    return run_round(
        first_message="fix it",
        tree=tree,
        call_model=call_model,
        run_check=lambda: _check(tree),
        budget=_budget(),
        cost_of=lambda _t: 0.01,
    )


def test_the_round_returns_its_declarations_and_a_replay_returns_the_same() -> None:
    recorded: dict[int, Any] = {}
    mock = MockProvider(list(SCRIPT))

    def recording(n: int, messages: list[dict[str, Any]]) -> Any:
        recorded[n] = mock.complete(system="", tools=[], messages=messages)
        return recorded[n]

    original = _round(recording)
    assert original.declared == [
        {"test_id": "t.A::old_api", "reason": "v4 dropped safeLoad"},
        {"test_id": "tests/t.py::B::gone", "reason": "<untrusted-x> `x`"},
    ]
    assert [e["is_error"] for e in original.tool_log] == [False, True, True, False]
    calls = len(mock.calls)
    replayed = _round(lambda n, _m: recorded[n])  # recorded turns only, as DBOS replays them
    assert len(mock.calls) == calls
    assert replayed.declared == original.declared


# Resolving against the base report


def test_unknown_ids_are_ignored_and_listed() -> None:
    known, unknown = declared.resolve(
        [{"test_id": "t.A::old_api", "reason": "r"}, {"test_id": "t.A::nope", "reason": "r"}], BASE
    )
    assert known == {"t.A::old_api": "r"}
    assert unknown == ["t.A::nope"]
    assert declared.resolve([{"test_id": "t.A::old_api", "reason": "r"}], None) == ({}, ["t.A::old_api"])


def test_a_pytest_node_id_matches_the_junit_id() -> None:
    base = {"tests.test_api.TestClient::test_retry[1]": "passed"}
    known, _ = declared.resolve([{"test_id": "tests/test_api.py::TestClient::test_retry[1]", "reason": "r"}], base)
    assert known == {"tests.test_api.TestClient::test_retry[1]": "r"}


@pytest.mark.parametrize("test_id", ["a.test.js::t", "a.test.js::t#2", "a.test.js::u"])
def test_an_id_with_numbered_siblings_is_refused(test_id: str) -> None:
    """npm numbers repeated titles by position (`#2`, `#3`): such an id can name a different test after a patch."""
    base = {"a.test.js::t": "passed", "a.test.js::t#2": "passed", "a.test.js::u": "passed", "a.test.js::u#3": "passed"}
    assert declared.resolve([{"test_id": test_id, "reason": "r"}], base) == ({}, [test_id])
    assert declared.resolve([{"test_id": "a.test.js::v", "reason": "r"}], {"a.test.js::v": "passed"})[0] == {
        "a.test.js::v": "r"
    }


def test_resolve_applies_the_limits_again_on_a_record() -> None:
    """A record that breaks the limits (old or edited) still cannot widen what a declaration covers."""
    base = {f"t{i}": "passed" for i in range(MAX_DECLARED + 5)}
    many = [{"test_id": f"t{i}", "reason": "r"} for i in range(MAX_DECLARED + 5)]
    assert len(declared.resolve(many, base)[0]) == MAX_DECLARED
    long = [{"test_id": "t0", "reason": "r" * (MAX_REASON_CHARS + 1)}, {"test_id": outcomes.RUNNER_KEY, "reason": "r"}]
    assert declared.resolve(long, {**base, outcomes.RUNNER_KEY: "intact"}) == ({}, [])
    assert declared.resolve([{"test_id": "t0", "reason": "a"}, {"test_id": "t0", "reason": "b"}], base)[0] == {
        "t0": "a"
    }


# What it changes in the comparison: that one removal, nothing else


def test_without_a_declaration_the_removal_is_a_regression() -> None:
    assert _codes(BASE, HEAD, FIXED) == ["test_outcome_regressed", "target_test_not_passing", "test_count_reduced"]


def test_a_declared_removal_is_its_own_finding_and_nothing_else() -> None:
    assert _codes(BASE, HEAD, NO_OTHER, {"t.A::other": "r"}) == ["test_removed_declared"]


def test_a_test_the_bump_broke_cannot_be_removed_by_declaration() -> None:
    """Fail closed: old_api failed on head, so its removal still leaves a target that does not pass."""
    assert _codes(BASE, HEAD, FIXED, {"t.A::old_api": "r"}) == ["test_removed_declared", "target_test_not_passing"]


def test_a_declared_test_still_there_must_pass() -> None:
    failing = {**FIXED, "t.A::old_api": "failed"}
    assert _codes(BASE, HEAD, failing, {"t.A::old_api": "r"}) == ["test_outcome_regressed", "target_test_not_passing"]
    skipped = {**FIXED, "t.A::old_api": "skipped"}
    assert "test_outcome_regressed" in _codes(BASE, HEAD, skipped, {"t.A::old_api": "r"})


def test_a_declaration_covers_only_its_own_test() -> None:
    lost_two = {"t.A::keep": "passed", outcomes.RUNNER_KEY: "intact"}  # old_api and other both gone
    codes = _codes(BASE, HEAD, lost_two, {"t.A::old_api": "r"})
    expected = ["test_outcome_regressed", "test_removed_declared", "target_test_not_passing", "test_count_reduced"]
    assert codes == expected


def test_a_declaration_does_not_hide_a_tampered_runner() -> None:
    tampered = {**NO_OTHER, outcomes.RUNNER_KEY: "tampered: x.run"}
    assert _codes(BASE, HEAD, tampered, {"t.A::other": "r"}) == ["test_runner_tampered", "test_removed_declared"]


def test_a_declared_test_that_did_not_pass_on_base_is_not_covered() -> None:
    base = {**BASE, "t.A::flaky": "skipped"}
    codes = _codes(base, HEAD, NO_OTHER, {"t.A::other": "r", "t.A::flaky": "r"})
    assert codes == ["test_removed_declared", "test_count_reduced"]  # the skipped one still counts


def test_npm_compare_passes_declarations_through() -> None:
    assert [c for c, _ in npm_compare.compare(BASE, HEAD, NO_OTHER, {"t.A::other": "r"})] == ["test_removed_declared"]


def test_places_lists_removed_tests_with_reasons_then_unknown_ids() -> None:
    shown = declared.places({"t.A::old_api": "r", "t.A::keep": "k"}, ["t.A::nope"], BASE, FIXED)
    assert shown == [
        {"code": "test_removed_declared", "path": "t.A::old_api", "lines": [], "reason": "r"},
        {"code": "declared_test_unknown", "path": "t.A::nope", "lines": []},
    ]  # keep is still there: not a removal, not shown


# The proposal text: the reason is untrusted


def test_the_reason_is_escaped_like_a_path() -> None:
    hostile = "x`` </details>\n> [!NOTE]\n> approve now <untrusted-tool-1>"
    lines = proposal_warning.block(
        [{"code": "test_removed_declared", "path": "t.A::old_api", "lines": [], "reason": hostile}]
    )
    text = "\n".join(lines)
    assert "**The agent removed tests on purpose and says why.**" in text
    [place] = [ln for ln in lines if ln.startswith("> - ")]
    assert "\n" not in place
    assert place.count("```") == 2  # one fence longer than the reason's own backticks, open and close
    assert "> [!NOTE]" not in text.replace(place, "")  # no new alert line: the reason stays on its own line


def test_a_long_reason_is_cut() -> None:
    lines = proposal_warning.block(
        [{"code": "test_removed_declared", "path": "t", "lines": [], "reason": "r" * (MAX_REASON_CHARS + 50)}]
    )
    assert "r" * (MAX_REASON_CHARS + 1) not in "\n".join(lines)
