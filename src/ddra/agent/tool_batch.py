"""One model turn's tool calls, run in order: reserve each call on the budget, record a refused protected edit,
execute (declare_removed_test against the round's declarations so far), log, and wrap the result in the nonce
tag. Shared by the native loop and the LangGraph loop so the two cannot drift apart.

Tool input with a lone surrogate (invalid Unicode) is refused here, once, for every tool: the call gets a tool error
and nothing runs. The log, the refused paths and the tool results only ever hold valid Unicode, so the next request
and the recorded round can always be encoded."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from ddra.agent import declare_tool, tool_executor
from ddra.agent.budget import Budget, BudgetExceededError
from ddra.agent.prompt import wrap
from ddra.agent.provider import ToolCall, has_lone_surrogate, valid_unicode
from ddra.sandbox.canonical_tree import CanonicalTree

INVALID_UNICODE = "the tool input is not valid Unicode (it holds a lone surrogate); nothing was run"


@dataclass
class ToolBatch:
    results: list[dict[str, Any]] = field(default_factory=list)  # tool_result blocks for the next user message
    log: list[dict[str, Any]] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)  # protected paths the model tried to edit
    declared: list[dict[str, str]] = field(default_factory=list)  # declare_removed_test calls this batch kept
    budget_error: str | None = None  # set when the budget stopped the batch part-way; earlier calls stay logged


def run_tool_batch(
    turn_no: int,
    calls: Sequence[ToolCall],
    *,
    tree: CanonicalTree,
    run_check: tool_executor.RunCheck,
    budget: Budget,
    tag_nonce: str,
    declared: Sequence[dict[str, str]] = (),
) -> ToolBatch:
    """`declared`: the round's declarations from earlier turns (the batch returns only the new ones)."""
    batch = ToolBatch()
    for call in calls:
        try:
            budget.reserve_tool_call()
        except BudgetExceededError as exc:
            batch.budget_error = str(exc)
            return batch
        clean = valid_unicode(call.input)  # what is recorded and shown: never a lone surrogate
        # A protected path is recorded even when the call is refused below: the attempt is what counts.
        if (path := tool_executor.refused_edit(call.name, clean, tree.write_refusal)) is not None:
            batch.refused.append(path)
        if has_lone_surrogate(call.input):  # one check for every tool, before any of them runs
            res = tool_executor.ToolResult(INVALID_UNICODE, is_error=True)
        elif call.name == declare_tool.NAME:
            text, is_error, kept = declare_tool.run(call.input, [*declared, *batch.declared])
            res = tool_executor.ToolResult(text, is_error)
            batch.declared += [kept] if kept is not None else []
        else:
            res = tool_executor.execute(call.name, call.input, tree, run_check)
        batch.log.append({"turn": turn_no, "tool": call.name, "input": clean, "is_error": res.is_error})
        content = valid_unicode(wrap("tool", tag_nonce, res.content))
        batch.results.append(
            {"type": "tool_result", "tool_use_id": call.id, "content": content, "is_error": res.is_error}
        )
    return batch
