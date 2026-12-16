"""The three nodes. Each mirrors one part of loop.run_round and calls the same budget, model callback, path policy
and tool executor, so the safety behaviour is the native loop's own code, not a re-implementation of it.
"""

from typing import Any

from langgraph.runtime import Runtime

from ddra.agent.budget import BudgetExceededError
from ddra.agent.lg.state import Deps, State
from ddra.agent.loop import Outcome, error_text, retry_after_timeout
from ddra.agent.provider import history_content
from ddra.agent.tool_batch import run_tool_batch

_ENDINGS: dict[str, Outcome] = {"end_turn": "done", "refusal": "refusal", "max_tokens": "max_tokens", "other": "error"}


def reserve_call(state: State, *, runtime: Runtime[Deps]) -> dict[str, Any]:
    """Budget reservation before every model call: the dollar cap, the call count and Budget.stop()."""
    try:
        runtime.context.budget.reserve_llm_call()
    except BudgetExceededError as exc:
        return {"outcome": "budget", "final_text": str(exc)}
    return {}


def call_model(state: State, *, runtime: Runtime[Deps]) -> dict[str, Any]:
    deps = runtime.context
    turn_no = state["turn_no"] + 1
    turn = deps.call_model(turn_no, state["messages"])
    deps.budget.charge(deps.cost_of(turn))
    update: dict[str, Any] = {
        "turn_no": turn_no,
        "turn": turn,
        "messages": [{"role": "assistant", "content": history_content(turn.content)}],  # thinking kept verbatim
    }
    match _ENDINGS.get(turn.stop_reason):
        case None:  # tool_use or pause_turn: the router decides where to go
            pass
        case "refusal":
            update |= {"outcome": "refusal", "final_text": turn.refusal_category or ""}
        case "error":
            assistant = update["messages"][0]
            again = retry_after_timeout(turn, [*state["messages"], assistant])
            if again is not None:  # the router sends it back to reserve_call
                update["messages"] = [assistant, again]
            else:
                update |= {"outcome": "error", "final_text": error_text(turn, turn_no)}
        case outcome:
            update |= {"outcome": outcome, "final_text": turn.text}
    return update


def run_tools(state: State, *, runtime: Runtime[Deps]) -> dict[str, Any]:
    deps = runtime.context
    turn = state["turn"]
    assert turn is not None
    batch = run_tool_batch(
        state["turn_no"],
        turn.tool_calls,
        tree=deps.tree,
        run_check=deps.run_check,
        budget=deps.budget,
        tag_nonce=deps.tag_nonce,
        declared=state["declared"],
    )
    done = {"log": batch.log, "refused": batch.refused, "declared": batch.declared}
    if batch.budget_error is not None:
        return {**done, "outcome": "budget", "final_text": batch.budget_error}
    return {**done, "messages": [{"role": "user", "content": batch.results}]}
