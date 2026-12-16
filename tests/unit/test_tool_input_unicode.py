"""Tool input with a lone surrogate is a normal tool error the model sees, not a failed run, and the next request
can still be encoded as UTF-8."""

import json
from typing import Any

import pytest

from ddra.agent.budget import Budget
from ddra.agent.loop import run_round
from ddra.agent.mock_provider import MockProvider, final_turn, tool_turn
from ddra.agent.provider import Turn, history_content
from ddra.agent.tool_executor import execute
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from ddra.sandbox.checks import CheckResult

SRC = b"const x = 1;\n"


def _tree() -> CanonicalTree:
    return CanonicalTree({"src/a.js": BaseFile(SRC, sha256(SRC), False)}, {})


def _ok() -> CheckResult:
    return CheckResult(0, "", 0, False)


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("edit_file", {"path": "src/a.js", "old_string": "1", "new_string": "\ud800"}),
        ("edit_file", {"path": "src/a.js", "old_string": "\udfff", "new_string": "2"}),
        ("edit_file", {"path": "src/\ud800.js", "old_string": "1", "new_string": "2"}),
        ("search_code", {"pattern": "x\ud800"}),
        ("read_file", {"path": "\ud800"}),
        ("list_files", {"directory": "\ud800"}),
    ],
)
def test_a_lone_surrogate_is_a_tool_error(name: str, args: dict[str, Any]) -> None:
    tree = _tree()
    res = execute(name, args, tree, _ok)
    assert res.is_error
    assert "not valid Unicode" in res.content
    res.content.encode()  # the error text itself is valid Unicode
    assert tree.patch().files == {}


def test_the_round_goes_on_after_a_lone_surrogate() -> None:
    tree = _tree()
    mock = MockProvider(
        [
            tool_turn(("edit_file", {"path": "src/a.js", "old_string": "1", "new_string": "\ud800"})),
            tool_turn(("edit_file", {"path": "src/a.js", "old_string": "1", "new_string": "2"})),
            final_turn("done"),
        ]
    )

    def call_model(_n: int, messages: list[dict[str, Any]]) -> Turn:
        json.dumps(messages, ensure_ascii=False).encode()  # what the HTTP client does; a surrogate would raise
        return mock.complete(system="", tools=[], messages=messages)

    result = run_round(
        first_message="fix it",
        tree=tree,
        call_model=call_model,
        run_check=_ok,
        budget=Budget(max_usd=1.0, max_llm_calls=25, max_tool_calls=60, worst_case_call_usd=0.1),
        cost_of=lambda _t: 0.01,
    )
    assert result.outcome == "done"
    assert [e["is_error"] for e in result.tool_log] == [True, False]
    assert tree.read("src/a.js").content == b"const x = 2;\n"


def test_history_content_keeps_thinking_verbatim_and_replaces_lone_surrogates() -> None:
    thinking = {"type": "thinking", "thinking": "t", "signature": "s"}
    raw_input: dict[str, Any] = {"new_string": "a\ud800b", "n": [1, "\udfff"]}
    tool = {"type": "tool_use", "id": "1", "name": "edit_file", "input": raw_input}
    text = {"type": "text", "text": "plain"}
    out = history_content([thinking, tool, text])
    assert out[0] is thinking
    assert out[1]["input"] == {"new_string": "a\ufffdb", "n": [1, "\ufffd"]}
    assert out[2] == text
    assert raw_input["new_string"] == "a\ud800b"  # the turn itself is not changed
