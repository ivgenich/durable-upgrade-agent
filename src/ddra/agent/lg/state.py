"""What the graph carries. `State` is the per-step data; `Deps` holds the injected collaborators (tree, model call,
check, budget) and reaches the nodes as LangGraph run context, never as state, so nothing here is ever serialized.

The four lists use an append reducer: a node returns only what it adds, as LangGraph expects.
"""

import operator
from dataclasses import dataclass
from typing import Annotated, Any, TypedDict

from ddra.agent import tool_executor
from ddra.agent.budget import Budget
from ddra.agent.loop import CallModel, CostOf, Outcome
from ddra.agent.provider import Turn
from ddra.sandbox.canonical_tree import CanonicalTree


@dataclass(frozen=True)
class Deps:
    tree: CanonicalTree
    call_model: CallModel
    run_check: tool_executor.RunCheck
    budget: Budget
    cost_of: CostOf
    tag_nonce: str


class State(TypedDict):
    messages: Annotated[list[dict[str, Any]], operator.add]
    log: Annotated[list[dict[str, Any]], operator.add]
    refused: Annotated[list[str], operator.add]
    declared: Annotated[list[dict[str, str]], operator.add]
    turn_no: int
    turn: Turn | None  # the latest model turn, read by the router and by run_tools
    outcome: Outcome | None  # set by the node that ends the round; the router then goes to END
    final_text: str
