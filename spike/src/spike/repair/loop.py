"""Hand-written agent loop. Each model call and each tool call is one unit that a durable
workflow can later wrap as a step; limits are checked in code before every call."""

import json
import time
from dataclasses import dataclass, field
from typing import Any

import anthropic

from spike.repair import tools
from spike.repair.budget import Budget, BudgetExceeded
from spike.repair.checks import CheckRunner
from spike.repair.pricing import PRICING_VERSION, cost_usd
from spike.repair.prompt import SYSTEM
from spike.repair.workspace import Workspace

FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class LoopResult:
    outcome: str  # done | refusal | budget | max_tokens | error
    final_text: str
    transcript: list[dict[str, Any]] = field(default_factory=list)


def _call(client: anthropic.Anthropic, model: str, effort: str, messages: list[Any]) -> Any:
    return client.beta.messages.create(
        model=model,
        max_tokens=16000,
        system=SYSTEM,
        tools=tools.TOOLS,
        messages=messages,
        output_config={"effort": effort},
        cache_control={"type": "ephemeral"},
        betas=[FALLBACK_BETA],
        fallbacks="default",
    )


def run(*, client: anthropic.Anthropic, model: str, effort: str, first_message: str,
        workspace: Workspace, checks: CheckRunner, budget: Budget) -> LoopResult:
    messages: list[Any] = [{"role": "user", "content": first_message}]
    transcript: list[dict[str, Any]] = []
    while True:
        try:
            budget.reserve_llm_call()
        except BudgetExceeded as exc:
            return LoopResult("budget", str(exc), transcript)
        started = time.monotonic()
        response = _call(client, model, effort, messages)
        usd = cost_usd(model, response.usage)
        budget.record_llm_call({
            "n": budget.llm_calls, "model": response.model, "stop_reason": response.stop_reason,
            "input": response.usage.input_tokens, "output": response.usage.output_tokens,
            "cache_read": response.usage.cache_read_input_tokens,
            "cache_write": response.usage.cache_creation_input_tokens,
            "seconds": round(time.monotonic() - started, 1), "pricing": PRICING_VERSION,
            "request_id": response._request_id,
        }, usd)
        messages.append({"role": "assistant", "content": response.content})  # thinking blocks kept verbatim
        text = "\n".join(b.text for b in response.content if b.type == "text")
        match response.stop_reason:
            case "end_turn":
                return LoopResult("done", text, transcript)
            case "refusal":
                return LoopResult("refusal", str(response.stop_details), transcript)
            case "max_tokens":
                return LoopResult("max_tokens", text, transcript)
            case "pause_turn":
                continue
        results = []
        for block in (b for b in response.content if b.type == "tool_use"):
            try:
                budget.reserve_tool_call()
            except BudgetExceeded as exc:
                return LoopResult("budget", str(exc), transcript)
            content, is_error = tools.execute(block.name, dict(block.input), workspace, checks)
            transcript.append({"tool": block.name, "input": block.input, "is_error": is_error,
                               "result_head": content[:300]})
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": content, "is_error": is_error})
        messages.append({"role": "user", "content": results})


def dump(result: LoopResult) -> str:
    return json.dumps({"outcome": result.outcome, "final_text": result.final_text, "tools": result.transcript},
                      indent=1, default=str)
