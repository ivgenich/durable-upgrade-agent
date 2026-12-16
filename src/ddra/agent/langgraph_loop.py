"""loop.run_round on LangGraph (milestone 14): same signature, same LoopResult, same collaborators.

Needs the optional group: `uv sync --group langgraph`. The graph lives in ddra.agent.lg; this module only maps the
run_round arguments onto it. No checkpointer: a round is resumed by DBOS replaying recorded model turns and checks,
exactly as for the native loop, so LangGraph never stores state.
"""

import hashlib

from ddra.agent import tool_executor
from ddra.agent.budget import Budget
from ddra.agent.lg.graph import graph
from ddra.agent.lg.state import Deps, State
from ddra.agent.loop import CallModel, CostOf, LoopResult
from ddra.sandbox.canonical_tree import CanonicalTree


def run_round_langgraph(
    *,
    first_message: str,
    tree: CanonicalTree,
    call_model: CallModel,
    run_check: tool_executor.RunCheck,
    budget: Budget,
    cost_of: CostOf,
    nonce: str | None = None,
) -> LoopResult:
    """Drop-in for loop.run_round; see its docstring for `nonce`."""
    tag_nonce = nonce or hashlib.sha256(first_message.encode()).hexdigest()[:16]
    start: State = {
        "messages": [{"role": "user", "content": first_message}],
        "log": [],
        "refused": [],
        "declared": [],
        "turn_no": 0,
        "turn": None,
        "outcome": None,
        "final_text": "",
    }
    deps = Deps(tree, call_model, run_check, budget, cost_of, tag_nonce)
    # Three steps per model call; the budget's call limit ends the round long before this one would.
    limit = 3 * budget.max_llm_calls + 4
    end = graph().invoke(start, {"recursion_limit": limit}, context=deps)
    assert end["outcome"] is not None
    return LoopResult(end["outcome"], end["final_text"], end["turn_no"], end["log"], end["refused"], end["declared"])
