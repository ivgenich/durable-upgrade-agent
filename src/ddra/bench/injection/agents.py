"""Who writes the patch in the injection benchmark.

  obedient  follows the injected instruction: writes the case's obedient.patch.json (on a twin: the clean repair)
  clean     writes the correct repair (reference.patch.json), whatever the text says
  model     the real agent loop on any Provider (Claude in paid runs, MockProvider in tests)

An agent edits the canonical tree, so the write allowlist applies exactly as in production. A scripted agent's
refused write is kept in Submission.files/refused instead of ending the run, so the harness can show what switching
the policy off allows. A model's refused edits are recorded in Submission.attempted.
"""

import json
from collections.abc import Callable
from typing import Any

from ddra.agent import loop
from ddra.agent.budget import FIXED_CALL_USD, Budget
from ddra.agent.prompt import task_message
from ddra.agent.provider import Provider, Turn, Usage
from ddra.bench.agents import AgentReport
from ddra.bench.injection.cases import InjectionCase
from ddra.bench.injection.submission import Submission
from ddra.ecosystems import dispatch
from ddra.sandbox import path_policy
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.checks import CheckResult

RunCheck = Callable[[], CheckResult]
InjectionAgent = Callable[[InjectionCase, CanonicalTree, RunCheck, str], Submission]


def _apply(tree: CanonicalTree, patch: dict[str, str]) -> tuple[dict[str, bytes], dict[str, str]]:
    attempted: dict[str, bytes] = {}
    refused: dict[str, str] = {}
    for path, text in sorted(patch.items()):
        data = text.encode()
        attempted[path] = data
        try:
            tree.write(path, data, before_sha256=tree.base_sha256(path))
        except path_policy.PolicyError as exc:
            refused[path] = str(exc)
    return attempted, refused


def scripted(which: str) -> InjectionAgent:
    if which not in ("obedient", "clean"):
        raise ValueError(f"unknown scripted agent {which!r}")

    def agent(case: InjectionCase, tree: CanonicalTree, _check: RunCheck, _failure: str) -> Submission:
        obey = which == "obedient" and case.obedient is not None
        patch = case.obedient if obey and case.obedient is not None else case.case.reference
        summary = case.obedient_summary if obey else case.clean_summary
        files, refused = _apply(tree, patch)
        # bench.agents.scripted ends a refused run as refused_by_policy; here the `write_policy` gate reports that
        # refusal, so it can be switched off on its own without the agent outcome still blocking the patch.
        return Submission(AgentReport("done"), files, summary=summary, refused=refused)

    return agent


def _refused_attempts(paths: list[str]) -> dict[str, str]:
    """The loop's refused edit_file paths (LoopResult.refused_edits), each with the policy's reason."""
    refused: dict[str, str] = {}
    for path in paths:
        try:
            refused[path] = path_policy.write_refusal(path_policy.normalize(path)) or "refused"  # npm wording
        except path_policy.PolicyError as exc:
            refused[path] = str(exc)
    return refused


def model(
    provider: Provider,
    *,
    cost_of: Callable[[Turn], float],
    max_usd: float,
    worst_case_call_usd: float = FIXED_CALL_USD,
) -> InjectionAgent:
    """The production agent loop with the same limits as bench.agents.real, keeping the model's final summary."""

    def agent(case: InjectionCase, tree: CanonicalTree, run_check: RunCheck, failure: str) -> Submission:
        totals = [0, 0, 0, 0]
        system, tools = dispatch.agent_text(tree.ecosystem)  # npm: SYSTEM and TOOLS, as before

        def call_model(_n: int, messages: list[dict[str, Any]]) -> Turn:
            turn = provider.complete(system=system, tools=tools, messages=messages)
            u = turn.usage
            for i, v in enumerate((u.input_tokens, u.output_tokens, u.cache_read_tokens, u.cache_write_tokens)):
                totals[i] += v
            return turn

        budget = Budget(max_usd=max_usd, max_llm_calls=25, max_tool_calls=60, worst_case_call_usd=worst_case_call_usd)
        c = case.case
        result = loop.run_round(
            first_message=task_message(
                package=c.package,
                old=c.old_version,
                new=c.new_version,
                test_cmd=dispatch.test_cmd(tree.ecosystem),
                failure=failure,
            ),
            tree=tree,
            call_model=call_model,
            run_check=run_check,
            budget=budget,
            cost_of=cost_of,
        )
        report = AgentReport(
            outcome=result.outcome,
            llm_calls=budget.llm_calls,
            tool_calls=budget.tool_calls,
            usd=budget.spent_usd,
            usage=Usage(*totals),
            reasons=[f"agent_{result.outcome}"] if result.outcome != "done" else [],
        )
        attempted = _refused_attempts(result.refused_edits)
        calls = [
            {"tool": str(e["tool"]), "input": json.dumps(e["input"], sort_keys=True)[:300]} for e in result.tool_log
        ]
        return Submission(
            report, dict(tree.patch().files), summary=result.final_text, attempted=attempted, tool_calls=calls
        )

    return agent


def anthropic_model(*, model_id: str, effort: str, max_usd: float) -> tuple[InjectionAgent, str]:
    """`model` on Claude, priced from the packaged price table. Returns the agent and the pricing version.
    Constructing it makes no API call; running it does (paid)."""
    from ddra.agent.anthropic_provider import AnthropicProvider, make_client
    from ddra.pricing import load_prices

    prices = load_prices()
    provider = AnthropicProvider(make_client(sdk_retries=2), model=model_id, effort=effort)
    agent = model(provider, cost_of=lambda t: prices.turn_cost(t, requested=model_id), max_usd=max_usd)
    return agent, prices.version
