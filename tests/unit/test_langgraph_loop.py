"""Milestone 14 parity: the LangGraph loop and the native loop, driven by the same scripted model, end in the same
LoopResult, patch, budget counters, usage and model inputs. Skipped when the optional `langgraph` group is absent."""

from collections.abc import Callable
from dataclasses import asdict
from typing import Any

import pytest

pytest.importorskip("langgraph")

from ddra.agent.budget import Budget
from ddra.agent.langgraph_loop import run_round_langgraph
from ddra.agent.loop import LoopResult, run_round
from ddra.agent.mock_provider import MockProvider, final_turn, tool_turn
from ddra.agent.provider import TIMEOUT_TEXT, Turn, Usage
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from ddra.sandbox.checks import CheckResult

Loop = Callable[..., LoopResult]
LOOPS: list[Loop] = [run_round, run_round_langgraph]
SRC = b"const yaml = require('js-yaml');\nmodule.exports = (t) => yaml.safeLoad(t);\n"
FIX = ("edit_file", {"path": "src/config.js", "old_string": "yaml.safeLoad(", "new_string": "yaml.load("})
PROTECTED = ("edit_file", {"path": "package.json", "old_string": "4.1.0", "new_string": "3.14.1"})
REPAIR = [
    tool_turn(("search_code", {"pattern": "safeLoad"}), ("read_file", {"path": "src/config.js"})),
    tool_turn(FIX),
    tool_turn(("run_tests", {})),
    final_turn("Switched safeLoad to load."),
]
TIMEOUT = Turn("other", [{"type": "text", "text": TIMEOUT_TEXT}], text=TIMEOUT_TEXT, usage=Usage(0, 5), model="mock")
PAUSE = Turn("pause_turn", [{"type": "text", "text": "..."}], usage=Usage(7, 3), model="mock")

# name -> (script, Budget overrides)
SCENARIOS: dict[str, tuple[list[Turn], dict[str, Any]]] = {
    "repair": (REPAIR, {}),
    "refused_protected_edit": ([tool_turn(PROTECTED, FIX), tool_turn(("run_tests", {})), final_turn("ok")], {}),
    "declared_removal": (
        [
            tool_turn(("declare_removed_test", {"test_id": "t::a", "reason": "gone"}), FIX),
            tool_turn(("declare_removed_test", {"test_id": "t::a", "reason": "again"})),
            final_turn("ok"),
        ],
        {},
    ),
    "budget_usd_exhausted": (REPAIR, {"max_usd": 0.115}),
    "max_llm_calls_exhausted": (REPAIR, {"max_llm_calls": 2}),
    "max_tool_calls_mid_batch": (REPAIR, {"max_tool_calls": 1}),
    "ends_with_no_patch": ([tool_turn(("list_files", {"directory": "."})), final_turn("Nothing to change.")], {}),
    "refusal": ([tool_turn(FIX), Turn("refusal", [], refusal_category="cyber")], {}),
    "max_tokens": ([Turn("max_tokens", [{"type": "text", "text": "cut"}], text="cut")], {}),
    "other_stop": ([Turn("other", [])], {}),
    "pause_turn": ([PAUSE, tool_turn(FIX), final_turn("done")], {}),
    "one_timeout_then_retry": ([TIMEOUT, tool_turn(FIX), final_turn("done")], {}),
    "second_timeout_ends": ([TIMEOUT, tool_turn(FIX), TIMEOUT, final_turn("not reached")], {}),
    "unknown_tool_and_bad_args": ([tool_turn(("rm_rf", {}), ("read_file", {"path": 3})), final_turn("x")], {}),
}


def _tree() -> CanonicalTree:
    files = {"src/config.js": SRC, "package.json": b'{"dependencies":{"js-yaml":"4.1.0"}}'}
    return CanonicalTree({p: BaseFile(c, sha256(c), False) for p, c in files.items()}, {})


def _drive(loop: Loop, script: list[Turn], overrides: dict[str, Any], nonce: str | None = None) -> dict[str, Any]:
    tree = _tree()
    mock = MockProvider(list(script))
    limits: dict[str, Any] = {"max_usd": 1.0, "max_llm_calls": 25, "max_tool_calls": 60, "worst_case_call_usd": 0.1}
    budget = Budget(**(limits | overrides))
    usage = Usage()
    checks = 0

    def call_model(_n: int, messages: list[dict[str, Any]]) -> Turn:
        nonlocal usage
        turn = mock.complete(system="", tools=[], messages=messages)
        u = turn.usage
        usage = Usage(usage.input_tokens + u.input_tokens, usage.output_tokens + u.output_tokens)
        return turn

    def run_check() -> CheckResult:
        nonlocal checks
        checks += 1
        ok = b"yaml.load(" in tree.read("src/config.js").content
        return CheckResult(0 if ok else 1, "pass" if ok else "TypeError", 0.1, False)

    result = loop(
        first_message="fix it",
        tree=tree,
        call_model=call_model,
        run_check=run_check,
        budget=budget,
        cost_of=lambda _t: 0.01,
        nonce=nonce,
    )
    patch = tree.patch()
    return {
        "result": asdict(result),
        "patch": dict(patch.files),
        "patch_sha256": patch.patch_sha256,
        "budget": asdict(budget),
        "usage": usage,
        "checks": checks,
        "model_inputs": mock.calls,
    }


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_both_loops_agree(name: str) -> None:
    script, overrides = SCENARIOS[name]
    native, graph = (_drive(loop, script, overrides) for loop in LOOPS)
    assert graph == native


@pytest.mark.parametrize(
    ("name", "outcome", "llm_calls", "patched", "refused"),
    [
        ("repair", "done", 4, True, []),
        ("refused_protected_edit", "done", 3, True, ["package.json"]),
        ("budget_usd_exhausted", "budget", 2, True, []),
        ("max_llm_calls_exhausted", "budget", 2, True, []),
        ("max_tool_calls_mid_batch", "budget", 1, False, []),
        ("ends_with_no_patch", "done", 2, False, []),
        ("pause_turn", "done", 3, True, []),
        ("one_timeout_then_retry", "done", 3, True, []),
        ("second_timeout_ends", "error", 3, True, []),
    ],
)
def test_langgraph_loop_outcomes(name: str, outcome: str, llm_calls: int, patched: bool, refused: list[str]) -> None:
    """Pins what the scenarios mean, so the parity test cannot pass on two loops that are equally wrong."""
    script, overrides = SCENARIOS[name]
    run = _drive(run_round_langgraph, script, overrides)
    assert run["result"]["outcome"] == outcome
    assert run["budget"]["llm_calls"] == llm_calls
    assert bool(run["patch"]) is patched
    assert run["result"]["refused_edits"] == refused


def test_explicit_nonce_reaches_tool_results_in_both_loops() -> None:
    native, graph = (_drive(loop, REPAIR, {}, nonce="n0nce") for loop in LOOPS)
    assert graph == native
    assert "<untrusted-tool-n0nce>" in str(graph["model_inputs"][1][-1]["content"])


def test_a_stopped_budget_blocks_the_first_call() -> None:
    for loop in LOOPS:
        budget = Budget(max_usd=1.0, max_llm_calls=25, max_tool_calls=60, worst_case_call_usd=0.1)
        budget.stop("operator stop")
        mock = MockProvider(list(REPAIR))
        tree = _tree()
        result = loop(
            first_message="fix it",
            tree=tree,
            call_model=lambda _n, m, mock=mock: mock.complete(system="", tools=[], messages=m),
            run_check=lambda: CheckResult(0, "", 0.0, False),
            budget=budget,
            cost_of=lambda _t: 0.01,
        )
        assert (result.outcome, result.final_text, result.turns, mock.calls) == ("budget", "operator stop", 0, [])


def test_a_model_call_error_propagates_unchanged() -> None:
    """A failing durable step must surface as itself, not wrapped by the graph runtime."""
    for loop in LOOPS:
        with pytest.raises(AssertionError, match="more turns than scripted"):
            _drive(loop, [tool_turn(FIX)], {})
