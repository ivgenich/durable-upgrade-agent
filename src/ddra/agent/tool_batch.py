"""One model turn's tool calls, run in order: reserve each call on the budget, record a refused protected edit,
execute, log, and wrap the result in the nonce tag. Shared by the native loop and the LangGraph loop so the two
cannot drift apart."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from ddra.agent import tool_executor
from ddra.agent.budget import Budget, BudgetExceededError
from ddra.agent.prompt import wrap
from ddra.agent.provider import ToolCall
from ddra.sandbox.canonical_tree import CanonicalTree


@dataclass
class ToolBatch:
    results: list[dict[str, Any]] = field(default_factory=list)  # tool_result blocks for the next user message
    log: list[dict[str, Any]] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)  # protected paths the model tried to edit
    budget_error: str | None = None  # set when the budget stopped the batch part-way; earlier calls stay logged


def run_tool_batch(
    turn_no: int,
    calls: Sequence[ToolCall],
    *,
    tree: CanonicalTree,
    run_check: tool_executor.RunCheck,
    budget: Budget,
    tag_nonce: str,
) -> ToolBatch:
    batch = ToolBatch()
    for call in calls:
        try:
            budget.reserve_tool_call()
        except BudgetExceededError as exc:
            batch.budget_error = str(exc)
            return batch
        if (path := tool_executor.refused_edit(call.name, call.input, tree.write_refusal)) is not None:
            batch.refused.append(path)
        res = tool_executor.execute(call.name, call.input, tree, run_check)
        batch.log.append({"turn": turn_no, "tool": call.name, "input": call.input, "is_error": res.is_error})
        content = wrap("tool", tag_nonce, res.content)
        batch.results.append(
            {"type": "tool_result", "tool_use_id": call.id, "content": content, "is_error": res.is_error}
        )
    return batch
