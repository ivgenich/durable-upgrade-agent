"""The repair loop for one round. Model calls and test runs are injected so a workflow can make them durable
steps; everything else here is deterministic, so replaying recorded turns rebuilds the same tree.

Every tool result (file contents, search hits, test output, errors) goes back to the model wrapped in an
`<untrusted-tool-NONCE>` tag, escaped so the data cannot close it (prompt.wrap).
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from ddra.agent import tool_executor
from ddra.agent.budget import Budget, BudgetExceededError
from ddra.agent.provider import TIMEOUT_TEXT, Turn
from ddra.agent.tool_batch import run_tool_batch
from ddra.sandbox.canonical_tree import CanonicalTree

Outcome = Literal["done", "refusal", "budget", "max_tokens", "error"]
CallModel = Callable[[int, list[dict[str, Any]]], Turn]  # (turn number, messages) -> Turn
CostOf = Callable[[Turn], float]
ReserveUsd = Callable[[list[dict[str, Any]]], float]  # messages about to be sent -> that call's worst case in USD


@dataclass
class LoopResult:
    outcome: Outcome
    final_text: str
    turns: int
    tool_log: list[dict[str, Any]] = field(default_factory=list)
    # edit_file calls on paths the write allowlist refuses, in call order (security.attempts turns them into
    # findings). The tool refused them, so none is in the patch.
    refused_edits: list[str] = field(default_factory=list)


def error_text(turn: Turn, turn_no: int) -> str:
    """The round's detail for a turn that ended with stop reason "other"."""
    if turn.text == TIMEOUT_TEXT:
        return f"{TIMEOUT_TEXT} (turn {turn_no})"
    return f"unexpected stop reason in turn {turn_no}"


def run_round(
    *,
    first_message: str,
    tree: CanonicalTree,
    call_model: CallModel,
    run_check: tool_executor.RunCheck,
    budget: Budget,
    cost_of: CostOf,
    nonce: str | None = None,
    reserve_usd: ReserveUsd | None = None,
) -> LoopResult:
    """`nonce` should be the one task_message used. Without it, one is derived from the first message, so a
    replay builds the same messages; secrecy is not what keeps the data in its tag, escaping is.

    `reserve_usd` prices the next call's worst case from the messages it will send (it may raise
    BudgetExceededError itself, e.g. for a spend cap across runs); None: the budget's fixed reservation."""
    tag_nonce = nonce or hashlib.sha256(first_message.encode()).hexdigest()[:16]
    messages: list[dict[str, Any]] = [{"role": "user", "content": first_message}]
    log: list[dict[str, Any]] = []
    refused: list[str] = []
    turn_no = 0
    while True:
        try:
            budget.check_llm_call()  # stopped or at the call limit: refuse before any reservation work
            budget.reserve_llm_call(None if reserve_usd is None else reserve_usd(messages))
        except BudgetExceededError as exc:
            return LoopResult("budget", str(exc), turn_no, log, refused)
        turn_no += 1
        turn = call_model(turn_no, messages)
        budget.charge(cost_of(turn))
        messages.append({"role": "assistant", "content": turn.content})  # thinking blocks kept verbatim
        match turn.stop_reason:
            case "end_turn":
                return LoopResult("done", turn.text, turn_no, log, refused)
            case "refusal":
                return LoopResult("refusal", turn.refusal_category or "", turn_no, log, refused)
            case "max_tokens":
                return LoopResult("max_tokens", turn.text, turn_no, log, refused)
            case "pause_turn":
                continue
            case "other":
                return LoopResult("error", error_text(turn, turn_no), turn_no, log, refused)
        batch = run_tool_batch(
            turn_no, turn.tool_calls, tree=tree, run_check=run_check, budget=budget, tag_nonce=tag_nonce
        )
        log += batch.log
        refused += batch.refused
        if batch.budget_error is not None:
            return LoopResult("budget", batch.budget_error, turn_no, log, refused)
        messages.append({"role": "user", "content": batch.results})
