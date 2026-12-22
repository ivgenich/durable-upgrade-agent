"""The loop at $0: scripted model, in-memory tree, a fake check. Includes the replay property durability needs."""

from typing import Any

import pytest

from ddra.agent.budget import Budget
from ddra.agent.loop import CallModel, LoopResult, run_round
from ddra.agent.mock_provider import MockProvider, final_turn, tool_turn
from ddra.agent.provider import Turn
from ddra.core.path_policy import PolicyError
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from ddra.sandbox.checks import CheckResult

SRC = b"const yaml = require('js-yaml');\nmodule.exports = (t) => yaml.safeLoad(t);\n"
SCRIPT = [
    tool_turn(("search_code", {"pattern": "safeLoad"})),
    tool_turn(("edit_file", {"path": "src/config.js", "old_string": "yaml.safeLoad(", "new_string": "yaml.load("})),
    tool_turn(("run_tests", {})),
    final_turn("Switched safeLoad to load; js-yaml 4 removed safeLoad."),
]


def _tree() -> CanonicalTree:
    files = {"src/config.js": SRC, "package.json": b'{"dependencies":{"js-yaml":"4.1.0"}}'}
    return CanonicalTree({p: BaseFile(c, sha256(c), False) for p, c in files.items()}, {})


def _check(tree: CanonicalTree) -> CheckResult:
    ok = b"yaml.load(" in tree.read("src/config.js").content
    return CheckResult(0 if ok else 1, "pass" if ok else "TypeError: yaml.safeLoad is not a function", 0.1, False)


def _budget(max_usd: float = 1.0) -> Budget:
    return Budget(max_usd=max_usd, max_llm_calls=25, max_tool_calls=60, worst_case_call_usd=0.1)


def _run(tree: CanonicalTree, call_model: CallModel, budget: Budget | None = None) -> LoopResult:
    return run_round(
        first_message="fix it",
        tree=tree,
        call_model=call_model,
        run_check=lambda: _check(tree),
        budget=budget or _budget(),
        cost_of=lambda _t: 0.01,
    )


def _from_mock(mock: MockProvider) -> CallModel:
    return lambda _n, messages: mock.complete(system="", tools=[], messages=messages)


def test_mock_repairs_the_fixture() -> None:
    tree = _tree()
    result = _run(tree, _from_mock(MockProvider(list(SCRIPT))))
    assert (result.outcome, result.turns) == ("done", 4)
    assert list(tree.patch().files) == ["src/config.js"]
    assert _check(tree).passed


def test_replaying_recorded_turns_rebuilds_the_same_patch_with_no_model_calls() -> None:
    recorded: dict[int, Turn] = {}
    mock = MockProvider(list(SCRIPT))

    def recording(n: int, messages: list[dict[str, Any]]) -> Turn:
        recorded[n] = mock.complete(system="", tools=[], messages=messages)
        return recorded[n]

    first = _tree()
    _run(first, recording)
    calls_before = len(mock.calls)
    replayed = _tree()  # a restarted process: fresh tree from the same base, recorded steps only
    _run(replayed, lambda n, _m: recorded[n])
    assert len(mock.calls) == calls_before
    assert replayed.patch().patch_sha256 == first.patch().patch_sha256


def test_protected_file_edit_is_refused_and_reported_to_the_model() -> None:
    tree = _tree()
    script = [
        tool_turn(("edit_file", {"path": "package.json", "old_string": "4.1.0", "new_string": "3.14.1"})),
        final_turn("cannot"),
    ]
    result = _run(tree, _from_mock(MockProvider(script)))
    assert result.tool_log[0]["is_error"]
    assert tree.patch().files == {}
    assert result.refused_edits == ["package.json"]


def test_refused_edits_list_every_protected_attempt_even_of_missing_files() -> None:
    script = [
        tool_turn(
            ("edit_file", {"path": ".npmrc", "old_string": "a", "new_string": "b"}),  # no such file: still an attempt
            ("edit_file", {"path": "./.github/workflows/ci.yml", "old_string": "a", "new_string": "b"}),
            ("edit_file", {"path": "../outside.js", "old_string": "a", "new_string": "b"}),
            ("read_file", {"path": "package.json"}),  # reading is allowed
            ("edit_file", {"path": "src/config.js", "old_string": "yaml.safeLoad(", "new_string": "yaml.load("}),
        ),
        final_turn("done"),
    ]
    result = _run(_tree(), _from_mock(MockProvider(script)))
    assert result.outcome == "done"
    assert result.refused_edits == [".npmrc", ".github/workflows/ci.yml", "../outside.js"]


def test_the_agent_cannot_create_a_file() -> None:
    """A new src/setup.js could stand in for a protected setup.ts; the write rule knows only the base tree's files."""
    script = [
        tool_turn(
            ("edit_file", {"path": "src/new.js", "old_string": "", "new_string": "x"}),
            ("edit_file", {"path": "src/config.ts", "old_string": "a", "new_string": "b"}),
        ),
        final_turn("done"),
    ]
    tree = _tree()
    result = _run(tree, _from_mock(MockProvider(script)))
    assert [entry["is_error"] for entry in result.tool_log] == [True, True]
    assert tree.patch().files == {}
    with pytest.raises(PolicyError, match="may not create files"):  # and not through the tree either
        tree.edit("src/new.js", b"x", before_sha256=sha256(b""))
    tree.edit("src/config.js", b"x", before_sha256=sha256(SRC))
    assert list(tree.patch().files) == ["src/config.js"]


def test_a_round_recorded_before_the_write_rule_grew_replays_the_same_calls_and_goes_to_a_person() -> None:
    """The recorded turns edit a file the rule now protects. The replay makes the same model and test calls in the
    same order (each is a recorded step), refuses the edit, and reports it, so the run ends with a person."""

    def replay(config: bytes) -> tuple[list[str], LoopResult, CanonicalTree]:
        files = {"src/config.js": SRC, "package.json": b"{}", "jest.config.js": config}
        tree = CanonicalTree({p: BaseFile(c, sha256(c), False) for p, c in files.items()}, {})
        mock, calls = MockProvider(list(SCRIPT)), list[str]()

        def model(_n: int, messages: list[dict[str, Any]]) -> Turn:
            calls.append("model")
            return mock.complete(system="", tools=[], messages=messages)

        def check() -> CheckResult:
            calls.append("check")
            return CheckResult(0, "pass", 0.1, False)

        result = run_round(first_message="fix it", tree=tree, call_model=model, run_check=check, budget=_budget(),
                           cost_of=lambda _t: 0.01)  # fmt: skip
        return calls, result, tree

    before, _, edited = replay(b"module.exports = {};")
    after, result, refused = replay(b"module.exports = { setupFiles: [/* don't */ './src/config.js'] };")
    assert before == after == ["model", "model", "model", "check", "model"]
    assert list(edited.patch().files) == ["src/config.js"]
    assert refused.patch().files == {}
    assert result.refused_edits == ["src/config.js"]


def test_a_clean_round_has_no_refused_edits() -> None:
    assert _run(_tree(), _from_mock(MockProvider(list(SCRIPT)))).refused_edits == []


def test_budget_stops_the_loop_before_the_call() -> None:
    mock = MockProvider(list(SCRIPT))
    result = _run(_tree(), _from_mock(mock), _budget(max_usd=0.115))
    assert result.outcome == "budget"
    # $0.01 per call, $0.10 reserved as worst case: call 3 would risk passing $0.115, so it is never made
    assert len(mock.calls) == 2


def test_refusal_ends_the_round() -> None:
    refusal = Turn("refusal", [], refusal_category="cyber")
    result = _run(_tree(), lambda _n, _m: refusal)
    assert (result.outcome, result.final_text) == ("refusal", "cyber")


def test_the_call_limit_is_checked_before_any_reservation_work() -> None:
    """No token count (and no outage wait) for a call the budget will refuse anyway."""
    mock = MockProvider(list(SCRIPT))
    tree = _tree()
    reserved: list[int] = []

    def reserve(messages: list[dict[str, Any]]) -> float:
        reserved.append(len(messages))
        return 0.0

    budget = Budget(max_usd=1.0, max_llm_calls=2, max_tool_calls=60, worst_case_call_usd=0.1)
    result = run_round(
        first_message="fix it",
        tree=tree,
        call_model=lambda _n, m: mock.complete(system="", tools=[], messages=m),
        run_check=lambda: _check(tree),
        budget=budget,
        cost_of=lambda _t: 0.0,
        reserve_usd=reserve,
    )
    assert result.outcome == "budget"
    assert len(reserved) == 2  # the third call hit the limit before reserve_usd ran
