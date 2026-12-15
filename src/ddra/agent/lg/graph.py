"""The graph: reserve_call -> call_model -> run_tools -> reserve_call ..., leaving for END as soon as a node sets
`outcome`. Compiled once, without a checkpointer: DBOS owns durability (see docs/DECISIONS.md).

    START -> reserve_call --(budget)--> END
                 |
             call_model --(end_turn | refusal | max_tokens | other)--> END
                 |  \\--(pause_turn | a first timeout)--> reserve_call
             run_tools --(budget)--> END
                 \\--> reserve_call
"""

from functools import cache

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from ddra.agent.lg.nodes import call_model, reserve_call, run_tools
from ddra.agent.lg.state import Deps, State

type Graph = CompiledStateGraph[State, Deps, State, State]


def _after_reserve(state: State) -> str:
    return END if state["outcome"] else "call_model"


def _after_call(state: State) -> str:
    turn = state["turn"]
    assert turn is not None
    again = "reserve_call" if turn.stop_reason in ("pause_turn", "other") else "run_tools"  # other: a timeout retry
    return END if state["outcome"] else again


def _after_tools(state: State) -> str:
    return END if state["outcome"] else "reserve_call"


@cache
def graph() -> Graph:
    g = StateGraph(State, context_schema=Deps)
    g.add_node("reserve_call", reserve_call)
    g.add_node("call_model", call_model)
    g.add_node("run_tools", run_tools)
    g.add_edge(START, "reserve_call")
    g.add_conditional_edges("reserve_call", _after_reserve, ["call_model", END])
    g.add_conditional_edges("call_model", _after_call, ["run_tools", "reserve_call", END])
    g.add_conditional_edges("run_tools", _after_tools, ["reserve_call", END])
    return g.compile()
