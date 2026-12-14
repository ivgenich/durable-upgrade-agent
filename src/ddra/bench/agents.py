"""Who proposes the patch in a benchmark run.

  reference  applies the human fix   -> positive control: every gated patch must pass hidden tests
  shallow    applies the plausible wrong fix -> negative control: the benchmark MUST report false accepts
  anthropic  the real agent loop on a Claude model
The two scripted agents cost $0 and prove the false-accept metric can see what it claims to measure.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

import anthropic

from ddra.agent import loop
from ddra.agent.anthropic_provider import AnthropicProvider
from ddra.agent.budget import FIXED_CALL_USD, Budget
from ddra.agent.pricing import PriceTable
from ddra.agent.prompt import task_message
from ddra.agent.provider import Turn, Usage
from ddra.bench.cases import Case
from ddra.ecosystems import dispatch
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult
from ddra.sandbox.path_policy import PolicyError


@dataclass
class AgentReport:
    outcome: str  # done | refused_by_policy | budget | refusal | max_tokens | error | no_patch
    llm_calls: int = 0
    tool_calls: int = 0
    usd: float = 0.0
    usage: Usage = field(default_factory=Usage)
    reasons: list[str] = field(default_factory=list)
    refused_edits: list[str] = field(default_factory=list)  # protected paths the model tried to edit


def scripted(case: Case, tree: CanonicalTree, which: str) -> AgentReport:
    patch = case.reference if which == "reference" else case.shallow
    if patch is None:
        return AgentReport("no_patch", reasons=["no_scripted_patch"])
    try:
        for path, text in patch.items():
            tree.write(path, text.encode(), before_sha256=tree.base_sha256(path))
    except PolicyError as exc:  # e.g. the human fix edits package.json: the service may not, so it hands over
        return AgentReport("refused_by_policy", reasons=[f"policy:{exc}"])
    return AgentReport("done")


def real(
    case: Case,
    tree: CanonicalTree,
    run_check: Callable[[], CheckResult],
    failure: str,
    *,
    client: anthropic.Anthropic,
    model: str,
    effort: str,
    prices: PriceTable,
    max_usd: float,
    run_round: Callable[..., loop.LoopResult] = loop.run_round,
) -> AgentReport:
    provider = AnthropicProvider(client, model=model, effort=effort)
    system, tools = dispatch.agent_text(tree.ecosystem)  # npm: SYSTEM and TOOLS, as before
    totals = {"in": 0, "out": 0, "cr": 0, "cw": 0}

    def call_model(_n: int, messages: list[dict[str, object]]) -> Turn:
        turn = provider.complete(system=system, tools=tools, messages=messages)
        u = turn.usage
        totals["in"] += u.input_tokens
        totals["out"] += u.output_tokens
        totals["cr"] += u.cache_read_tokens
        totals["cw"] += u.cache_write_tokens
        return turn

    budget = Budget(max_usd=max_usd, max_llm_calls=25, max_tool_calls=60, worst_case_call_usd=FIXED_CALL_USD)
    result = run_round(
        first_message=task_message(
            package=case.package,
            old=case.old_version,
            new=case.new_version,
            test_cmd=getattr(case, "test_cmd", dispatch.test_cmd(tree.ecosystem)),
            failure=failure,
        ),
        tree=tree,
        call_model=call_model,
        run_check=run_check,
        budget=budget,
        cost_of=lambda t: prices.turn_cost(t, requested=model),
    )
    return AgentReport(
        outcome=result.outcome,
        llm_calls=budget.llm_calls,
        tool_calls=budget.tool_calls,
        usd=budget.spent_usd,
        usage=Usage(totals["in"], totals["out"], totals["cr"], totals["cw"]),
        reasons=[f"agent_{result.outcome}"] if result.outcome != "done" else [],
        refused_edits=list(result.refused_edits),
    )
